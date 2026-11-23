"""Radar de malha: quem a placa LoRa (Heltec V3 com Meshtastic) consegue ouvir a partir de casa.

A placa escuta sozinha e guarda a lista de nós que ouviu, mesmo na bateria e longe do notebook. Este programa
se liga a ela (cabo USB, Wi‑Fi ou Bluetooth), copia essa lista para `data/malha/`, e enquanto ficar ligado anota
cada pacote que chega e pede ao Bip para avisar em voz alta quando aparece um nó novo ou uma mensagem.

    ./scripts/malha-radar                 fica ouvindo pela USB (a única placa CP210x ligada)
    ./scripts/malha-radar --uma-vez       copia o que a placa já ouviu, mostra o relatório e sai
    ./scripts/malha-radar --relatorio     só o relatório do que já foi anotado (não abre a placa)
    ./scripts/malha-radar --rede 192.168.68.70      a placa no Wi‑Fi de casa
    ./scripts/malha-radar --bluetooth Meshtastic_ecf0   a placa na bateria, perto do notebook

O Bip fala pelo que já existe: `POST /api/chat` com `/falar <frase>` entra na fila do simulador. Nome de nó e
texto de mensagem vêm de desconhecidos pelo rádio: passam por `clean` (uma linha só, sem caracteres de controle,
tamanho limitado) e o texto das mensagens só é lido em voz alta com `--ler-mensagens`.

O miolo (`Radar`, `Store`, `Announcer`, `report`) não importa a biblioteca `meshtastic`: recebe os dicionários
que ela entrega. Só `connect` e `main` precisam dela (`pip install -e '.[malha]'`).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from rich.markup import escape

BROADCAST = 0xFFFFFFFF
HELTEC_USB = (0x10C4, 0xEA60)  # a ponte CP2102 da Heltec V3; o rosto (USB nativa) e as placas bip-node (CH343) ficam de fora
DEFAULT_DIR = Path("data/malha")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")


def clean(text: Any, limit: int = 60) -> str:
    """Texto que veio do rádio, seguro para mostrar e falar: uma linha, sem controle, sem barra na frente, curto."""
    s = _CONTROL_RE.sub(" ", str(text or ""))
    s = " ".join(s.split()).lstrip("/ ")
    return s[:limit].rstrip()


def node_id(num: int) -> str:
    return f"!{int(num) & 0xFFFFFFFF:08x}"


def distance_km(a: tuple[float, float] | None, b: tuple[float, float] | None) -> float | None:
    """Distância em linha reta entre dois pontos (lat, lon), ou None quando falta um deles."""
    if not a or not b:
        return None
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return round(6371.0 * 2 * math.asin(min(1.0, math.sqrt(h))), 2)


def _position(d: dict | None) -> tuple[float, float] | None:
    if not d:
        return None
    lat, lon = d.get("latitude"), d.get("longitude")
    if lat is None and d.get("latitudeI") is not None:
        lat, lon = d["latitudeI"] / 1e7, (d.get("longitudeI") or 0) / 1e7
    if lat is None or lon is None or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None
    return float(lat), float(lon)


@dataclass
class Node:
    id: str
    name: str = ""
    short: str = ""
    hw: str = ""
    first: float = 0.0  # quando o radar soube dele
    last: float = 0.0  # a última vez que foi ouvido
    packets: int = 0  # pacotes anotados com o radar ligado
    snr: float | None = None
    rssi: int | None = None
    best_snr: float | None = None
    hops: int | None = None  # o menor número de saltos visto; 0 = ouvido direto pelo rádio
    radio: bool = False  # já foi ouvido pelo rádio (senão só chegou pela internet, pela ponte MQTT)
    lat: float | None = None
    lon: float | None = None

    @property
    def label(self) -> str:
        return self.name or self.short or self.id

    @property
    def spoken(self) -> str:
        return self.name or self.short or "um nó ainda sem nome"

    @property
    def mqtt(self) -> bool:
        return not self.radio

    @property
    def direct(self) -> bool:
        return self.hops == 0 and not self.mqtt


class Store:
    """O que o radar sabe, em `pasta/nos.json` (um nó por id) e `pasta/ouvidos.jsonl` (uma linha por vez que ouviu)."""

    def __init__(self, folder: Path | str = DEFAULT_DIR) -> None:
        self.folder = Path(folder)
        self.nodes: dict[str, Node] = {}
        self.load()

    @property
    def nodes_path(self) -> Path:
        return self.folder / "nos.json"

    @property
    def log_path(self) -> Path:
        return self.folder / "ouvidos.jsonl"

    def load(self) -> None:
        try:
            raw = json.loads(self.nodes_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        known = set(Node.__dataclass_fields__)
        for item in raw.get("nodes", []) if isinstance(raw, dict) else []:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                self.nodes[item["id"]] = Node(**{k: v for k, v in item.items() if k in known})

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.nodes_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"nodes": [asdict(n) for n in self.nodes.values()]}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.nodes_path)

    def log(self, entry: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def heard(self, since: float = 0.0) -> list[dict]:
        out: list[dict] = []
        try:
            with self.log_path.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(e, dict) and float(e.get("ts") or 0) >= since:
                        out.append(e)
        except OSError:
            pass
        return out


@dataclass
class Event:
    kind: str  # "novo" | "mensagem"
    node: Node
    text: str = ""
    direct_message: bool = False


@dataclass
class Radar:
    """Junta o que a placa conta (a lista de nós dela e os pacotes que chegam) e diz o que é novidade."""

    store: Store
    my_num: int | None = None
    my_pos: tuple[float, float] | None = None
    clock: Callable[[], float] = time.time
    lock: threading.Lock = field(default_factory=threading.Lock)

    def _apply_user(self, n: Node, user: dict | None) -> None:
        if not user:
            return
        n.name = clean(user.get("longName"), 40) or n.name
        n.short = clean(user.get("shortName"), 8) or n.short
        n.hw = clean(user.get("hwModel"), 30) or n.hw

    def _touch(self, nid: str) -> tuple[Node, bool]:
        n = self.store.nodes.get(nid)
        if n is not None:
            return n, False
        n = self.store.nodes[nid] = Node(id=nid, first=self.clock())
        return n, True

    def _signal(self, n: Node, snr: Any, rssi: Any, hops: int | None, mqtt: bool) -> None:
        if mqtt:
            return  # veio pela internet: não diz nada sobre o alcance do rádio
        n.radio = True
        if isinstance(snr, (int, float)):
            n.snr = float(snr)
            n.best_snr = n.snr if n.best_snr is None else max(n.best_snr, n.snr)
        if isinstance(rssi, (int, float)) and rssi:
            n.rssi = int(rssi)
        if hops is not None:
            n.hops = hops if n.hops is None else min(n.hops, hops)

    def import_nodes(self, nodes: dict | None) -> list[Event]:
        """A lista que a placa guardou (o que ela ouviu sozinha, na bateria). Devolve os nós que o radar não conhecia."""
        events: list[Event] = []
        with self.lock:
            for info in list((nodes or {}).values()):  # a biblioteca mexe nesta lista em outra thread
                if not isinstance(info, dict) or info.get("num") is None or info.get("num") == self.my_num:
                    continue
                heard = float(info.get("lastHeard") or 0)
                if heard <= 0:
                    continue  # está na lista mas nunca foi ouvido
                n, new = self._touch(node_id(info["num"]))
                self._apply_user(n, info.get("user"))
                hops = info.get("hopsAway")
                self._signal(n, info.get("snr"), None, int(hops) if isinstance(hops, int) else None, bool(info.get("viaMqtt")))
                pos = _position(info.get("position"))
                if pos:
                    n.lat, n.lon = pos
                if heard > n.last:
                    n.last = heard
                    self.store.log({"ts": heard, "id": n.id, "src": "placa", "snr": n.snr, "hops": n.hops, "mqtt": n.mqtt})
                if new:
                    events.append(Event("novo", n))
            self.store.save()
        return events

    def on_packet(self, packet: dict) -> list[Event]:
        """Um pacote que acabou de chegar pelo rádio. Devolve a novidade, se houver (nó novo, mensagem de texto)."""
        num = packet.get("from")
        if not isinstance(num, int) or num == self.my_num or num in (0, BROADCAST):
            return []
        now = self.clock()
        decoded = packet.get("decoded") if isinstance(packet.get("decoded"), dict) else {}
        port = str(decoded.get("portnum") or "")
        start = packet.get("hopStart")
        hops = max(0, int(start) - int(packet.get("hopLimit") or 0)) if isinstance(start, int) and start > 0 else None
        mqtt = bool(packet.get("viaMqtt"))
        events: list[Event] = []
        with self.lock:
            n, new = self._touch(node_id(num))
            n.last, n.packets = now, n.packets + 1
            self._signal(n, packet.get("rxSnr"), packet.get("rxRssi"), hops, mqtt)
            if port == "NODEINFO_APP":
                self._apply_user(n, decoded.get("user"))
            elif port == "POSITION_APP":
                pos = _position(decoded.get("position"))
                if pos:
                    n.lat, n.lon = pos
            self.store.log({"ts": round(now, 1), "id": n.id, "src": "radio", "port": port, "snr": packet.get("rxSnr"),
                            "rssi": packet.get("rxRssi"), "hops": hops, "mqtt": mqtt})
            self.store.save()
            if new:
                events.append(Event("novo", n))
            if port == "TEXT_MESSAGE_APP":
                text = clean(decoded.get("text"), 200)
                if text:
                    events.append(Event("mensagem", n, text, direct_message=packet.get("to") == self.my_num))
        return events

    def learn_user(self, info: dict) -> None:
        """A placa atualizou a ficha de um nó (nome, modelo): guarda, sem contar como pacote."""
        if not isinstance(info, dict) or info.get("num") is None or info.get("num") == self.my_num:
            return
        with self.lock:
            n = self.store.nodes.get(node_id(info["num"]))
            if n is not None:
                self._apply_user(n, info.get("user"))
                self.store.save()

    def distance(self, n: Node) -> float | None:
        return distance_km(self.my_pos, (n.lat, n.lon) if n.lat is not None and n.lon is not None else None)


# ---------------------------------------------------------------------------------------------- o que o Bip fala
def how_far(n: Node, km: float | None = None) -> str:
    """Como o nó chegou, em palavras: direto, por repetidora, pela internet."""
    if n.mqtt:
        via = "pela internet"
    elif n.hops == 0:
        via = "direto pelo rádio"
    elif n.hops is None:
        via = "pelo rádio"
    else:
        via = f"passando por {n.hops} {'repetidora' if n.hops == 1 else 'repetidoras'}"
    if km is not None:
        via += f", a uns {str(round(km, 1)).replace('.', ',')} quilômetros" if km >= 1 else f", a uns {int(round(km * 1000, -1))} metros"
    return via


class Announcer:
    """Transforma as novidades em frases para o Bip, sem deixá-lo tagarelar: no máximo uma frase a cada `gap_s`;
    os nós novos que chegarem nesse intervalo saem juntos numa frase só."""

    def __init__(self, speak: Callable[[str], Any] | None, *, gap_s: float = 20.0, read_messages: bool = False,
                 clock: Callable[[], float] = time.time) -> None:
        self.speak = speak
        self.gap_s = gap_s
        self.read_messages = read_messages
        self.clock = clock
        self.spoken: list[str] = []
        self._next = 0.0
        self._pending: list[str] = []  # frases esperando a vez
        self._new_waiting = 0

    def _say(self, text: str) -> None:
        self.spoken.append(text)
        self._next = self.clock() + self.gap_s
        if self.speak is not None:
            try:
                self.speak(text)
            except Exception:  # noqa: BLE001 - o Bip desligado não derruba o radar
                pass

    def summary(self, count: int) -> None:
        """Depois de copiar a lista da placa: uma frase só, não uma por nó."""
        if count == 1:
            self._pending.append("A placa da malha ouviu um nó novo enquanto eu não estava olhando.")
        elif count > 1:
            self._pending.append(f"A placa da malha ouviu {count} nós novos enquanto eu não estava olhando.")
        self.tick()

    def handle(self, ev: Event, km: float | None = None) -> None:
        if ev.kind == "novo":
            if self.clock() >= self._next and not self._pending:
                self._say(f"Ouvi um nó novo na malha: {ev.node.spoken}, {how_far(ev.node, km)}.")
            else:
                self._new_waiting += 1
        elif ev.kind == "mensagem":
            who = "só para mim" if ev.direct_message else "na malha"
            line = f"Chegou uma mensagem de {ev.node.spoken} {who}"
            self._pending.append(f"{line}: {ev.text}" if self.read_messages else line + ".")
        self.tick()

    def tick(self) -> None:
        """Chamado de tempos em tempos: fala o que estava esperando a vez."""
        if self.clock() < self._next:
            return
        if self._pending:
            self._say(self._pending.pop(0))
        elif self._new_waiting:
            n, self._new_waiting = self._new_waiting, 0
            self._say("Ouvi mais um nó novo na malha." if n == 1 else f"Ouvi mais {n} nós novos na malha.")


def bip_speaker(url: str, *, timeout: float = 3.0, post: Callable[..., Any] | None = None) -> Callable[[str], None]:
    """Uma função que faz o Bip falar pela fila do simulador (`POST /api/chat` com `/falar frase`)."""
    if post is None:
        import httpx

        post = httpx.post
    endpoint = url.rstrip("/") + "/api/chat"

    def speak(text: str) -> None:
        post(endpoint, json={"text": "/falar " + clean(text, 240)}, timeout=timeout)

    return speak


# ---------------------------------------------------------------------------------------------- relatório
def summarize(store: Store, *, hours: float = 24.0, now: float | None = None, my_pos: tuple[float, float] | None = None) -> dict:
    """Os números do relatório: quantos nós, quantos diretos, o melhor sinal, o mais longe e o movimento por hora."""
    now = time.time() if now is None else now
    since = now - hours * 3600.0
    nodes = sorted((n for n in list(store.nodes.values()) if n.last >= since), key=lambda n: -n.last)
    radio = [n for n in nodes if not n.mqtt]
    by_hour = [0] * 24
    for e in store.heard(since):
        if not e.get("mqtt"):
            by_hour[time.localtime(float(e["ts"])).tm_hour] += 1
    best = max((n for n in radio if n.best_snr is not None), key=lambda n: n.best_snr, default=None)  # type: ignore[arg-type,return-value]
    far: tuple[Node, float] | None = None
    for n in radio:
        km = distance_km(my_pos, (n.lat, n.lon) if n.lat is not None and n.lon is not None else None)
        if km is not None and (far is None or km > far[1]):
            far = (n, km)
    return {"hours": hours, "nodes": nodes, "radio": len(radio), "direct": sum(1 for n in radio if n.direct),
            "relayed": sum(1 for n in radio if n.hops not in (None, 0)), "unknown_hops": sum(1 for n in radio if n.hops is None),
            "mqtt": len(nodes) - len(radio), "best": best, "far": far, "by_hour": by_hour, "known": len(store.nodes)}


def _ago(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 90:
        return "agora"
    if seconds < 5400:
        return f"há {int(seconds // 60)} min"
    if seconds < 172800:
        return f"há {int(seconds // 3600)} h"
    return f"há {int(seconds // 86400)} dias"


def report(store: Store, *, hours: float = 24.0, now: float | None = None, my_pos: tuple[float, float] | None = None) -> str:
    """O relatório em texto (marcação do rich): responde quantos nós, quantos diretos e em que horários."""
    now = time.time() if now is None else now
    s = summarize(store, hours=hours, now=now, my_pos=my_pos)
    span = f"{hours:g} h"
    if not s["nodes"]:
        tail = f" (o radar conhece {s['known']} de antes)" if s["known"] else ""
        return (f"[bold]Malha — últimas {span}[/]\n  nenhum nó ouvido{tail}.\n"
                "  Os nós só se anunciam a cada poucas horas: deixe a placa ligada um dia, numa janela alta, com a antena na vertical.")
    lines = [f"[bold]Malha — últimas {span}[/]",
             f"  nós ouvidos pelo rádio: [bold]{s['radio']}[/]  (diretos: {s['direct']} · por repetidora: {s['relayed']}"
             + (f" · sem contagem de saltos: {s['unknown_hops']}" if s["unknown_hops"] else "") + ")"]
    if s["mqtt"]:
        lines.append(f"  só pela internet (MQTT), não contam como alcance: {s['mqtt']}")
    if s["best"] is not None:
        lines.append(f"  melhor sinal: {escape(s['best'].label)} ({s['best'].best_snr:+.1f} dB)")
    if s["far"] is not None:
        lines.append(f"  mais longe: {escape(s['far'][0].label)} ({str(s['far'][1]).replace('.', ',')} km)")
    peak = max(s["by_hour"])
    if peak:
        bars = "▁▂▃▄▅▆▇█"
        lines.append("  movimento por hora (0h → 23h): " + "".join(bars[min(7, (c * 8) // (peak + 1))] if c else "·" for c in s["by_hour"]))
        busy = sorted(range(24), key=lambda h: -s["by_hour"][h])[:3]
        lines.append("  horários mais movimentados: " + ", ".join(f"{h}h" for h in sorted(h for h in busy if s["by_hour"][h])))
    lines.append("")
    lines.append(f"  {'nó':<26} {'id':<10} {'chegou':<16} {'SNR':>6} {'RSSI':>5} {'dist':>8}  {'ouvido':<10} pacotes")
    for n in s["nodes"]:
        via = "internet" if n.mqtt else "direto" if n.hops == 0 else "?" if n.hops is None else f"{n.hops} salto{'s' if n.hops != 1 else ''}"
        km = distance_km(my_pos, (n.lat, n.lon) if n.lat is not None and n.lon is not None else None)
        lines.append(f"  {escape(f'{n.label[:26]:<26}')} {n.id:<10} {via:<16} {'' if n.snr is None else f'{n.snr:+.1f}':>6} "
                     f"{'' if n.rssi is None else n.rssi:>5} {'' if km is None else f'{km:.1f} km':>8}  {_ago(now - n.last):<10} {n.packets}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------- a placa
class RadarError(Exception):
    """Erro com texto pronto para mostrar ao dono."""


def find_heltec(ports: Iterable[Any] | None = None) -> str:
    """A porta USB da Heltec V3. Só aceita quando há exatamente uma ponte CP210x: abrir a porta de outra placa
    (rosto, toque, bip-node) reiniciaria essa placa."""
    if ports is None:
        from serial.tools import list_ports

        ports = list_ports.comports()
    found = sorted({p.device for p in ports if (p.vid, p.pid) == HELTEC_USB})
    cu = [d for d in found if "/cu." in d] or found  # no macOS a mesma placa aparece como cu.* e tty.*
    if not cu:
        raise RadarError("não achei a placa LoRa na USB. Ligue o cabo, ou use --rede ENDEREÇO / --bluetooth NOME.")
    if len(cu) > 1:
        raise RadarError("há mais de uma placa CP210x na USB: escolha com --porta (" + ", ".join(cu) + ").")
    return cu[0]


def connect(*, port: str = "", host: str = "", ble: str = "") -> Any:
    """Abre a ligação com a placa (USB, Wi‑Fi ou Bluetooth) e devolve a interface da biblioteca `meshtastic`."""
    try:
        import meshtastic  # noqa: F401
    except ImportError:
        raise RadarError("falta a biblioteca meshtastic: rode  .venv/bin/python -m pip install -e '.[malha]'") from None
    try:
        if host:
            from meshtastic.tcp_interface import TCPInterface

            return TCPInterface(host)
        if ble:
            from meshtastic.ble_interface import BLEInterface

            return BLEInterface(ble)
        from meshtastic.serial_interface import SerialInterface

        return SerialInterface(port or find_heltec())
    except RadarError:
        raise
    except Exception as exc:  # noqa: BLE001 - a biblioteca levanta de tudo; o dono precisa de uma frase
        where = host or ble or port or "USB"
        raise RadarError(f"não consegui falar com a placa ({where}): {type(exc).__name__}: {clean(exc, 160)}") from None


def _my_info(iface: Any) -> tuple[int | None, tuple[float, float] | None, str]:
    num = getattr(getattr(iface, "myInfo", None), "my_node_num", None)
    me = {}
    try:
        me = iface.getMyNodeInfo() or {}
    except Exception:  # noqa: BLE001
        pass
    user = me.get("user") or {}
    return num, _position(me.get("position")), clean(user.get("longName") or user.get("id") or "placa", 40)


def run(args: argparse.Namespace, out: Callable[[str], None]) -> int:
    store = Store(args.pasta)
    if args.relatorio:
        out(report(store, hours=args.horas))
        return 0

    iface = connect(port=args.porta, host=args.rede, ble=args.bluetooth)
    from pubsub import pub

    my_num, my_pos, my_name = _my_info(iface)
    radar = Radar(store, my_num=my_num, my_pos=my_pos)
    speak = None if args.mudo or args.uma_vez else bip_speaker(args.bip)
    announcer = Announcer(speak, gap_s=args.intervalo, read_messages=args.ler_mensagens)
    lost = threading.Event()

    region = ""
    try:
        from meshtastic.protobuf import config_pb2

        lora = iface.localNode.localConfig.lora
        region = config_pb2.Config.LoRaConfig.RegionCode.Name(lora.region)
        if region == "UNSET":
            out("[yellow]atenção: a placa está sem região; o rádio fica desligado. Escolha BR_902 no app Meshtastic.[/]")
        elif not lora.tx_enabled:
            out("[yellow]a transmissão está desligada: a placa só escuta (ninguém a vê na malha). Ligue no app, com a antena conectada.[/]")
    except Exception:  # noqa: BLE001 - só um aviso; versões diferentes da biblioteca mudam esses nomes
        pass

    news = radar.import_nodes(getattr(iface, "nodes", None))
    out(f"📡 ligado em [bold]{escape(my_name)}[/]" + (f" ({region})" if region else "") + f" — o radar conhece {len(store.nodes)} nó(s)"
        + (f", {len(news)} novo(s) para o radar" if news else ""))
    for ev in news:
        out(f"  🛰️  {escape(ev.node.label)} ({ev.node.id}) — {how_far(ev.node, radar.distance(ev.node))}, {_ago(time.time() - ev.node.last)}")
    if args.uma_vez:
        iface.close()
        out("")
        out(report(store, hours=args.horas, my_pos=my_pos))
        return 0
    announcer.summary(len(news))

    def on_receive(packet: dict, interface: Any) -> None:  # thread da biblioteca
        for ev in radar.on_packet(packet):
            km = radar.distance(ev.node)
            if ev.kind == "novo":
                out(f"{time.strftime('%H:%M:%S')} 🛰️  nó novo: [bold]{escape(ev.node.label)}[/] ({ev.node.id}) — {how_far(ev.node, km)}")
            else:
                out(f"{time.strftime('%H:%M:%S')} 💬 {escape(ev.node.label)}{' (direta)' if ev.direct_message else ''}: {escape(ev.text)}")
            announcer.handle(ev, km)

    def on_node(node: dict, interface: Any) -> None:
        radar.learn_user(node)

    def on_lost(interface: Any) -> None:
        lost.set()

    pub.subscribe(on_receive, "meshtastic.receive")
    pub.subscribe(on_node, "meshtastic.node.updated")
    pub.subscribe(on_lost, "meshtastic.connection.lost")
    out("ouvindo… (Ctrl+C para parar e ver o relatório)")
    beat = time.monotonic()
    try:
        while True:
            time.sleep(1.0)
            announcer.tick()
            if time.monotonic() - beat >= 30.0:  # a placa dá a serial por desligada sem nada do cliente por uns minutos
                beat = time.monotonic()
                try:
                    iface.sendHeartbeat()
                except Exception:  # noqa: BLE001
                    pass
            if lost.is_set():
                out("[yellow]perdi a ligação com a placa; tentando de novo a cada 10 s…[/]")
                try:
                    iface.close()
                except Exception:  # noqa: BLE001
                    pass
                while True:
                    time.sleep(10.0)
                    try:
                        iface = connect(port=args.porta, host=args.rede, ble=args.bluetooth)
                    except RadarError:
                        continue
                    lost.clear()
                    radar.import_nodes(getattr(iface, "nodes", None))
                    out("📡 ligação refeita")
                    break
    except KeyboardInterrupt:
        pass
    finally:
        try:
            iface.close()
        except Exception:  # noqa: BLE001
            pass
    out("")
    out(report(store, hours=args.horas, my_pos=my_pos))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="malha-radar", description="Radar de malha: quem a placa LoRa (Meshtastic) ouve a partir de casa.")
    where = p.add_mutually_exclusive_group()
    where.add_argument("--porta", default="", help="porta USB da placa (padrão: a única CP210x ligada)")
    where.add_argument("--rede", default="", metavar="ENDEREÇO", help="a placa no Wi‑Fi de casa (IP ou nome)")
    where.add_argument("--bluetooth", default="", metavar="NOME", help="a placa por Bluetooth (nome, como Meshtastic_ecf0)")
    p.add_argument("--uma-vez", action="store_true", help="copia o que a placa já ouviu, mostra o relatório e sai")
    p.add_argument("--relatorio", action="store_true", help="só o relatório do que já foi anotado (não abre a placa)")
    p.add_argument("--horas", type=float, default=24.0, help="janela do relatório, em horas (padrão 24)")
    p.add_argument("--pasta", default=str(DEFAULT_DIR), help="onde o radar guarda o que ouviu (padrão data/malha)")
    p.add_argument("--bip", default=os.environ.get("ROBO_MESH_BIP_URL", "http://127.0.0.1:8765"), metavar="URL",
                   help="onde o Bip está ouvindo, para ele falar as novidades")
    p.add_argument("--mudo", action="store_true", help="não pede para o Bip falar")
    p.add_argument("--ler-mensagens", action="store_true", help="o Bip lê em voz alta o texto das mensagens (vêm de desconhecidos)")
    p.add_argument("--intervalo", type=float, default=20.0, help="segundos entre duas falas do Bip (padrão 20)")
    return p


def main(argv: list[str] | None = None) -> int:
    from rich.console import Console

    console = Console(highlight=False)
    try:
        return run(build_parser().parse_args(argv), console.print)
    except RadarError as exc:
        console.print(f"[red]radar:[/] {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
