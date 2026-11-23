"""Vigias das câmeras: o movimento que uma câmera da casa percebe acorda o Bip, que olha e decide o que fazer com o que viu.

    câmera (detecção de movimento dela) ──evento ONVIF──▶ foto de agora ──▶ modelo de visão ──▶ memória / vigia / aviso

**De fábrica, só memória.** Sem ninguém pedir nada, um movimento vira, no máximo a cada `camwatch_update_every_s`, uma olhada:
o Bip guarda a cena (`CameraMemory`), os objetos que aparecem nela (a caixa de areia, o sofá…) e, se algo relevante mudou, uma
observação na memória do dia. Ele fica sabendo o que acontece na casa e NÃO fala nem mostra nada: o nível de aviso vem da pessoa.

**Vigias** (`WatchRule`) são o que a pessoa pede — "fique a noite vendo quais gatos usam a caixa de areia da sala",
"toda noite a partir das 22h, qualquer movimento na câmera da sala: veja se é um gato e se ele está na caixa". Cada uma diz:

- onde: `cameras` (vazio = todas);
- quando: `days` (dia em que a janela COMEÇA; vazio = todos), `start`–`end` (pode atravessar a meia-noite; vazio = o dia
  todo), `once` (só a próxima janela) e `until` (validade);
- o gatilho: `movimento` (o evento da câmera; enquanto o movimento continua, confere de novo a cada `cooldown_s`) ou
  `intervalo` (a cada `every_min` minutos, com ou sem movimento);
- o que conferir: `check`, em palavras ("é um gato? está dentro da caixa de areia? de que cor?") — o modelo de visão
  descreve a imagem e só então diz se aconteceu;
- o que fazer quando acontece (`level`): `anotar` (padrão: registro da vigia + memória do dia), `mostrar` (a foto vira um
  cartão na tela, sem som), `avisar` (fala em voz alta) ou `decidir` (o próprio Bip escolhe entre os três, caso a caso);
- `photo` (guardar a foto de cada registro), `report` (`fim` da janela ou `HH:MM`: o resumo do que registrou; falado só com
  `report_speak`) e `aim` (apontar a câmera para um objeto no começo de cada janela).

O relatório também sai quando perguntam ("quais gatos usaram a caixa?"): a ferramenta `vigia` (`brain/tools/watch.py`).

**O que cada câmera vê.** Cada olhada devolve também os objetos da cena; um objeto visto duas vezes (ou achado por uma busca,
ou memorizado a pedido) passa a ser coisa que o Bip SABE — entra na memória ("na sala há uma caixa de areia") e deixa pedir
"me mostra a caixa de areia" sem dizer a câmera (`camera_for`).

Tudo fica em casa: os eventos e as fotos vêm da câmera pela rede local, e a imagem de uma vigia nunca vai a um modelo de fora.
Um giro da câmera (o próprio Bip mexendo nela) gera movimento: esses segundos são ignorados (`camwatch_ptz_quiet_s`).
"""

from __future__ import annotations

import difflib
import json
import queue
import re
import secrets
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .ipcam import NS, CameraAuthError, CameraError, fold, wsse_header

EV = "http://www.onvif.org/ver10/events/wsdl"
WSN = "http://docs.oasis-open.org/wsn/b-2"
WSA = "http://www.w3.org/2005/08/addressing"
MOTION_TOPICS = ("VideoSource/MotionAlarm", "RuleEngine/CellMotionDetector/Motion")
LEVELS = ("anotar", "mostrar", "avisar", "decidir")
TRIGGERS = ("movimento", "intervalo")
DAY_NAMES = ("seg", "ter", "qua", "qui", "sex", "sab", "dom")
KEEP_HITS = 200
KEEP_PHOTOS = 60
ITEM_CONFIRM = 2  # vezes que um objeto precisa aparecer para o Bip dar por sabido (o modelo pequeno às vezes inventa um)
MAX_ITEMS = 40

UPDATE_SYSTEM = "Você examina a imagem de uma câmera de segurança da casa e responde apenas JSON válido."
UPDATE_PROMPT = ('Descreva só o que a imagem mostra. Responda só este JSON: {"cena": "o que acontece agora, em uma frase curta", '
                 '"seres": ["pessoas e animais visíveis, um por item, ex.: gato preto, uma pessoa de camiseta azul"], '
                 '"itens": ["até 8 objetos e móveis fixos bem visíveis, um por item, ex.: sofá, caixa de areia, televisão"], '
                 '"relevante": true ou false}. relevante=true se há pessoa ou animal, ou algo fora do lugar; false para um cômodo '
                 "vazio e parado. Não invente o que não aparece; imagem escura ou vazia: listas vazias.")
RULE_PROMPT = ("Primeiro descreva o que realmente aparece na imagem; só depois responda à vigia: {check}. Responda só este JSON, nesta ordem: "
               '{{"vejo": "o que aparece e onde, em até duas frases", "aconteceu": true ou false, "duvida": true ou false, '
               '"detalhe": "a resposta à vigia em uma frase, com o que identifica quem/o quê (cor, tamanho, onde está)", '
               '"itens": ["objetos e móveis fixos bem visíveis"]}}. aconteceu=true só se o que a vigia procura está entre as coisas '
               "que você descreveu em `vejo`; duvida=true se a imagem está escura, borrada ou cortada demais para ter certeza.")
DECIDE_PROMPT = ("Você é {robot} e está vigiando a casa a pedido de {by}: “{check}”. A {cam} acabou de mostrar: “{text}”. Decida o que fazer AGORA: "
                 "'anotar' (só guardar; é o normal), 'mostrar' (pôr a foto na tela, sem som) ou 'avisar' (falar em voz alta — só se é "
                 'urgente, perigoso, ou exatamente o que a pessoa pediu para saber na hora). Responda só JSON: {{"acao": "anotar|mostrar|avisar"}}.')


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _json(text: str | None) -> dict:
    text = text or ""
    try:
        data = json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _words(value, n: int = 8, size: int = 48) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,;\n]", value)
    out = []
    for v in value if isinstance(value, list) else []:
        t = " ".join(str(v).split())[:size]
        if t and t.lower() not in ("nenhum", "nenhuma", "nada", "n/a"):
            out.append(t)
    return out[:n]


# =============================================================================== eventos da câmera (ONVIF PullPoint)
def parse_events(root: ET.Element, now: float) -> list[dict]:
    """A resposta do PullMessages → [{"topic", "state", "op", "ts"}] (o `tns1:` do tópico sai)."""
    out = []
    for msg in (el for el in root.iter() if _tag(el) == "NotificationMessage"):
        topic = next((" ".join((el.text or "").split()) for el in msg.iter() if _tag(el) == "Topic"), "")
        topic = "/".join(part.split(":")[-1] for part in topic.split("/"))
        inner = next((el for el in msg.iter() if _tag(el) == "Message" and el.get("UtcTime")), None)
        items = {el.get("Name"): el.get("Value") for el in msg.iter() if _tag(el) == "SimpleItem"}
        state = next((str(v).lower() == "true" for k, v in items.items() if k in ("State", "IsMotion")), False)
        ts = now
        if inner is not None:
            try:
                ts = datetime.strptime(inner.get("UtcTime", "")[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
            except ValueError:
                pass
        out.append({"topic": topic, "state": state, "op": inner.get("PropertyOperation", "") if inner is not None else "", "ts": ts})
    return out


class EventLink:
    """A assinatura de eventos de UMA câmera: `pull()` espera alguns segundos e devolve o que mudou nela.

    A câmera (Dahua por dentro) só entrega as mensagens se o pedido levar o endereço da assinatura no cabeçalho
    (WS-Addressing `To`); sem ele responde "Resource Unknown". A assinatura vence sozinha: é renovada na metade do prazo e
    refeita quando a câmera a esquece (reinício, queda do Wi-Fi). Não segura o cadeado da câmera: fotos e giros seguem.
    """

    TTL_S = 120
    WAIT_S = 6

    def __init__(self, cam, *, clock: Callable[[], float] = time.time) -> None:
        self.cam, self.clock = cam, clock
        self._ip: str | None = None
        self._addr = ""
        self._path = ""
        self._renewed = 0.0

    def _send(self, ip: str, path: str, action: str, to: str, body: str, timeout_s: float) -> ET.Element:
        ox = self.cam.onvif
        if ox._skew is None:  # noqa: SLF001 - o mesmo relógio que o resto da conversa com a câmera usa
            ox._skew = ox._clock_skew(ip)  # noqa: SLF001
        head = wsse_header(ox.user, ox.password, datetime.now(timezone.utc) + ox._skew).replace(  # noqa: SLF001
            "</s:Header>", f'<a:Action xmlns:a="{WSA}" s:mustUnderstand="1">{action}</a:Action>'
                           f'<a:To xmlns:a="{WSA}" s:mustUnderstand="1">{_esc(to)}</a:To></s:Header>')
        envelope = f'<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="{NS["s"]}">{head}<s:Body>{body}</s:Body></s:Envelope>'
        try:
            status, text = ox.post(f"http://{ip}/onvif/{path}", envelope, timeout_s)
        except Exception as exc:  # noqa: BLE001 - rede: vira uma frase
            raise CameraError(f"não respondeu ({type(exc).__name__})") from exc
        if status in (401, 403) or re.search(r"NotAuthorized|Unauthorized|FailedAuthentication", text or ""):
            raise CameraAuthError("recusou a chave de acesso")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise CameraError(f"mandou uma resposta ilegível aos eventos (HTTP {status})") from exc
        if status >= 400 or root.find(".//s:Fault", NS) is not None:
            raise CameraError(f"recusou o pedido de eventos (HTTP {status})")
        return root

    @property
    def open(self) -> bool:
        return bool(self._path)

    def subscribe(self) -> None:
        if self.cam.blocked_s > 0:
            raise CameraAuthError("a chave de acesso foi recusada há pouco")
        ip = self.cam.ip()
        root = self._send(ip, "event_service", f"{EV}/EventPortType/CreatePullPointSubscriptionRequest", f"http://{ip}/onvif/event_service",
                          f'<CreatePullPointSubscription xmlns="{EV}"><InitialTerminationTime>PT{self.TTL_S}S</InitialTerminationTime>'
                          "</CreatePullPointSubscription>", 8.0)
        addr = next(((el.text or "").strip() for el in root.iter() if _tag(el) == "Address"), "")
        if "/onvif/" not in addr:
            raise CameraError("não informou onde buscar os eventos")
        self._ip, self._addr, self._path, self._renewed = ip, addr, addr.split("/onvif/", 1)[1], self.clock()

    def pull(self) -> list[dict]:
        """Espera até `WAIT_S` por novidades. Levanta `CameraError` (e esquece a assinatura) se a câmera não respondeu."""
        try:
            if not self.open:
                self.subscribe()
            elif self.clock() - self._renewed > self.TTL_S / 2:
                self._send(self._ip, self._path, "http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/RenewRequest", self._addr,
                           f'<Renew xmlns="{WSN}"><TerminationTime>PT{self.TTL_S}S</TerminationTime></Renew>', 8.0)
                self._renewed = self.clock()
            root = self._send(self._ip, self._path, f"{EV}/PullPointSubscription/PullMessagesRequest", self._addr,
                              f'<PullMessages xmlns="{EV}"><Timeout>PT{self.WAIT_S}S</Timeout><MessageLimit>20</MessageLimit></PullMessages>',
                              self.WAIT_S + 8.0)
        except CameraAuthError as exc:
            self._path = ""
            self.cam._fail(exc)  # noqa: SLF001 - chave recusada: o resto do Bip também para de insistir por um tempo
            raise
        except CameraError:
            self._path = ""
            raise
        return parse_events(root, self.clock())

    def close(self) -> None:
        if not self.open:
            return
        try:
            self._send(self._ip, self._path, "http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/UnsubscribeRequest", self._addr,
                       f'<Unsubscribe xmlns="{WSN}"/>', 4.0)
        except CameraError:
            pass
        self._path = ""


# =============================================================================== quando: dias e horários
def parse_days(text) -> list[int]:
    """'todos' → [] · 'úteis' → seg–sex · 'fim de semana' → sáb, dom · 'seg, qua e sexta' → [0, 2, 4]."""
    if isinstance(text, list):
        text = ", ".join(str(t) for t in text)
    t = fold(str(text or ""))
    if not t or re.search(r"\btod[oa]s?\b|\bsempre\b|\bdiari", t):
        return []
    if "uteis" in t or "util" in t or "semana" in t and "fim" not in t:
        return [0, 1, 2, 3, 4]
    if "fim de semana" in t or "fins de semana" in t:
        return [5, 6]
    return sorted({i for i, d in enumerate(DAY_NAMES) if re.search(rf"\b{d}", t)})


def parse_hhmm(text) -> str:
    """'22h', '22:30', '6', '06h15' → 'HH:MM'; vazio ou inválido → ''."""
    m = re.search(r"(\d{1,2})\s*(?:[:h]\s*(\d{2})?)?", str(text or ""))
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    return f"{h:02d}:{mi:02d}" if h < 24 and mi < 60 else ""


def say_days(days: list[int]) -> str:
    if not days:
        return "todos os dias"
    if days == [0, 1, 2, 3, 4]:
        return "dias úteis"
    if days == [5, 6]:
        return "fins de semana"
    return ", ".join(DAY_NAMES[d] for d in days)


@dataclass
class WatchRule:
    id: str
    name: str
    check: str  # o que conferir, em palavras
    cameras: list[str] = field(default_factory=list)  # ids das câmeras; vazio = todas
    trigger: str = "movimento"
    every_min: int = 10  # com trigger=intervalo
    days: list[int] = field(default_factory=list)  # 0=seg … 6=dom (o dia em que a janela começa); vazio = todos
    start: str = ""  # "HH:MM"; vazio = o dia todo
    end: str = ""
    once: bool = False  # só a próxima janela
    until: float | None = None  # validade
    level: str = "anotar"
    cooldown_s: int = 45
    photo: bool = True
    report: str = ""  # "" | "fim" | "HH:MM"
    report_speak: bool = False
    aim: str = ""  # objeto para onde apontar a câmera no começo de cada janela
    by: str = ""
    by_id: int | None = None
    device_id: str | None = None
    enabled: bool = True
    created: float = field(default_factory=time.time)
    checks: int = 0
    hits: list[dict] = field(default_factory=list)  # {"ts", "camera", "text", "file"}
    reported: float = 0.0  # até quando o último relatório cobriu

    def covers(self, cam_id: str) -> bool:
        return not self.cameras or cam_id in self.cameras

    def window(self, now: datetime) -> tuple[datetime, datetime] | None:
        """A janela (início, fim) em que `now` cai, ou None se a vigia não vale agora."""
        if not self.enabled or (self.until is not None and now.timestamp() >= self.until):
            return None
        if not self.start or not self.end or self.start == self.end:
            if self.days and now.weekday() not in self.days:
                return None
            day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            return day, day + timedelta(days=1)
        sh, sm = (int(x) for x in self.start.split(":"))
        eh, em = (int(x) for x in self.end.split(":"))
        for back in (0, 1):  # a janela que começou ontem à noite ainda vale de madrugada
            begin = (now - timedelta(days=back)).replace(hour=sh, minute=sm, second=0, microsecond=0)
            finish = begin.replace(hour=eh, minute=em)
            if finish <= begin:
                finish += timedelta(days=1)
            if begin <= now < finish and (not self.days or begin.weekday() in self.days):
                return begin, finish
        return None

    def when(self) -> str:
        hours = f"das {self.start} às {self.end}" if self.start and self.end and self.start != self.end else "o dia todo"
        extra = " (só a próxima vez)" if self.once else ""
        if self.until is not None:
            extra += f" (até {datetime.fromtimestamp(self.until):%d/%m %H:%M})"
        return f"{say_days(self.days)}, {hours}{extra}"

    def public(self) -> dict:
        d = asdict(self)
        d["hits"] = self.hits[-20:]
        d["hit_count"] = len(self.hits)
        d["when"] = self.when()
        return d


# =============================================================================== o que cada câmera vê
STOP = {"de", "da", "do", "das", "dos", "a", "o", "as", "os", "um", "uma", "e", "em", "na", "no", "com", "para", "pra", "que"}


def item_key(name: str) -> str:
    return " ".join(w for w in fold(name).split() if w not in STOP)[:48]


def match_score(query: str, key: str) -> float:
    """Quanto a pergunta fala deste objeto: a fração das palavras dele que aparecem nela (pelo começo: 'caixinha' vale
    'caixa'). Sem a primeira palavra — o nome da coisa — é zero: 'gato' não é o 'arranhador do gato'."""
    q = [w for w in re.findall(r"[a-z0-9]+", fold(query)) if w not in STOP]
    words = key.split()
    if not words:
        return 0.0
    hit = [any(a[:4] == w[:4] and (len(w) < 4 or len(a) >= 4) for a in q) for w in words]
    return sum(hit) / len(words) if hit[0] else 0.0


def mentions(query: str, key: str) -> bool:
    """A pergunta fala deste objeto com todas as palavras dele?"""
    return match_score(query, key) == 1.0


class CameraMemory:
    """A cena mais recente e os objetos que o Bip já viu por cada câmera (`cameras_memoria.json`)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        try:
            self.data: dict[str, dict] = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def _cam(self, cam) -> dict:
        entry = self.data.setdefault(cam.id, {"items": {}})
        entry["name"], entry["room"] = cam.name, getattr(cam.cfg, "room", "") or ""
        return entry

    def note_scene(self, cam, text: str, beings: list[str], ts: float) -> None:
        with self._lock:
            self._cam(cam)["scene"] = {"text": text[:300], "beings": beings[:8], "ts": ts}
            self._save()

    def note_items(self, cam, names: list[str], ts: float, *, source: str = "visto", sure: bool = False) -> list[str]:
        """Conta mais uma vez cada objeto visto. Devolve os que ACABAM de virar coisa sabida (para irem à memória)."""
        fresh = []
        with self._lock:
            items = self._cam(cam)["items"]
            for name in names:
                key = item_key(name)
                if not key or len(key) < 3:
                    continue
                it = items.get(key)
                if it is None:
                    if len(items) >= MAX_ITEMS:  # sai o menos visto dos que ainda não são coisa sabida
                        loose = sorted((k for k, v in items.items() if not v.get("known")), key=lambda k: items[k]["times"])
                        if not loose:
                            continue
                        items.pop(loose[0])
                    it = items[key] = {"name": " ".join(name.split())[:48].lower(), "first": ts, "times": 0, "known": False, "source": source}
                it["times"] += 1
                it["last"] = ts
                if not it["known"] and (sure or it["times"] >= ITEM_CONFIRM):
                    it["known"], it["source"] = True, source if sure else it["source"]
                    fresh.append(it["name"])
            self._save()
        return fresh

    def forget(self, cam_id: str, name: str = "") -> int:
        with self._lock:
            entry = self.data.get(cam_id)
            if entry is None:
                return 0
            keys = [k for k in entry["items"] if not name or mentions(name, k)]
            for k in keys:
                entry["items"].pop(k)
            self._save()
            return len(keys)

    def items(self, cam_id: str, *, known: bool = True) -> list[dict]:
        entry = self.data.get(cam_id) or {}
        its = [v for v in (entry.get("items") or {}).values() if v.get("known") or not known]
        return sorted(its, key=lambda v: -v["times"])

    def scene(self, cam_id: str) -> dict | None:
        return (self.data.get(cam_id) or {}).get("scene")

    def find(self, query: str) -> list[tuple[str, dict]]:
        """As câmeras que já viram o que a frase menciona: [(id da câmera, objeto)] — o nome inteiro antes do nome pela
        metade ("o arranhador" acha "arranhador do gato"), as coisas sabidas antes das vistas de passagem."""
        scored = [(match_score(query, key), cid, it) for cid, entry in self.data.items() for key, it in (entry.get("items") or {}).items()]
        hits = sorted((h for h in scored if h[0] >= 0.5), key=lambda h: (-h[0], not h[2].get("known"), -h[2]["times"]))
        return [(cid, it) for _score, cid, it in hits]


# =============================================================================== o serviço
class CamWatch:
    """As vigias e a memória das câmeras. `look(cam, frame, system, prompt)` devolve o JSON do modelo de visão (trocável nos testes)."""

    def __init__(self, agent, registry, data_dir: Path, *, clock: Callable[[], float] = time.time,
                 look: Callable[[Any, Any, str, str], dict] | None = None, link_factory: Callable[[Any], EventLink] = EventLink,
                 inline: bool = False) -> None:
        self.agent, self.reg, self.clock = agent, registry, clock
        self.s = agent.s
        self.path = Path(data_dir) / "vigias.json"
        self.memory = CameraMemory(Path(data_dir) / "cameras_memoria.json")
        self.look = look or self._look
        self.link_factory = link_factory
        self.inline = inline  # testes: cada olhada roda na própria chamada
        self.on_note: Callable[[str], None] | None = None  # uma linha no terminal do Bip
        self.rules: list[WatchRule] = []
        self._lock = threading.RLock()
        self._load()
        self._jobs: queue.Queue = queue.Queue(maxsize=12)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._feeds: dict[str, threading.Thread] = {}
        self.feed_state: dict[str, dict] = {}  # por câmera: {"ok", "error", "motion", "last_motion", "events"}
        self._last_update: dict[str, float] = {}
        self._last_check: dict[tuple[str, str], float] = {}
        self._last_observed: dict[str, tuple[str, float]] = {}
        self._in_window: dict[str, tuple[float, float]] = {}  # vigia → janela em curso (início, fim)
        self.stats = {"motions": 0, "updates": 0, "checks": 0, "hits": 0, "skipped": 0}
        self.current = ""  # a olhada em curso, em palavras (para o menu "o que estou fazendo")
        self.current_at = 0.0

    # ------------------------------------------------------------------ cadastro
    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8")).get("rules", [])
        except (OSError, ValueError, AttributeError):
            raw = []
        for d in raw:
            try:
                self.rules.append(WatchRule(**{k: v for k, v in d.items() if k in WatchRule.__dataclass_fields__}))
            except TypeError:
                continue

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"rules": [asdict(r) for r in self.rules]}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    @property
    def hub(self):
        return getattr(self.reg, "cameras", None)

    def cameras(self) -> list:
        hub = self.hub
        return list(hub.cameras) if hub is not None else []

    def now_local(self) -> datetime:
        from brain.tools.basic import local_now

        tz = local_now(self.s).tzinfo
        return datetime.fromtimestamp(self.clock(), tz=tz)

    def add(self, **fields) -> WatchRule:
        rule = WatchRule(id=secrets.token_hex(3), **fields)
        with self._lock:
            self.rules.append(rule)
            self._persist()
        self.reg.publish("vigias", {"kind": "nova", "rule": rule.public()})
        return rule

    def find(self, ref: str = "") -> list[WatchRule]:
        ref = fold(" ".join(str(ref or "").split()))
        with self._lock:
            if not ref or ref in ("todas", "tudo", "todos"):
                return list(self.rules)
            return [r for r in self.rules if ref == r.id or ref in fold(r.name) or mentions(ref, item_key(r.name))
                    or mentions(r.name, item_key(ref))]

    def change(self, rule: WatchRule, **fields) -> WatchRule:
        with self._lock:
            for k, v in fields.items():
                if k in WatchRule.__dataclass_fields__ and v is not None:
                    setattr(rule, k, v)
            self._persist()
        self.reg.publish("vigias", {"kind": "mudou", "rule": rule.public()})
        return rule

    def remove(self, rule: WatchRule) -> None:
        with self._lock:
            self.rules = [r for r in self.rules if r.id != rule.id]
            self._in_window.pop(rule.id, None)
            self._persist()
        self.reg.publish("vigias", {"kind": "apagada", "id": rule.id})

    def active(self, cam_id: str | None = None) -> list[WatchRule]:
        now = self.now_local()
        with self._lock:
            return [r for r in self.rules if r.window(now) is not None and (cam_id is None or r.covers(cam_id))]

    # ------------------------------------------------------------------ o que as câmeras já viram
    def camera_for(self, text: str):
        """A câmera que já viu o que a frase menciona ("me mostra a caixa de areia" → a da sala), ou None."""
        hub = self.hub
        if hub is None or not text:
            return None
        for cid, _item in self.memory.find(text):
            cam = hub.by_id(cid)
            if cam is not None:
                return cam
        return None

    def learn(self, cam, names: list[str], *, source: str = "visto", sure: bool = False) -> list[str]:
        """Objetos vistos pela câmera. Devolve os que acabam de virar coisa sabida. Com `sure` (achado por uma busca, memorizado
        a pedido) o objeto entra também na memória de longo prazo do Bip ("a câmera da sala mostra a caixa de areia"); o que o
        modelo pequeno só listou de passagem fica na memória das câmeras, que é fácil de corrigir."""
        fresh = self.memory.note_items(cam, names, self.clock(), source=source, sure=sure)
        for name in fresh:
            if sure:
                room = getattr(cam.cfg, "room", "") or cam.name
                try:
                    with self.agent.lock:
                        self.agent.consolidator.remember_now(f"Na casa, a {cam.label} ({room}) mostra: {name}.", layer="life", kind="fato", importance=3)
                except Exception:  # noqa: BLE001 - a memória das câmeras continua valendo sem o fato
                    pass
            self._note(f"📹 {cam.label}: agora sei que aqui há {name}")
        return fresh

    def guidance(self) -> str:
        """O que o modelo precisa saber numa conversa: o que as câmeras já viram e as vigias que existem."""
        seen = []
        for cam in self.cameras():
            names = [it["name"] for it in self.memory.items(cam.id)[:10]]
            if names:
                seen.append(f"{cam.name}: {', '.join(names)}")
        out = ""
        if seen:
            out += (" Pelas câmeras você já viu — " + "; ".join(seen) + ". Se pedirem para ver ou saber de uma dessas coisas, use `camera` "
                    "na câmera que a viu, sem perguntar qual; se ela não estiver na imagem de agora, acao=procurar.")
        with self._lock:
            rules = [r for r in self.rules if r.enabled]
        if rules:
            out += " Vigias que você mantém: " + "; ".join(f"“{r.name}” ({r.when()}, {len(r.hits)} registro(s))" for r in rules[:6]) + "."
        return out

    # ------------------------------------------------------------------ movimento → trabalho
    def _busy(self, cam) -> bool:
        acts = getattr(self.reg, "activities", None)
        try:
            return acts is not None and any(a.key == f"camera:{cam.id or cam.name}" for a in acts.active())
        except Exception:  # noqa: BLE001
            return False

    def on_motion(self, cam, ts: float | None = None, *, ongoing: bool = False) -> str:
        """A câmera percebeu movimento (`ongoing`: o mesmo movimento, que continua). Devolve o que foi feito: 'vigia', 'memoria'
        ou o motivo de não olhar."""
        now = self.clock()
        self.stats["motions"] += 0 if ongoing else 1
        if now - float(getattr(cam, "moved_at", 0.0) or 0.0) < self.s.camwatch_ptz_quiet_s or self._busy(cam):
            return "giro"  # o próprio Bip mexendo na câmera
        due = [r for r in self.active(cam.id) if r.trigger == "movimento" and now - self._last_check.get((r.id, cam.id), 0.0) >= r.cooldown_s]
        if due:
            self._last_update[cam.id] = now  # a conferência de uma vigia já atualiza a memória desta câmera
            for r in due:
                self._last_check[(r.id, cam.id)] = now
            return self._submit(("check", cam, [r.id for r in due])) and "vigia" or "fila cheia"
        if self.s.camwatch_memory and now - self._last_update.get(cam.id, 0.0) >= self.s.camwatch_update_every_s:
            self._last_update[cam.id] = now
            return self._submit(("update", cam, [])) and "memoria" or "fila cheia"
        self.stats["skipped"] += 0 if ongoing else 1
        return "cedo"

    def _submit(self, job: tuple) -> bool:
        if self.inline:
            self._do(job)
            return True
        try:
            self._jobs.put_nowait(job)
        except queue.Full:
            return False
        return True

    def pending(self) -> int:
        """Olhadas esperando a vez (uma thread só olha, uma de cada vez)."""
        return self._jobs.qsize()

    def _do(self, job: tuple) -> None:
        kind, cam, rule_ids = job
        with self._lock:
            names = [r.name for r in self.rules if r.id in rule_ids]
        self.current_at = self.clock()  # o carimbo antes do texto: quem lê de outra thread nunca vê o texto novo com o tempo velho
        self.current = (f"Vigia “{', '.join(names)}”: conferindo a {cam.label}" if kind == "check" and names
                        else f"Apontando a {cam.label}" if kind == "aim" else f"Olhando pela {cam.label} (memória)")
        try:
            self._run_job(kind, cam, rule_ids)
        finally:
            self.current = ""

    def _run_job(self, kind: str, cam, rule_ids: list[str]) -> None:
        try:
            if kind == "update":
                self.update(cam)
            elif kind == "aim":
                self._aim(cam, rule_ids[0])
            else:
                with self._lock:
                    rules = [r for r in self.rules if r.id in rule_ids]
                frame = cam.snapshot()
                for rule in rules:
                    self.check(rule, cam, frame)
        except CameraError as exc:
            self._note(f"📹 {cam.label}: {exc}")
        except Exception as exc:  # noqa: BLE001 - uma olhada que falha não derruba a vigia
            self._note(f"📹 {cam.label}: não consegui olhar ({type(exc).__name__}: {str(exc)[:120]})")

    # ------------------------------------------------------------------ olhar
    def _look(self, cam, frame, system: str, prompt: str) -> dict:
        """Uma olhada do modelo de visão, sempre dentro de casa (sem `outside`, a imagem não vai a nível nenhum de fora)."""
        from brain.llm.client import image_message
        from brain.sim.camera import to_jpeg_b64

        a = self.agent
        jpeg = to_jpeg_b64(frame, a.s.vision_max_side)
        res = a.models.chat("camera.vigia", [{"role": "system", "content": system}, image_message(prompt, jpeg)], image=True,
                            thinking=False, json_mode=True, max_tokens=260, timeout_s=45.0)
        return _json(res.text)

    def _with_priority(self, background: bool, fn: Callable[[], Any]):
        """A conversa passa na frente: a olhada entra na faixa do modelo como trabalho de fundo (memória) ou reação (vigia)."""
        loop = getattr(self.agent, "loop", None)
        if loop is None or not hasattr(loop, "priority"):
            return fn()
        from brain.core.scheduler import Priority

        with loop.priority(Priority.BACKGROUND if background else Priority.REACTIVE, "vigia da câmera", 12.0):
            return fn()

    def update(self, cam, *, sure: bool = False) -> dict:
        """A olhada de fábrica: guarda a cena e os objetos; se algo relevante mudou, vira uma observação na memória do dia."""
        frame = cam.snapshot()
        out = self._with_priority(True, lambda: self.look(cam, frame, UPDATE_SYSTEM, UPDATE_PROMPT))
        now = self.clock()
        scene = " ".join(str(out.get("cena") or "").split())[:240]
        beings, items = _words(out.get("seres")), _words(out.get("itens"))
        self.stats["updates"] += 1
        if not scene:
            return {"scene": "", "items": [], "new": []}
        self.memory.note_scene(cam, scene, beings, now)
        fresh = self.learn(cam, items, source="memorizar" if sure else "visto", sure=sure)
        last_text, last_at = self._last_observed.get(cam.id, ("", 0.0))
        changed = difflib.SequenceMatcher(None, fold(scene), fold(last_text)).ratio() < 0.7
        if out.get("relevante") is True and (changed or now - last_at > 1800):
            self._last_observed[cam.id] = (scene, now)
            with self.agent.lock:
                self.agent.observe(f"pela {cam.label}: {scene}")
        self._note(f"📹 {cam.label}: {scene}")
        self.reg.publish("vigias", {"kind": "cena", "camera": cam.name, "scene": scene, "beings": beings})
        return {"scene": scene, "beings": beings, "items": items, "new": fresh}

    def check(self, rule: WatchRule, cam, frame) -> dict | None:
        """Uma conferência da vigia nesta imagem. Devolve o registro se aconteceu; None se não."""
        a = self.agent
        a.inflight = getattr(a, "inflight", 0) + 1  # a pessoa pediu esta vigia: o trabalho de fundo espera
        try:
            out = self._with_priority(False, lambda: self.look(cam, frame, UPDATE_SYSTEM, RULE_PROMPT.format(check=rule.check)))
        finally:
            a.inflight -= 1
        now = self.clock()
        self.stats["checks"] += 1
        seen = " ".join(str(out.get("vejo") or "").split())[:240]
        if seen:
            self.memory.note_scene(cam, seen, [], now)
        self.learn(cam, _words(out.get("itens")))
        with self._lock:
            rule.checks += 1
            if out.get("aconteceu") is not True:
                self._persist()
                self._note(f"📹 vigia “{rule.name}” ({cam.label}): nada — {seen or 'não deu para ver'}")
                return None
            text = " ".join(str(out.get("detalhe") or seen).split())[:240] or "aconteceu"
            entry = {"ts": now, "camera": cam.name, "text": text, "file": None, "doubt": out.get("duvida") is True}
            if rule.photo:
                entry["file"] = self._save_photo(rule, frame, now)
            rule.hits = [*rule.hits, entry][-KEEP_HITS:]
            self._persist()
        self.stats["hits"] += 1
        with a.lock:
            a.observe(f"vigia “{rule.name}” ({cam.label}): {text}")
        level = rule.level if rule.level != "decidir" else self._decide(rule, cam, text)
        self._note(f"📹 vigia “{rule.name}” ({cam.label}): {text} → {level}")
        self.reg.publish("vigias", {"kind": "registro", "rule": rule.id, "name": rule.name, "entry": entry, "level": level})
        if level in ("mostrar", "avisar") and entry["file"]:
            self.reg.announce({"kind": "mostrar", "device_id": rule.device_id, "who": rule.by,
                               "card": {"type": "imagem", "title": f"{rule.name} · {datetime.fromtimestamp(now):%H:%M}", "image": f"/api/tools/files/{entry['file']}"}})
        if level == "avisar":
            self.reg.announce({"kind": "aviso", "text": f"{rule.name}: {text}", "speak": True, "device_id": rule.device_id,
                               "person_id": rule.by_id, "vigia": rule.id})
        return entry

    def _decide(self, rule: WatchRule, cam, text: str) -> str:
        """`level="decidir"`: o próprio Bip escolhe o que fazer com o que viu. Na dúvida, só anota."""
        try:
            prompt = DECIDE_PROMPT.format(robot=self.s.robot_name, by=rule.by or self.s.owner_name, check=rule.check, cam=cam.label, text=text)
            res = self._with_priority(False, lambda: self.agent.models.chat("vigia.decidir", [{"role": "user", "content": prompt}],
                                                                           thinking=False, json_mode=True, max_tokens=60, timeout_s=30.0))
            choice = str(_json(res.text).get("acao") or "").lower()
        except Exception:  # noqa: BLE001
            choice = ""
        return choice if choice in ("anotar", "mostrar", "avisar") else "anotar"

    def _save_photo(self, rule: WatchRule, frame, now: float) -> str | None:
        try:
            import cv2

            folder = Path(self.reg.workspace) / "vigias"
            folder.mkdir(parents=True, exist_ok=True)
            file = f"{rule.id}-{datetime.fromtimestamp(now):%Y%m%d-%H%M%S}.jpg"
            if not cv2.imwrite(str(folder / file), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85]):
                return None
            for old in sorted(folder.glob(f"{rule.id}-*.jpg"))[:-KEEP_PHOTOS]:
                old.unlink(missing_ok=True)
            return f"vigias/{file}"
        except Exception:  # noqa: BLE001 - sem foto, o registro vale do mesmo jeito
            return None

    def _aim(self, cam, rule_id: str) -> None:
        """Começo da janela: se o objeto da vigia não está na imagem, a câmera gira até achar (em silêncio)."""
        from brain.tools import cameras as cam_tools

        rule = next((r for r in self.rules if r.id == rule_id), None)
        if rule is None or not rule.aim or self._busy(cam):
            return
        if cam_tools._find(self.agent, cam.snapshot(), rule.aim, check=False)["achou"]:  # noqa: SLF001
            self.learn(cam, [rule.aim], source="procurar", sure=True)
            return

        def run(act) -> None:
            out = cam_tools.search_camera(self.agent, cam, rule.aim, act)
            if out["achou"]:
                self.learn(cam, [rule.aim], source="procurar", sure=True)
            self._note(f"📹 vigia “{rule.name}”: " + (f"apontei a {cam.label} para {rule.aim}" if out["achou"] else f"não achei {rule.aim} com a {cam.label}"))

        self.reg.activities.start("apontar", f"apontar a {cam.label} para {rule.aim}", run, key=f"camera:{cam.id or cam.name}", timeout_s=420.0)

    # ------------------------------------------------------------------ relatórios
    def report(self, rule: WatchRule, since: float | None = None, until: float | None = None) -> str:
        """O que a vigia registrou no período (padrão: desde o último relatório), em uma frase por registro."""
        since = rule.reported if since is None else since
        hits = [h for h in rule.hits if h["ts"] > since and (until is None or h["ts"] <= until)]
        if not hits:
            return f"A vigia “{rule.name}” não registrou nada" + (f" desde {datetime.fromtimestamp(since):%d/%m %H:%M}" if since else "") + "."
        lines = "; ".join(f"{datetime.fromtimestamp(h['ts']):%H:%M} {h['text']}" + (" (com dúvida)" if h.get("doubt") else "") for h in hits[-30:])
        return f"A vigia “{rule.name}” registrou {len(hits)} vez(es): {lines}."

    def _deliver_report(self, rule: WatchRule, since: float, until: float) -> None:
        text = self.report(rule, since, until)
        with self._lock:
            rule.reported = until
            self._persist()
        with self.agent.lock:
            self.agent.observe(text)
        self._note(f"📹 {text}")
        self.reg.announce({"kind": "aviso", "text": text, "speak": bool(rule.report_speak), "device_id": rule.device_id, "person_id": rule.by_id,
                           "vigia": rule.id})

    # ------------------------------------------------------------------ relógio: janelas, intervalos, movimento que continua
    def tick(self, now_local: datetime | None = None) -> None:
        now_local = now_local or self.now_local()
        now = self.clock()
        cams = self.cameras()
        with self._lock:
            rules = list(self.rules)
        for rule in rules:
            win = rule.window(now_local)
            before = self._in_window.get(rule.id)
            if win is not None and before is None:  # a janela começou
                self._in_window[rule.id] = (win[0].timestamp(), win[1].timestamp())
                if rule.aim:
                    for cam in cams:
                        if rule.covers(cam.id):
                            self._submit(("aim", cam, [rule.id]))
            elif win is None and before is not None:  # a janela acabou
                self._in_window.pop(rule.id, None)
                if rule.report == "fim":
                    self._deliver_report(rule, max(before[0], rule.reported), now)
                if rule.once:
                    self.change(rule, enabled=False)
            if rule.enabled and re.fullmatch(r"\d\d:\d\d", rule.report or "") and now_local.strftime("%H:%M") == rule.report \
                    and now - rule.reported > 120:
                self._deliver_report(rule, rule.reported or now - 86400, now)
            if win is not None and rule.trigger == "intervalo":
                for cam in cams:
                    if rule.covers(cam.id) and now - self._last_check.get((rule.id, cam.id), 0.0) >= max(1, rule.every_min) * 60:
                        self._last_check[(rule.id, cam.id)] = now
                        self._submit(("check", cam, [rule.id]))
        for cam in cams:  # o evento só chega quando o movimento começa: enquanto ele dura, as vigias conferem de novo
            if self.feed_state.get(cam.id, {}).get("motion"):
                self.on_motion(cam, now, ongoing=True)

    # ------------------------------------------------------------------ threads
    def _note(self, text: str) -> None:
        if self.on_note is not None:
            try:
                self.on_note(text)
            except Exception:  # noqa: BLE001
                pass

    def _feed(self, cam) -> None:
        """Uma thread por câmera: ouve os eventos dela e avisa `on_motion`. Câmera que cai é tentada de novo, cada vez mais devagar."""
        link = self.link_factory(cam)
        st = self.feed_state.setdefault(cam.id, {"ok": False, "error": "", "motion": False, "last_motion": None, "events": 0})
        wait = 5.0
        while not self._stop.is_set() and any(c.id == cam.id for c in self.cameras()):
            try:
                events = link.pull()
            except CameraAuthError as exc:
                st.update(ok=False, error=str(exc), motion=False)
                self._stop.wait(max(60.0, float(getattr(cam, "blocked_s", 0.0)) + 5.0))
                continue
            except CameraError as exc:
                st.update(ok=False, error=str(exc), motion=False)
                self._stop.wait(wait)
                wait = min(120.0, wait * 2)
                continue
            except Exception as exc:  # noqa: BLE001 - a thread não morre por causa de uma resposta estranha
                st.update(ok=False, error=f"{type(exc).__name__}: {exc}"[:160], motion=False)
                self._stop.wait(30.0)
                continue
            wait = 5.0
            st.update(ok=True, error="")
            for ev in events:
                if ev["topic"] not in MOTION_TOPICS:
                    continue
                st["events"] += 1
                st["motion"] = ev["state"]
                if ev["state"]:
                    st["last_motion"] = ev["ts"]
                    self.on_motion(cam, ev["ts"])
        link.close()
        self._feeds.pop(cam.id, None)
        self.feed_state.pop(cam.id, None)

    def _sync_feeds(self) -> None:
        for cam in self.cameras():
            if cam.id not in self._feeds:
                t = threading.Thread(target=self._feed, args=(cam,), name=f"vigia-{cam.name}", daemon=True)
                self._feeds[cam.id] = t
                t.start()

    def start(self) -> None:
        if self._threads or not self.s.camwatch_enabled:
            return

        def clock_loop() -> None:
            while not self._stop.wait(2.0):
                try:
                    self._sync_feeds()
                    self.tick()
                except Exception:  # noqa: BLE001 - o relógio das vigias nunca para
                    pass

        def work_loop() -> None:
            while not self._stop.is_set():
                try:
                    job = self._jobs.get(timeout=1.0)
                except queue.Empty:
                    continue
                self._do(job)

        for fn, name in ((clock_loop, "vigias-relogio"), (work_loop, "vigias-olhar")):
            t = threading.Thread(target=fn, name=name, daemon=True)
            self._threads.append(t)
            t.start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict:
        with self._lock:
            rules = [r.public() for r in self.rules]
        active = {r.id for r in self.active()}
        cams = [{"id": c.id, "name": c.name, **self.feed_state.get(c.id, {"ok": False, "error": "ainda não ouvi esta câmera"}),
                 "scene": self.memory.scene(c.id), "items": [i["name"] for i in self.memory.items(c.id)]} for c in self.cameras()]
        return {"enabled": bool(self.s.camwatch_enabled), "running": bool(self._threads) and not self._stop.is_set(), "cameras": cams,
                "rules": [{**r, "active": r["id"] in active} for r in rules], "stats": dict(self.stats)}
