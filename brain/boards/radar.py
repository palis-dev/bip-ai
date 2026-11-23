"""Radar de pessoas pelo Wi‑Fi: quem anda pela casa balança o sinal entre cada placa e o roteador.

Cada placa bip-node já manda, no batimento de 1 s, a força com que ouve o roteador (`rssi`, em dBm). Com o cômodo
parado esse número quase não muda (oscila 1 dB). Um corpo passando perto da placa, perto do roteador ou no caminho
entre os dois faz o sinal balançar vários dB por alguns segundos. O radar mede esse balanço em cada enlace
placa↔roteador e **cruza** os enlaces:

- um enlace balançou e os outros não → o movimento é perto daquela placa (o cômodo dela);
- quase todos balançaram juntos, em cômodos diferentes → o que eles têm em comum é o roteador: o movimento é perto dele;
- dois cômodos balançando ao mesmo tempo → movimento em dois lugares (pelo menos duas pessoas).

O que ele **não** faz: não vê gente parada (só movimento), não conta nem reconhece ninguém, e não distingue pessoa de
bicho grande, porta batendo ou ventilador na frente da placa. Com uma placa só não há o que cruzar: ele diz apenas que
algo se mexeu entre ela e o roteador. É um sensor de hobby para o Bip saber onde a casa está viva, não um alarme.

O miolo (`WifiRadar`) não abre rede nem arquivo: recebe as leituras do `BoardsLink` (`feed`) e responde à tela e à
ferramenta (`snapshot`, `describe`). Como os outros sensores, ele não avisa ninguém sozinho: só responde quando perguntam.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from statistics import median, pstdev
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from .registry import BoardRegistry

WINDOW = 8  # leituras (≈ 8 s) em que o balanço é medido
MIN_WINDOW = 5  # com menos que isso na janela ainda não há balanço para medir
GAP_S = 5.0  # buraco maior que isso entre duas leituras: a janela recomeça (a placa caiu ou reiniciou)
HISTORY = 600  # balanços guardados (≈ 10 min) para aprender quanto o enlace oscila parado
CALIB = 30  # balanços antes de confiar no enlace (≈ 35 s depois de a placa aparecer)
QUIET_PCT = 0.3  # o "parado" é o balanço dos 30% mais calmos do histórico: gente passando não o estraga
QUIET_MIN, QUIET_MAX = 0.35, 2.5  # dB: o rssi vem em passos de 1 dB; enlace sempre agitado não pode ficar cego
MARGIN = 0.7  # dB acima do parado para começar a contar como movimento
SPAN = 2.5  # dB acima disso para a atividade chegar a 1
ON, OFF = 0.3, 0.12  # atividade que liga o movimento / abaixo da qual ele pode desligar
ON_SAMPLES = 2  # leituras seguidas acima de ON para ligar
OFF_S = 4.0  # segundos abaixo de OFF para desligar
SILENT_S = 15.0  # sem leitura por esse tempo o enlace não conta (o mesmo prazo do `BoardsLink`)
RECENT_S = 120.0  # um cômodo fica como "há pouco" por esse tempo depois do último movimento
CONFIRM_S = 3.0  # com o que cruzar, um enlace sozinho espera isso antes de apontar o cômodo (os outros podem estar a caminho)
COMMON = 0.75  # fração dos enlaces prontos balançando juntos para pôr a culpa no roteador
SPARK = 60  # leituras de cada enlace que vão para o gráfico da tela
MAX_EVENTS = 40
ROUTER_KEY = "roteador"


def swing(values: list[int] | list[float]) -> float:
    """O balanço de uma janela, em dB: o desvio-padrão sem a leitura mais fora da curva (um pico solto não é gente)."""
    if len(values) < 3:
        return 0.0
    mid = median(values)
    far = max(range(len(values)), key=lambda i: abs(values[i] - mid))
    return pstdev(v for i, v in enumerate(values) if i != far)


def _percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, max(0, int(q * len(s))))]


def ago(seconds: float | None) -> str:
    """"agora", "há 40 s", "há 5 min", "há 2 h" — para a tela, o terminal e a fala."""
    if seconds is None:
        return "nunca"
    s = max(0.0, seconds)
    return "agora" if s < 5 else f"há {int(s)} s" if s < 90 else f"há {int(s // 60)} min" if s < 5400 else f"há {int(s // 3600)} h"


@dataclass
class Link:
    """Um enlace placa↔roteador: as últimas leituras, o quanto ele oscila parado e se há movimento agora."""

    window: deque = field(default_factory=lambda: deque(maxlen=WINDOW))
    spark: deque = field(default_factory=lambda: deque(maxlen=SPARK))
    swings: deque = field(default_factory=lambda: deque(maxlen=HISTORY))
    last: float = 0.0  # quando chegou a última leitura
    sigma: float = 0.0  # o balanço agora (dB)
    quiet: float = QUIET_MIN  # o balanço deste enlace parado (dB)
    activity: float = 0.0  # 0..1
    moving: bool = False
    hot: int = 0  # leituras seguidas acima de ON
    calm_since: float | None = None  # desde quando está abaixo de OFF
    last_motion: float | None = None
    moving_since: float | None = None
    shared: bool = False  # este movimento já foi atribuído ao roteador: não vira "cômodo da placa" enquanto durar

    @property
    def ready(self) -> bool:
        return len(self.swings) >= CALIB

    def feed(self, rssi: int, now: float) -> None:
        if self.last and now - self.last > GAP_S:
            self.window.clear()
            self.hot, self.moving, self.calm_since, self.activity, self.shared = 0, False, None, 0.0, False
        self.last = now
        self.window.append(rssi)
        self.spark.append(rssi)
        if len(self.window) < MIN_WINDOW:
            return
        self.sigma = swing(list(self.window))
        self.swings.append(self.sigma)
        if not self.ready:
            return
        self.quiet = min(QUIET_MAX, max(QUIET_MIN, _percentile(list(self.swings), QUIET_PCT)))
        self.activity = min(1.0, max(0.0, (self.sigma - self.quiet - MARGIN) / SPAN))
        self.hot = self.hot + 1 if self.activity >= ON else 0
        if self.hot >= ON_SAMPLES and not self.moving:
            self.moving, self.moving_since = True, now
        if self.activity >= OFF:
            self.calm_since = None
        elif self.calm_since is None:
            self.calm_since = now
        if self.moving and self.calm_since is not None and now - self.calm_since >= OFF_S:
            self.moving = self.shared = False
        if self.moving:
            self.last_motion = now


class WifiRadar:
    """Junta os enlaces de todas as placas e diz em que cômodos há movimento. `router_place` é o cômodo do roteador."""

    def __init__(self, registry: "BoardRegistry", *, router_place: str = "", clock: Callable[[], float] = time.time) -> None:
        self.registry = registry
        self.router_place = " ".join(str(router_place or "").split())[:32]
        self.clock = clock
        self._lock = threading.Lock()
        self._links: dict[str, Link] = {}
        self._zones: dict[str, dict] = {}  # chave → {"label","active","since","last","score","router"}
        self._events: deque = deque(maxlen=MAX_EVENTS)  # {"ts","zone","kind": "movimento"|"parou","dur_s"?}
        self._crossed = False

    # ------------------------------------------------------------ leituras
    def feed(self, bid: str, rssi: object, now: float | None = None) -> None:
        """Uma leitura assinada de uma placa do cadastro (quem chama é o `BoardsLink`). Leitura sem sentido é ignorada."""
        if isinstance(rssi, bool) or not isinstance(rssi, int) or not -120 <= rssi < 0:
            return  # 0 é o que a placa manda quando ainda não mediu
        now = self.clock() if now is None else now
        with self._lock:
            link = self._links.get(bid)
            if link is None:
                link = self._links[bid] = Link()
            link.feed(rssi, now)
            self._cross(now)

    def drop(self, bid: str) -> None:
        """A placa foi esquecida: o enlace dela some."""
        with self._lock:
            self._links.pop(bid, None)

    # ------------------------------------------------------------ o cruzamento
    def _zone_of(self, bid: str) -> tuple[str, str]:
        """(chave, nome) do lugar de uma placa: o cômodo dela; sem cômodo, a própria placa."""
        board = self.registry.get(bid)
        place = (board.place if board is not None else "").strip()
        if place:
            return place.lower(), place
        return f"placa:{bid}", (board.name if board is not None else "") or f"placa {bid[-4:]}"

    def _router_zone(self) -> tuple[str, str]:
        return (self.router_place.lower(), self.router_place) if self.router_place else (ROUTER_KEY, "perto do roteador")

    def _fresh(self, now: float) -> dict[str, Link]:
        return {bid: ln for bid, ln in self._links.items() if now - ln.last <= SILENT_S and self.registry.get(bid) is not None}

    def _cross(self, now: float) -> None:
        """Decide onde há movimento agora e anota quando um lugar começa ou para de se mexer. Chamado com o cadeado."""
        ready = {bid: ln for bid, ln in self._fresh(now).items() if ln.ready}
        moving = {bid: ln for bid, ln in ready.items() if ln.moving}
        places = {self._zone_of(bid)[0] for bid in ready}
        active: dict[str, tuple[str, float, bool]] = {}  # chave → (nome, força, é o roteador)
        # quase todos os enlaces, de cômodos diferentes, balançando juntos: o ponto em comum é o roteador
        self._crossed = len(ready) >= 2 and len(places) >= 2
        if self._crossed and len(moving) >= max(2, math.ceil(COMMON * len(ready))):
            key, label = self._router_zone()
            active[key] = (label, sum(ln.activity for ln in moving.values()) / len(moving), True)
            for ln in moving.values():
                ln.shared = True
        else:
            for bid, ln in moving.items():
                # os enlaces não passam do limiar no mesmo segundo: quem começou agora espera os outros, e quem já foi
                # do roteador não vira cômodo só porque os outros pararam antes
                if ln.shared or (self._crossed and now - (ln.moving_since or now) < CONFIRM_S):
                    continue
                key, label = self._zone_of(bid)
                active[key] = (label, max(ln.activity, active.get(key, ("", 0.0, False))[1]), False)
        for key, (label, score, router) in active.items():
            z = self._zones.get(key)
            if z is None:
                z = self._zones[key] = {"label": label, "active": False, "since": now, "last": now, "score": 0.0, "router": router}
            if not z["active"]:
                z.update(active=True, since=now)
                self._events.append({"ts": now, "zone": label, "kind": "movimento"})
            z.update(label=label, last=now, score=score, router=router)
        for key, z in self._zones.items():
            if z["active"] and key not in active:
                z.update(active=False, score=0.0)
                self._events.append({"ts": now, "zone": z["label"], "kind": "parou", "dur_s": round(max(0.0, z["last"] - z["since"]), 1)})

    # ------------------------------------------------------------ para a tela e a ferramenta
    def snapshot(self) -> dict:
        """Tudo que a tela desenha: os enlaces (um por placa do cadastro), os lugares e os últimos movimentos."""
        now = self.clock()
        with self._lock:
            self._cross(now)  # placa que calou deixa de segurar um lugar como "em movimento"
            fresh = self._fresh(now)
            router_key, router_label = self._router_zone()
            links = []
            zones: dict[str, dict] = {}
            for board in self.registry.list():
                ln = fresh.get(board.id)
                key, label = self._zone_of(board.id)
                zones.setdefault(key, {"key": key, "label": label, "router": False})
                state = "sem sinal" if ln is None else "calibrando" if not ln.ready else "movimento" if ln.moving else "livre"
                z = self._zones.get(key)
                where = None
                if ln is not None and ln.moving:  # a que lugar o movimento deste enlace foi atribuído (None: ainda esperando os outros)
                    where = "placa" if z and z["active"] else "roteador" if self._zones.get(router_key, {}).get("active") else None
                links.append({"id": board.id, "name": board.name or board.id, "place": board.place, "zone": key, "state": state, "where": where,
                              "rssi": ln.window[-1] if ln is not None and ln.window else None,
                              "sigma": round(ln.sigma, 2) if ln is not None else None, "quiet": round(ln.quiet, 2) if ln is not None else None,
                              "activity": round(ln.activity, 2) if ln is not None and ln.ready else 0.0,
                              "calib": min(100, int(100 * len(ln.swings) / CALIB)) if ln is not None else 0,
                              "last_motion_s": round(now - ln.last_motion, 1) if ln is not None and ln.last_motion is not None else None,
                              "spark": list(ln.spark) if ln is not None else []})
            if len(links) >= 2 or router_key in self._zones:
                zones.setdefault(router_key, {"key": router_key, "label": router_label, "router": True})
                zones[router_key]["router"] = True
            out_zones = []
            for key, base in zones.items():
                z = self._zones.get(key)
                last_s = round(now - z["last"], 1) if z is not None else None
                state = "movimento" if z and z["active"] else "recente" if last_s is not None and last_s <= RECENT_S else "livre"
                out_zones.append({**base, "state": state, "score": round(z["score"], 2) if z and z["active"] else 0.0, "last_s": last_s,
                                  "for_s": round(now - z["since"], 1) if z and z["active"] else None})
            order = {"movimento": 0, "recente": 1, "livre": 2}
            out_zones.sort(key=lambda z: (order[z["state"]], z["last_s"] if z["last_s"] is not None else 1e12, z["label"]))
            ready = sum(1 for ln in fresh.values() if ln.ready)
            return {"enabled": True, "boards": len(links), "online": len(fresh), "ready": ready, "crossed": self._crossed,
                    "moving": sum(1 for z in out_zones if z["state"] == "movimento"), "router_place": self.router_place,
                    "links": links, "zones": out_zones,
                    "events": [{**e, "age_s": round(now - e["ts"], 1)} for e in reversed(self._events)]}

    def describe(self) -> str:
        """O radar em uma ou duas frases, para o Bip falar e para o `/radar`."""
        d = self.snapshot()
        if not d["boards"]:
            return "O radar de Wi‑Fi precisa de pelo menos uma placa bip-node no cadastro (painel › Placas)."
        if not d["online"]:
            return "O radar de Wi‑Fi está sem sinal: nenhuma placa está online agora."
        if not d["ready"]:
            return "O radar de Wi‑Fi ainda está aprendendo como é o sinal com a casa parada; leva uns 40 segundos depois de a placa aparecer."
        now = [z for z in d["zones"] if z["state"] == "movimento"]
        recent = [z for z in d["zones"] if z["state"] == "recente"]
        names = lambda zs: ", ".join(z["label"] for z in zs)  # noqa: E731
        if now:
            text = f"Pelo sinal do Wi‑Fi, tem movimento agora em: {names(now)}."
            if len(now) > 1:
                text += f" São {len(now)} lugares ao mesmo tempo, então pelo menos {len(now)} pessoas se mexendo."
        else:
            text = "Pelo sinal do Wi‑Fi, não tem ninguém se mexendo agora."
        if recent:
            text += " Há pouco: " + ", ".join(f"{z['label']} ({ago(z['last_s'])})" for z in recent) + "."
        if not d["crossed"]:
            text += (" Com uma placa só eu sei que algo se mexeu entre ela e o roteador, mas não de que lado."
                     if d["ready"] < 2 else " As placas prontas estão no mesmo cômodo, então não dá para separar o roteador delas.")
        return text + " O radar sente movimento, não gente parada."
