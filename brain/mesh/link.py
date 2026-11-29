"""A placa LoRa (Heltec V3 com Meshtastic) ligada no Bip: o rádio de longo alcance dele, que funciona sem internet.

Uma thread acha a placa (USB: a única ponte CP210x; ou Wi‑Fi, `ROBO_MESH_HOST`), abre a ligação com a biblioteca
`meshtastic`, reconecta quando o cabo volta e:

- anota o que o rádio ouve no mesmo radar do `scripts/malha-radar` (`Radar`/`Store`, `data/malha/`): nós, sinal,
  saltos, mensagens. Os eventos (nó novo, mensagem, pedido do botão da placa) ficam em `events()` para a thread
  principal do Bip (`brain/mesh/bridge.py`), como nos outros links de placa;
- manda texto pela malha com fôlego: uma mensagem a cada `TEXT_GAP_S`, no máximo `TEXT_PER_HOUR` por hora — o ar é
  de todo mundo — e sabe quando chegou (o "ack" do rádio de destino);
- fala com o rosto do OLED (`oled()`): pacotes na porta PRIVATE_APP endereçados à própria placa, que o firmware do Bip
  (`firmware/bip_mesh/src/BipLink.h`) entrega à tela sem transmitir nada.

Nada aqui importa a biblioteca `meshtastic` no topo: os testes passam um `opener` que devolve uma placa de mentira.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Iterable

from .radar import HELTEC_USB, Node, Radar, RadarError, Store, _my_info, clean, node_id

PRIVATE_APP = 256
TEXT_APP = 1
MAX_TEXT_BYTES = 200  # o pacote do Meshtastic leva ~230 bytes; o resto é do cabeçalho
TEXT_GAP_S = 2.5
TEXT_PER_HOUR = 60
ACK_WAIT_S = 300.0  # sem confirmação nesse tempo, a mensagem direta fica "sem confirmação" (o rádio parou de tentar)
OLED_ORDER = ("tchau", "oi", "ouvido", "alarme", "rosto", "modo", "fala", "diz", "diz2", "diz3", "vibra")  # numa rodada, nessa ordem
DIZ_MORE = ("diz2", "diz3")  # o resto de uma resposta longa: a placa junta ao "diz" que veio antes


def utf8_cut(text: str, limit: int) -> str:
    """Corta em `limit` bytes de UTF-8 sem partir uma letra acentuada."""
    b = text.encode("utf-8")
    if len(b) <= limit:
        return text
    return b[:limit].decode("utf-8", errors="ignore")


_BOARD_CHARS = str.maketrans({"…": "...", "“": '"', "”": '"', "„": '"', "«": '"', "»": '"', "‘": "'", "’": "'", "‚": "'",
                              "—": "-", "–": "-", "−": "-", "\u2010": "-", "\u2011": "-", "•": "-", " ": " ", " ": " "})


def board_text(text: str) -> str:
    """O texto como a tela da placa desenha: a fonte do Meshtastic só tem o Latin-1 (acentos do português sim; "…", aspas
    curvas e travessão viravam "¿"). Troca a pontuação tipográfica pela simples e tira o que a fonte não tem (emoji)."""
    import unicodedata

    t = unicodedata.normalize("NFC", (text or "").translate(_BOARD_CHARS))
    return "".join(c for c in t if ord(c) <= 0xFF and (c == " " or c.isprintable()))


WIFI_DISCOVER_S = 30.0  # sem a placa na USB, procura no Wi‑Fi (mDNS) no máximo a cada tanto
WIFI_DISCOVER_FAST_S = 4.0  # logo depois de perder a placa (ela reinicia e leva uns 15 s para entrar no Wi‑Fi): mais vezes
WIFI_FAST_WINDOW_S = 90.0
WIFI_SILENT_S = 90.0  # pelo Wi‑Fi, nada da placa nesse tempo (o QueueStatus do "oi" volta a cada 30 s): sumiu sem fechar
TCP_CONNECT_S = 15.0  # abrir e receber a configuração pelo Wi‑Fi
PROBE_SETTLE_S = 1.0  # folga entre a sonda (`reachable`) e a ligação de verdade
QUEUE_WAIT_S = 5.0
PROOF_WAIT_S = 6.0  # quanto o Bip espera a placa provar quem é (pelo Wi‑Fi)
PROOF_WAIT_USB_S = 1.5
NO_PROOF_RETRY_S = 600.0  # pela USB, um firmware que não respondeu à prova só é desafiado de novo depois disso
REPROVE_GAP_S = 10.0
API_PORT = 4403  # a API TCP do Meshtastic


def proof_mac(secret: str, nonce: str, node: str, ip: str) -> str:
    """A prova da placa (`B>prova <nonce>` → `P>prova <ip> <mac>`): HMAC-SHA256 de "prova <nonce> <id> <ip>" com o
    segredo do firmware, 16 hex — o mesmo do `ouvido`. Pelo Wi‑Fi qualquer aparelho da rede pode dizer o id e o número
    do nó da placa (são públicos); o segredo, só quem gravou o firmware."""
    import hashlib
    import hmac

    return hmac.new(secret.encode(), f"prova {nonce} {node} {ip}".encode(), hashlib.sha256).hexdigest()[:16]


def discover_boards(timeout: float = 3.0) -> list[dict]:
    """As placas Meshtastic que se anunciam no Wi‑Fi de casa (mDNS `_meshtastic._tcp`): [{"id", "ip", "port"}]. O
    firmware põe o id do nó (`!8fc42bb4`) no TXT; quem decide se é a nossa é o `MeshLink`, que ainda confere o nó depois
    de abrir."""
    try:
        import socket

        from zeroconf import ServiceBrowser, Zeroconf
    except ImportError:
        return []
    found: dict[str, dict] = {}

    class _Listener:
        def add_service(self, zc: Any, kind: str, name: str) -> None:
            info = zc.get_service_info(kind, name, int(timeout * 1000))
            if info is None:
                return
            props = {k.decode(errors="ignore"): (v or b"").decode(errors="ignore") for k, v in (info.properties or {}).items()}
            ips = [socket.inet_ntoa(a) for a in info.addresses if len(a) == 4]
            if props.get("id") and ips:
                found[name] = {"id": props["id"], "ip": ips[0], "port": int(info.port or API_PORT)}

        def update_service(self, *a: Any) -> None:
            return None

        def remove_service(self, *a: Any) -> None:
            return None

    zc = None
    try:
        zc = Zeroconf()
        ServiceBrowser(zc, "_meshtastic._tcp.local.", _Listener())
        time.sleep(timeout)
    except Exception:  # noqa: BLE001 - sem rede, sem mDNS: só não acha
        return []
    finally:
        if zc is not None:
            try:
                zc.close()
            except Exception:  # noqa: BLE001
                pass
    return list(found.values())


def reachable(ip: str, port: int = API_PORT, timeout: float = 1.5) -> bool:
    """A placa responde nesse endereço? (a biblioteca, sem isso, espera o sistema desistir — mais de um minuto)."""
    import socket

    try:
        with socket.create_connection((ip, port), timeout=timeout):
            pass
    except OSError:
        return False
    # a placa aceita um cliente por vez: se a ligação de verdade chega colada no fecho desta sonda, ela a derruba
    # junto (reset em 0,2 s, toda vez). Com 1 s de folga a ligação seguinte fica de pé.
    time.sleep(PROBE_SETTLE_S)
    return True


def heltec_ports(ports: Iterable[Any] | None = None, exclude: Iterable[str] = ()) -> list[str]:
    """As portas `cu.*` das pontes CP210x ligadas (no macOS a mesma placa aparece também como `tty.*`)."""
    if ports is None:
        try:
            from serial.tools import list_ports

            ports = list_ports.comports()
        except Exception:  # noqa: BLE001 - sem pyserial: nenhuma
            return []
    skip = set(exclude)
    found = sorted({p.device for p in ports if (getattr(p, "vid", None), getattr(p, "pid", None)) == HELTEC_USB} - skip)
    return [d for d in found if "/cu." in d] or found


def _one_shot_tcp() -> type:
    """A `TCPInterface` da biblioteca, com duas diferenças. Quando o socket fecha, ela não reconecta escondida — a placa
    aceita um cliente por vez e derruba o anterior: reconectar sozinha vira um vai‑e‑volta com o app ou o radar, e o
    Bip nem sabe que caiu —; avisa `connection.lost` e o `MeshLink` decide. E abre com prazo e com keepalive (sem eles,
    uma placa que some do Wi‑Fi prende a thread por minutos)."""
    import socket

    from meshtastic.tcp_interface import TCPInterface

    class OneShotTCP(TCPInterface):
        last_qs = 0.0  # o último QueueStatus (a placa manda um para cada comando: o "oi" de 30 s também)

        def _handleQueueStatusFromRadio(self, queueStatus: Any) -> None:
            self.last_qs = time.time()
            super()._handleQueueStatusFromRadio(queueStatus)

        def _waitConnected(self, timeout: float | None = None) -> None:
            # a biblioteca espera 30 s fixos aqui, sem olhar o prazo do construtor
            return super()._waitConnected(TCP_CONNECT_S if timeout is None else timeout)

        def _reconnect(self) -> None:
            self._wantExit = True  # o laço de leitura sai e a biblioteca publica connection.lost

        def myConnect(self) -> None:
            sock = socket.create_connection((self.hostname, self.portNumber), timeout=5.0)
            sock.settimeout(None)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                idle = getattr(socket, "TCP_KEEPALIVE", None) or getattr(socket, "TCP_KEEPIDLE", None)
                if idle is not None:
                    sock.setsockopt(socket.IPPROTO_TCP, idle, 20)
                for name, val in (("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3)):
                    if hasattr(socket, name):
                        sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), val)
            except OSError:
                pass
            self.socket = sock

    return OneShotTCP


class LibBoard:
    """A placa pela biblioteca `meshtastic`: o mínimo de que o `MeshLink` precisa, num lugar só."""

    def __init__(self, iface: Any, on_receive: Callable[[dict], None], on_lost: Callable[[], None],
                 on_node: Callable[[dict], None]) -> None:
        from pubsub import pub

        self.iface = iface
        self._pub = pub
        self.tcp = bool(getattr(iface, "hostname", None))
        self.last_rx = time.time()  # o último pacote que chegou dela (pelo Wi‑Fi, o QueueStatus também conta: idle_s)

        def received(packet: dict, interface: Any) -> None:
            if interface is self.iface:
                self.last_rx = time.time()
                on_receive(packet)

        # a pubsub guarda os ouvintes por referência fraca: estes três precisam viver enquanto a placa estiver aberta
        self._listeners = {
            "meshtastic.receive": received,
            "meshtastic.connection.lost": lambda interface: on_lost() if interface is self.iface else None,
            "meshtastic.node.updated": lambda node, interface: on_node(node) if interface is self.iface else None,
        }
        for topic, fn in self._listeners.items():
            pub.subscribe(fn, topic)

    @classmethod
    def open(cls, target: str, *, tcp: bool, **callbacks: Callable) -> "LibBoard":
        try:
            if tcp:
                iface = _one_shot_tcp()(target, timeout=int(TCP_CONNECT_S))
            else:
                from meshtastic.serial_interface import SerialInterface

                iface = SerialInterface(target)
        except ImportError:
            raise RadarError("falta a biblioteca meshtastic: rode  .venv/bin/python -m pip install -e '.[malha]'") from None
        except Exception as exc:  # noqa: BLE001 - a biblioteca levanta de tudo
            raise RadarError(f"não consegui falar com a placa ({target}): {type(exc).__name__}: {clean(exc, 160)}") from None
        return cls(iface, **callbacks)

    # ------------------------------------------------------------ o que o link usa
    @property
    def my_num(self) -> int | None:
        return getattr(getattr(self.iface, "myInfo", None), "my_node_num", None)

    @property
    def nodes(self) -> dict:
        return getattr(self.iface, "nodes", None) or {}

    def me(self) -> dict:
        try:
            return self.iface.getMyNodeInfo() or {}
        except Exception:  # noqa: BLE001
            return {}

    def radio(self) -> dict:
        """Região, modo e transmissão, do jeito que o app mostra."""
        try:
            from meshtastic.protobuf import config_pb2

            cfg = self.iface.localNode.localConfig
            lora = cfg.lora
            L = config_pb2.Config.LoRaConfig
            return {"region": L.RegionCode.Name(lora.region), "preset": L.ModemPreset.Name(lora.modem_preset), "tx": bool(lora.tx_enabled),
                    "wifi": bool(cfg.network.wifi_enabled)}  # o Wi‑Fi da placa: é por ele que vai a voz do microfone
        except Exception:  # noqa: BLE001 - versões diferentes mudam esses nomes
            return {}

    def idle_s(self) -> float:
        return time.time() - max(self.last_rx, float(getattr(self.iface, "last_qs", 0.0) or 0.0))

    def peer_ip(self) -> str:
        """Pelo Wi‑Fi, o IP do outro lado do socket (o nome do ROBO_MESH_HOST já resolvido)."""
        try:
            return str(self.iface.socket.getpeername()[0]) if self.tcp and self.iface.socket is not None else ""
        except (OSError, AttributeError):
            return ""

    def send(self, data: bytes, dest: int | str, *, port: int, want_ack: bool, on_ack: Callable[[dict], None] | None) -> int | None:
        if self.tcp:
            # pelo Wi‑Fi a placa pode sumir sem fechar o socket: a biblioteca então espera para sempre por espaço na fila
            # dela (`_queueHasFreeSpace`), e a thread da malha trava. Melhor dizer que caiu.
            connected = getattr(self.iface, "isConnected", None)
            deadline = time.time() + QUEUE_WAIT_S
            while True:  # a fila dela cheia: espera o próximo QueueStatus (a biblioteca desconta o espaço localmente)
                if connected is not None and not connected.is_set():
                    raise RadarError("a placa no Wi‑Fi parou de responder")
                q = getattr(self.iface, "queueStatus", None)
                if q is None or q.free > 0:
                    break
                if time.time() > deadline:
                    raise RadarError("a fila da placa no Wi‑Fi não anda")
                time.sleep(0.1)
        p = self.iface.sendData(data, destinationId=dest, portNum=port, wantAck=want_ack, onResponse=on_ack,
                                onResponseAckPermitted=on_ack is not None)
        return getattr(p, "id", None)

    def rearm(self, packet_id: int | None, on_ack: Callable[[dict], None]) -> None:
        """Volta a esperar a confirmação deste pacote: a biblioteca tira o ouvinte depois da primeira resposta, e a primeira
        pode ser só o "ack implícito" (um vizinho repetiu a mensagem), antes da confirmação do destino."""
        if packet_id is not None:
            self.iface._addResponseHandler(packet_id, on_ack, ackPermitted=True)

    def close(self) -> None:
        for topic, fn in self._listeners.items():
            try:
                self._pub.unsubscribe(fn, topic)
            except Exception:  # noqa: BLE001
                pass
        if self.tcp:
            # a biblioteca manda um "desconectar" ao fechar e espera espaço na fila da placa para isso: com a placa
            # sumida, esperaria para sempre. Esquece a fila e fecha numa thread com prazo.
            try:
                self.iface.queue.clear()
                self.iface.queueStatus = None
            except Exception:  # noqa: BLE001
                pass

            def shut() -> None:
                try:
                    self.iface.close()
                except Exception:  # noqa: BLE001
                    pass

            t = threading.Thread(target=shut, name="malha-fechar", daemon=True)
            t.start()
            t.join(timeout=5.0)
            return
        try:
            self.iface.close()
        except Exception:  # noqa: BLE001
            pass


class MeshLink:
    """A placa da malha. Os métodos públicos só enfileiram; a thread `malha-usb` conecta, manda e ouve."""

    name = "malha"

    def __init__(self, port: str = "auto", host: str = "", *, folder: Path | str = "data/malha",
                 opener: Callable[..., Any] | None = None, ports: Callable[[], list[str]] | None = None,
                 reserve: Callable[[str], bool] | None = None, exclude: Iterable[str] = (), scan_s: float = 3.0,
                 clock: Callable[[], float] = time.time, start: bool = True, wifi: bool = True,
                 discover: Callable[[], list[dict]] | None = None, probe: Callable[[str], bool] | None = None,
                 secret: str = "", proof_wait_s: float = PROOF_WAIT_S) -> None:
        self.port_cfg = (port or "auto").strip()
        self.host = (host or "").strip()
        # sem a placa na USB, a mesma placa pelo Wi‑Fi (a que já esteve no cabo: o id fica em placa.json)
        self.secret = (secret or "").strip()  # o mesmo do firmware: a placa prova quem é antes de valer pelo Wi‑Fi
        self.wifi = wifi and not self.host and self.port_cfg == "auto" and bool(self.secret)
        self.proof_wait_s = proof_wait_s
        self._proving: dict | None = None  # o desafio em curso: {"num", "nonce", "event", "got"}
        self._session: bytes | None = None  # a chave da sessão (da prova): assina os "P>" da placa
        self._session_seq = 0
        self._no_proof_usb = 0.0  # pela USB, este firmware não respondeu à prova (quando): não espera de novo a cada cabo
        self._last_nonce = 0
        self._reprove = False  # a placa assinou com outra chave (ou sem sessão aqui): provar de novo na thread da malha
        self._held: list[str] = []  # pedidos do botão que chegaram no meio de uma prova nova (conferidos depois dela)
        self._reproved_at = -1e9
        self._lost_at = -1e9
        self._discover = discover or discover_boards
        self._probe = probe or reachable
        self._last_discover = -1e9
        self.via = "wifi" if self.host else "usb"  # por onde está ligada agora
        self.board_ip = ""  # o IP da placa quando a ligação é pelo Wi‑Fi (o ouvido só aceita voz dele)
        self.wifi_ip = ""  # o IP do Wi‑Fi que a placa assinou na prova, pelo cabo ou pelo Wi‑Fi (a voz do Bip vai para ele)
        self.exclude = {p for p in exclude if p}
        self._opener = opener or LibBoard.open
        self._ports = ports or (lambda: heltec_ports(exclude=self.exclude))
        self.reserve = reserve  # pede a rosto/toque para não abrirem a porta; False = ainda não dá (alguém olhando)
        self.scan_s = scan_s
        self.clock = clock
        self.store = Store(folder)
        self._known_file = Path(folder) / "placa.json"
        self.known = self._load_known()
        self.radar = Radar(self.store, clock=clock)
        self.board: Any = None
        self.connected = False
        self.port: str | None = None
        self.my_id = ""
        self.my_name = ""
        self.my_short = ""
        self.battery: int | None = None
        self.voltage: float | None = None
        self.radio_cfg: dict = {}
        self.last_error = ""
        self.paused_until = 0.0
        self.sent = 0
        self.connects = 0
        self._lost = threading.Event()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._events: deque[dict] = deque(maxlen=200)
        self.messages: deque[dict] = deque(maxlen=60)  # as últimas mensagens de texto, recebidas e mandadas (painel, ferramenta)
        self._outbox: deque[dict] = deque(maxlen=40)
        self._waiting: list[dict] = []  # mandadas, esperando a confirmação do destino
        self._oled: dict[str, str] = {}  # o último comando de cada tipo ainda não mandado
        self._sent_at: deque[float] = deque(maxlen=TEXT_PER_HOUR)
        self._last_info = 0.0
        self._thread: threading.Thread | None = None
        if start:
            self._thread = threading.Thread(target=self._run, name="malha-usb", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------ para quem usa
    def events(self) -> list[dict]:
        out: list[dict] = []
        while self._events:
            try:
                out.append(self._events.popleft())
            except IndexError:
                break
        return out

    def send_text(self, text: str, to: str | int | None = None, *, why: str = "", name: str = "", urgent: bool = False) -> dict:
        """Põe uma mensagem na fila do rádio: `to` = id do nó (mensagem direta) ou None (o canal principal, para todos).
        Devolve o registro dela (o painel acompanha o `estado`: na fila → enviada → entregue | sem resposta).
        `urgent` (alarme da casa): passa na frente da fila e não conta no limite por hora — conversa nenhuma segura um alarme."""
        body = utf8_cut(" ".join(str(text or "").split()), MAX_TEXT_BYTES)
        if not body:
            raise ValueError("mensagem vazia")
        dest = None
        if to not in (None, "", "canal", "^all"):
            from .prefs import norm_node

            dest = norm_node(to)
            if dest is None:
                raise ValueError(f"destino inválido: {to!r}")
        now = self.clock()
        if not urgent:
            if len(self._outbox) >= 10:
                raise RuntimeError("a fila do rádio está cheia; espere as mensagens saírem")
            recent = [t for t in list(self._sent_at) if now - t < 3600]
            if len(recent) + len(self._outbox) >= TEXT_PER_HOUR:
                raise RuntimeError(f"já foram {TEXT_PER_HOUR} mensagens na última hora: o rádio descansa um pouco (o ar é de todo mundo)")
        item = {"ts": now, "mine": True, "to": dest or "canal", "to_name": (name or self._label(dest)) if dest else "canal", "text": body,
                "state": "na fila", "why": why, "id": None, "urgent": urgent}
        with self._lock:
            if urgent:
                self._outbox.appendleft(item)
            else:
                self._outbox.append(item)
            self.messages.append(item)
        self._wake.set()
        return item

    def oled(self, verb: str, arg: str = "") -> None:
        """Um comando para o rosto do OLED ("rosto feliz", "modo pensando", "fala …", "diz …", "alarme …", "oi", "tchau") ou
        para o motor de vibração da placa ("vibra toque|duplo|longo|alarme|parar").
        Só o último de cada tipo sai (o rosto quer o estado de agora, não a história)."""
        if verb not in OLED_ORDER:
            raise ValueError(f"comando do rosto desconhecido: {verb}")
        arg = utf8_cut(" ".join(board_text(str(arg or "")).split()), MAX_TEXT_BYTES - 2 - len(verb) - 1)
        with self._lock:
            if verb == "diz":  # uma resposta nova: os pedaços da anterior que ainda não saíram não se juntam a ela
                for more in DIZ_MORE:
                    self._oled.pop(more, None)
            self._oled[verb] = arg
        self._wake.set()

    def ask_wifi_ip(self) -> None:
        """Pelo cabo, pede à placa que conte de novo o IP do Wi‑Fi dela (uma prova nova, na thread da malha): ela pode
        ter entrado no Wi‑Fi depois de ligada ao Bip. O `REPROVE_GAP_S` segura a repetição."""
        if self.connected and self.via == "usb" and self.secret:
            # uma prova que não chegou logo depois de a placa ligar (ela ainda subia) não segura esta por 10 min
            self._no_proof_usb = 0.0
            self._reprove = True
            self._wake.set()

    def say_parts(self, parts: list[str]) -> None:
        """Uma resposta para a tela da placa em até 3 pedaços ("diz", "diz2", "diz3"), de uma vez só na fila: nenhum
        "diz" de outra thread entra no meio e fica com os pedaços desta."""
        verbs = ("diz",) + DIZ_MORE
        args = [utf8_cut(" ".join(board_text(str(p or "")).split()), MAX_TEXT_BYTES - 2 - len(v) - 1) for v, p in zip(verbs, parts)]
        if not args:
            return
        with self._lock:
            for v in verbs:
                self._oled.pop(v, None)
            self._oled.update(zip(verbs, args))
        self._wake.set()

    def pause(self, seconds: float = 180.0) -> None:
        """Solta a porta por um tempo (para gravar o firmware): fecha agora e só volta depois de `seconds` ou de `resume()`."""
        self.paused_until = self.clock() + max(1.0, seconds)
        self._drop("pausada para gravar")
        self._wake.set()

    def resume(self) -> None:
        self.paused_until = 0.0
        self._wake.set()

    @property
    def paused(self) -> bool:
        return self.clock() < self.paused_until

    def node(self, ident: str) -> Node | None:
        """Um nó pelo id, nome curto ou nome (sem caixa nem acento)."""
        from .prefs import norm_node

        nid = norm_node(ident)
        if nid and nid in self.store.nodes:
            return self.store.nodes[nid]
        want = _fold(ident)
        for n in list(self.store.nodes.values()):  # a thread da biblioteca acrescenta nós enquanto isto roda
            if want and want in (_fold(n.name), _fold(n.short)):
                return n
        return None

    def status(self) -> dict:
        now = self.clock()
        heard = [n for n in list(self.store.nodes.values()) if now - n.last < 3600 and not n.mqtt]
        return {"connected": self.connected, "port": self.port or self.host or None, "via": self.via,
                "known_board": self.known.get("id") or None,
                "id": self.my_id, "name": self.my_name, "short": self.my_short, "battery": self.battery, "voltage": self.voltage,
                "radio": self.radio_cfg, "known": len(self.store.nodes), "heard_1h": len(heard),
                "paused_s": max(0, round(self.paused_until - now)) if self.paused else 0, "last_error": self.last_error,
                "sent": self.sent, "queued": len(self._outbox)}

    def close(self) -> None:
        if self.connected:
            self.oled("tchau")
            try:
                self._flush_oled()
            except Exception:  # noqa: BLE001 - só uma cortesia ao rosto: o desligamento segue
                with self._lock:
                    self._oled.clear()
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        self._drop(quiet=True)

    # ------------------------------------------------------------ a thread
    def _label(self, nid: str | None) -> str:
        n = self.store.nodes.get(nid or "")
        return n.label if n is not None else (nid or "")

    def _targets(self) -> list[tuple[str, bool]]:
        if self.host:
            return [(self.host, True)]
        if self.port_cfg != "auto":
            return [(self.port_cfg, False)]
        found = self._ports()
        if len(found) > 1:
            self.last_error = "há mais de uma placa CP210x na USB: diga qual é a da malha em ROBO_MESH_PORT (" + ", ".join(found) + ")"
            return []
        if found:
            return [(p, False) for p in found]
        return [(ip, True) for ip in self._wifi_targets()]

    def _wifi_targets(self) -> list[str]:
        """Sem a placa na USB: a mesma placa no Wi‑Fi. Primeiro o último IP dela (se responder), e a cada
        `WIFI_DISCOVER_S` o mDNS (o IP pode ter mudado). Só a placa que já esteve no cabo — nunca outra da rede."""
        want = self.known.get("id")
        if not self.wifi or not want:
            return []
        out: list[str] = []
        last = self.known.get("ip") or ""
        now = self.clock()
        gap = WIFI_DISCOVER_FAST_S if (not last or now - self._lost_at < WIFI_FAST_WINDOW_S) else WIFI_DISCOVER_S
        if last and self._probe(last):
            out.append(last)
        elif now - self._last_discover >= gap:
            self._last_discover = now
            for b in self._discover():
                if b.get("id") == want and b.get("ip") and b["ip"] not in out:
                    out.append(b["ip"])
        return out

    def _prove(self, board: Any, num: Any, node: str) -> str | None:
        """Pede à placa que prove quem é (`B>prova <nonce>`) e espera a resposta assinada (`P>prova <ip> <mac>`). Devolve
        o IP do Wi‑Fi que ela assinou ("-" se não está no Wi‑Fi), ou None se não provou (firmware antigo, sem segredo,
        ou não é ela)."""
        if not self.secret or not isinstance(num, int) or not node:
            return None
        tcp = bool(getattr(board, "tcp", False))
        if not tcp and self._no_proof_usb and self.clock() - self._no_proof_usb < NO_PROOF_RETRY_S:
            return None
        # o nonce só cresce (hora em ms + sorteio): a placa recusa um pedido velho repetido por alguém da rede
        n = max((int(time.time() * 1000) << 16) | secrets.randbits(16), self._last_nonce + 1) & ((1 << 64) - 1)
        self._last_nonce = n
        nonce = f"{n:016x}"
        import hashlib
        import hmac as _hmac

        asked = _hmac.new(self.secret.encode(), f"pedir prova {nonce}".encode(), hashlib.sha256).hexdigest()[:16]
        st = {"num": num, "nonce": nonce, "node": node, "event": threading.Event(), "got": None}
        self._proving = st
        try:
            board.send(f"B>prova {nonce} {asked}".encode(), num, port=PRIVATE_APP, want_ack=False, on_ack=None)
            # pela USB a resposta chega em milissegundos (e um firmware antigo nem responde: não vale esperar muito)
            st["event"].wait(self.proof_wait_s if tcp else min(self.proof_wait_s, PROOF_WAIT_USB_S))
        except Exception:  # noqa: BLE001 - a porta caiu no meio: não provou
            return None
        finally:
            self._proving = None
        if st["got"] is None:
            if not tcp:
                self._no_proof_usb = self.clock()
            return None
        self._no_proof_usb = 0.0
        self._session = _hmac.new(self.secret.encode(), f"sessao {nonce}".encode(), hashlib.sha256).digest()
        self._session_seq = 0
        return st["got"]

    def _signed_request(self, text: str) -> str | None:
        """Um pedido do botão ("casa 7 <mac>") assinado com a chave da sessão e com o contador subindo: devolve "casa".
        Sem sessão (pela USB, com firmware antigo), o texto como veio. Pelo Wi‑Fi, só o assinado vale."""
        parts = text.split()
        signed = len(parts) >= 3 and parts[-2].isdigit() and len(parts[-1]) == 16 and all(c in "0123456789abcdef" for c in parts[-1])
        if signed and self._session is not None:
            import hashlib
            import hmac as _hmac

            body = " ".join(parts[:-1])
            seq = int(parts[-2])
            want = _hmac.new(self._session, body.encode(), hashlib.sha256).hexdigest()[:16]
            if _hmac.compare_digest(parts[-1], want) and seq > self._session_seq:
                self._session_seq = seq
                return " ".join(parts[:-2])
        if signed:
            # a placa assina com uma chave que o Bip não tem (a prova se perdeu, ou outra prova trocou a sessão dela):
            # prova de novo. Pelo cabo o pedido vale assim mesmo; pelo Wi‑Fi, não
            self._reprove = True
            self._no_proof_usb = 0.0
            return " ".join(parts[:-2]) if self.via == "usb" else None
        if self.via == "wifi":
            return None
        return text

    def _check_proof(self, text: str) -> None:
        """`P>prova <ip> <mac>` (thread da biblioteca), durante um desafio."""
        st = self._proving
        if st is None:
            return
        parts = text.split()
        if len(parts) != 3 or parts[0] != "prova":
            return
        import hmac as _hmac

        ip, mac = parts[1], parts[2]
        if _hmac.compare_digest(mac, proof_mac(self.secret, st["nonce"], st["node"], ip)):
            st["got"] = ip
            st["event"].set()

    def _forget_ip(self) -> None:
        if "ip" in self.known:
            self.known.pop("ip", None)
            try:
                self._known_file.write_text(json.dumps(self.known))
            except OSError:
                pass
        self._last_discover = -1e9  # procura no mDNS já na próxima volta

    def _load_known(self) -> dict:
        try:
            data = json.loads(self._known_file.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _remember(self, **fields: str) -> None:
        if all(self.known.get(k) == v for k, v in fields.items()):
            return
        self.known.update(fields)
        try:
            self._known_file.parent.mkdir(parents=True, exist_ok=True)
            self._known_file.write_text(json.dumps(self.known))
        except OSError:
            pass

    def _connect(self) -> bool:
        for target, tcp in self._targets():
            if not tcp and self.reserve is not None and not self.reserve(target):
                continue
            self._lost.clear()
            try:
                board = self._opener(target, tcp=tcp, on_receive=self._on_receive, on_lost=self._lost.set, on_node=self._on_node)
            except RadarError as exc:
                self.last_error = str(exc)
                continue
            if self.paused or self._stop.is_set():  # pediram a porta (gravar) enquanto ela abria: devolve na hora
                try:
                    board.close()
                except Exception:  # noqa: BLE001
                    pass
                return False
            num = board.my_num
            got = node_id(num) if isinstance(num, int) else ""
            proved_ip = self._prove(board, num, got)
            if self.paused or self._stop.is_set():  # pediram a porta (gravar) durante a prova: devolve já
                try:
                    board.close()
                except Exception:  # noqa: BLE001
                    pass
                return False
            peer = (getattr(board, "peer_ip", lambda: "")() or target) if tcp else ""
            why = ""
            if tcp and not self.secret:
                why = "sem o segredo da placa (data/malha/segredo), o Bip não tem como confiar nela pelo Wi‑Fi"
            elif tcp and not self.host and got != self.known.get("id"):
                why = f"no Wi‑Fi, {target} não é a placa da malha ({got or 'sem id'})"
            elif tcp and proved_ip != peer:
                # o número do nó qualquer um diz; o segredo, não. E o IP assinado é o dela: ninguém repassa a prova da
                # placa de verdade como se fosse sua
                why = (f"no Wi‑Fi, {target} não provou ser a placa da malha" if proved_ip is None
                       else f"no Wi‑Fi, a prova veio de outro endereço ({proved_ip}, não {peer})")
            if why:
                self.last_error = why
                if target == self.known.get("ip") and (proved_ip is not None or "não é a placa" in why):
                    self._forget_ip()  # outra placa (ou a prova de outro endereço) neste IP; uma prova que só não chegou não
                try:
                    board.close()
                except Exception:  # noqa: BLE001
                    pass
                continue
            self.board, self.port, self.connected = board, target, True
            self.via, self.board_ip = ("wifi", peer) if tcp else ("usb", "")
            self.wifi_ip = peer if tcp else (proved_ip if proved_ip and proved_ip != "-" else "")
            self.connects += 1
            self.last_error = ""
            self.radar.my_num = num
            self.my_id = got
            if got and not self.host:
                # o IP só fica guardado quando a placa o assinou (pela USB ela conta o IP do Wi‑Fi dela, se estiver nele)
                ip_ok = proved_ip if proved_ip and proved_ip != "-" else None
                self._remember(id=got, **({"ip": ip_ok} if ip_ok else {}))
            self._refresh_info(force=True)
            news = self.radar.import_nodes(board.nodes)
            self._events.append({"ev": "conectado", "port": target, "name": self.my_name, "id": self.my_id, "novos": len(news),
                                 "radio": dict(self.radio_cfg)})
            return True
        return False

    def _refresh_info(self, *, force: bool = False) -> None:
        now = self.clock()
        if not force and now - self._last_info < 60:
            return
        self._last_info = now
        board = self.board
        if board is None:
            return
        me = board.me()
        _, pos, name = _my_info(board.iface) if hasattr(board, "iface") else (None, None, "")
        user = me.get("user") or {}
        self.my_name = clean(user.get("longName"), 40) or name or self.my_id
        self.my_short = clean(user.get("shortName"), 8)
        metrics = me.get("deviceMetrics") or {}
        lvl = metrics.get("batteryLevel")
        self.battery = int(lvl) if isinstance(lvl, (int, float)) else None  # 101 = no cabo, sem bateria
        v = metrics.get("voltage")
        self.voltage = round(float(v), 2) if isinstance(v, (int, float)) else None
        if pos:
            self.radar.my_pos = pos
        self.radio_cfg = board.radio() or self.radio_cfg

    def _drop(self, why: str = "", *, quiet: bool = False) -> None:
        with self._lock:
            board, was = self.board, self.connected
            self.board, self.connected = None, False
        if was:
            self._lost_at = self.clock()  # nos próximos instantes a placa é procurada no Wi‑Fi mais vezes
        self.board_ip = ""
        self.wifi_ip = ""
        self._session = None
        if "gravar" in why:
            self._no_proof_usb = 0.0  # o firmware pode ter sido regravado
        if board is not None:
            try:
                board.close()
            except Exception:  # noqa: BLE001
                pass
        if was and not quiet:
            self._events.append({"ev": "desconectado", "port": self.port, "why": why})

    def _run(self) -> None:
        while not self._stop.is_set():
            if self.paused:
                if self.board is not None:
                    self._drop("pausada para gravar")
                self._wake.wait(1.0)
                self._wake.clear()
                continue
            if not self.connected:
                try:
                    ok = self._connect()
                except Exception as exc:  # noqa: BLE001 - a placa respondeu algo estranho na partida: fecha e tenta de novo
                    self.last_error = f"{type(exc).__name__}: {clean(exc, 120)}"
                    self._drop("erro ao abrir", quiet=True)
                    ok = False
                if not ok:
                    self._wake.wait(self.scan_s)
                    self._wake.clear()
                    continue
            board = self.board
            if self.via == "wifi" and board is not None and getattr(board, "idle_s", lambda: 0.0)() > WIFI_SILENT_S:
                self._lost.set()  # sumiu do Wi‑Fi sem fechar (bateria, alcance): o socket não avisa
            if self._lost.is_set():
                self.last_error = "perdi a ligação com a placa"
                self._drop("cabo solto, placa reiniciando ou fora do Wi‑Fi")
                continue
            board = self.board
            if self._reprove and self.clock() - self._reproved_at >= REPROVE_GAP_S and board is not None:
                # a mesma ligação, já aceita: segue ligada (as mensagens continuam chegando); só a sessão é refeita
                self._reprove = False
                self._reproved_at = self.clock()
                got = self._prove(board, board.my_num, self.my_id)
                held, self._held = self._held, []
                if self.board is not board:  # caiu ou pausaram no meio: a sessão de uma placa fechada não vale
                    self._session = None
                    continue
                if self.via == "wifi" and got != self.board_ip:
                    self.last_error = ("a placa no Wi‑Fi não provou de novo quem é" if got is None
                                       else f"no Wi‑Fi, a prova nova veio de outro endereço ({got})")
                    self._drop("sem prova")
                    continue
                if self.via == "usb" and got is not None:  # pelo cabo, a prova conta o IP do Wi‑Fi de agora
                    self.wifi_ip = got if got != "-" else ""
                for text in held:  # os apertos do meio da prova, com a sessão nova
                    what = self._signed_request(text)
                    if what is not None:
                        self._events.append({"ev": "pedido", "what": clean(what, 20).lower()})
            try:
                self._flush_oled()
                self._flush_text()
                self._expire_acks()
                self._refresh_info()
            except Exception as exc:  # noqa: BLE001 - a porta caiu no meio do envio
                self.last_error = f"{type(exc).__name__}: {clean(exc, 120)}"
                self._drop("erro ao mandar")
                continue
            self._wake.wait(0.25)
            self._wake.clear()

    def _flush_oled(self) -> None:
        with self._lock:
            pending, self._oled = self._oled, {}
        if not pending:
            return
        board = self.board
        order = [v for v in OLED_ORDER if v in pending]
        if board is None or self.radar.my_num is None:
            self._requeue_oled(pending, order)
            return
        for n, verb in enumerate(order):
            msg = ("B>" + verb + (" " + pending[verb] if pending[verb] else "")).encode("utf-8")
            try:
                board.send(msg, self.radar.my_num, port=PRIVATE_APP, want_ack=False, on_ack=None)
            except Exception:
                self._requeue_oled(pending, order[n:])  # a porta caiu no meio: o resto sai quando ela voltar
                raise

    def _requeue_oled(self, pending: dict[str, str], verbs: list[str]) -> None:
        """Devolve à fila o que não saiu, sem passar por cima de um comando mais novo do mesmo tipo — e sem pedaços de
        uma resposta velha quando já há um "diz" novo esperando."""
        with self._lock:
            newer_diz = "diz" in self._oled
            for verb in verbs:
                if verb in DIZ_MORE and newer_diz:
                    continue
                self._oled.setdefault(verb, pending[verb])

    def _flush_text(self) -> None:
        now = self.clock()
        if not self._outbox or (self._sent_at and now - self._sent_at[-1] < TEXT_GAP_S):
            return
        with self._lock:
            item = self._outbox.popleft()
        board = self.board
        if board is None:
            item["state"] = "não enviada (placa desligada)"
            return
        dest = item["to"] if item["to"] != "canal" else "^all"
        direct = dest != "^all"

        def on_ack(packet: dict) -> None:  # thread da biblioteca
            routing = ((packet or {}).get("decoded") or {}).get("routing") or {}
            err = routing.get("errorReason", "NONE")
            with self._lock:
                if err not in ("NONE", 0):
                    item["state"] = "sem resposta" if err in ("MAX_RETRANSMIT", "NO_RESPONSE", "TIMEOUT") else f"falhou ({err})"
                elif not direct or node_id(packet.get("from", 0)) == item["to"]:
                    item["state"] = "entregue" if direct else "transmitida"
                else:  # ack implícito: um vizinho repetiu a mensagem; a confirmação do destino ainda pode vir
                    item["state"] = "a caminho"
                    rearm = getattr(board, "rearm", None)
                    if rearm is not None:
                        try:
                            rearm(item.get("id"), on_ack)
                        except Exception:  # noqa: BLE001
                            pass
            self._events.append({"ev": "entrega", "item": dict(item)})

        item["state"] = "enviada"  # antes de mandar: a recusa da própria placa pode chegar antes de `send` voltar
        item["sent_ts"] = now
        try:
            item["id"] = board.send(item["text"].encode("utf-8"), dest, port=TEXT_APP, want_ack=True, on_ack=on_ack)
        except Exception:
            item["state"] = "não enviada (erro na porta)"
            raise
        self._sent_at.append(now)
        self.sent += 1
        if direct:
            self._waiting.append(item)

    def _expire_acks(self) -> None:
        """Mensagem direta sem confirmação depois de ACK_WAIT_S: o rádio já desistiu de repetir; diz isso em vez de
        "a caminho" para sempre."""
        now = self.clock()
        keep = []
        for item in self._waiting:
            if item["state"] in ("enviada", "a caminho"):
                if now - item.get("sent_ts", now) >= ACK_WAIT_S:
                    with self._lock:
                        item["state"] = "sem confirmação"
                    self._events.append({"ev": "entrega", "item": dict(item)})
                else:
                    keep.append(item)
        self._waiting = keep

    # ------------------------------------------------------------ o que chega (thread da biblioteca)
    def _on_receive(self, packet: dict) -> None:
        decoded = packet.get("decoded") if isinstance(packet.get("decoded"), dict) else {}
        port = str(decoded.get("portnum") or "")
        frm = packet.get("from")
        payload = decoded.get("payload") or b""
        if isinstance(payload, str):
            payload = payload.encode("utf-8", errors="ignore")
        internal = packet.get("transportMechanism") in (None, "TRANSPORT_INTERNAL", 0)  # do rádio vem TRANSPORT_LORA
        st = self._proving
        is_proof = port == "PRIVATE_APP" and payload[:8] == b"P>prova " and internal
        if st is not None and is_proof and frm == st["num"]:
            self._check_proof(payload[2:].decode("utf-8", errors="ignore"))
            return
        if not self.connected:
            return  # a placa ainda não foi aceita (pelo Wi‑Fi, pode nem ser ela): nada do que ela manda vale, só a prova
        if port == "PRIVATE_APP":
            # só o botão da própria placa ("P>…"); os comandos do Bip voltam como eco ("B>…") e são ignorados
            if is_proof or payload[:8] == b"P>prova ":
                return
            if st is not None and payload[:2] == b"P>" and frm == self.radar.my_num and internal:
                if len(self._held) < 4:  # no meio de uma prova nova a sessão está mudando: confere depois dela
                    self._held.append(payload[2:].decode("utf-8", errors="ignore"))
                return
            if frm == self.radar.my_num and payload[:2] == b"P>" and internal:
                what = self._signed_request(payload[2:].decode("utf-8", errors="ignore"))
                if what is None:
                    self.last_error = "um pedido do botão sem a assinatura da placa foi ignorado"
                    return
                self._events.append({"ev": "pedido", "what": clean(what, 20).lower()})
            return
        for ev in self.radar.on_packet(packet):
            if ev.kind == "novo":
                self._events.append({"ev": "novo", "id": ev.node.id, "name": ev.node.spoken, "how": _how(ev.node, self.radar)})
            elif ev.kind == "mensagem":
                item = {"ts": self.clock(), "mine": False, "from": ev.node.id, "from_name": ev.node.label, "text": ev.text,
                        "dm": ev.direct_message, "pki": bool(packet.get("pkiEncrypted")), "pubkey": packet.get("publicKey") or "", "channel": packet.get("channel", 0),
                        "snr": packet.get("rxSnr"), "hops": ev.node.hops, "mqtt": ev.node.mqtt,
                        "via": self.via}  # pelo Wi‑Fi nada disto vem assinado: a ponte não aceita como fala de dono
                with self._lock:
                    self.messages.append(item)
                self._events.append({"ev": "mensagem", **item})

    def _on_node(self, node: dict) -> None:
        if not self.connected:
            return  # uma placa ainda não aceita não mexe nos nomes guardados (os dela entram por import_nodes depois)
        self.radar.learn_user(node)


def _how(n: Node, radar: Radar) -> str:
    from .radar import how_far

    return how_far(n, radar.distance(n))


def _fold(text: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c)).strip()


def port_names(port: str) -> set[str]:
    """A porta e o outro nome dela no macOS (cu.* ↔ tty.*)."""
    names = {port}
    for a, b in (("/dev/cu.", "/dev/tty."), ("/dev/tty.", "/dev/cu.")):
        if port.startswith(a):
            names.add(b + port[len(a):])
    return names


def reserve_for(sim: Any) -> Callable[[str], bool]:
    """A reserva da porta da malha: rosto e toque (que procuram nas portas USB) param de abri-la. Devolve False enquanto
    um deles estiver olhando a porta bem agora — a malha tenta de novo na próxima volta."""

    def reserve(port: str) -> bool:
        names = port_names(port)
        links = [getattr(getattr(sim, "body", None), "face", None), getattr(getattr(sim, "touch", None), "link", None)]
        for link in links:
            exclude = getattr(link, "exclude", None)
            if isinstance(exclude, set):
                exclude.update(names)
        return not any(getattr(link, "probing", None) in names for link in links if link is not None)

    return reserve


def mesh_ports(settings: Any) -> list[str]:
    """As portas que o rosto e o toque nem devem tentar, já na partida: a da malha (fixa) ou as CP210x ligadas agora.
    Só lista a USB — não abre nada."""
    port = (getattr(settings, "mesh_port", "auto") or "auto").strip()
    if not getattr(settings, "mesh_enabled", True) or port.lower() in ("off", "nao", "não", "0", "false") or getattr(settings, "mesh_host", ""):
        return []
    found = [port] if port != "auto" else heltec_ports(exclude=[getattr(settings, "body_serial_port", None) or ""])
    return sorted({n for p in found for n in port_names(p)})


def build_mesh(settings: Any, *, reserve: Callable[[str], bool] | None = None) -> tuple[MeshLink | None, str]:
    """A placa da malha pela configuração: `ROBO_MESH_PORT=auto` (a única CP210x da USB) | caminho | `off`; ou
    `ROBO_MESH_HOST` (a placa no Wi‑Fi)."""
    port = (getattr(settings, "mesh_port", "auto") or "auto").strip()
    host = (getattr(settings, "mesh_host", "") or "").strip()
    if not getattr(settings, "mesh_enabled", True) or port.lower() in ("off", "nao", "não", "0", "false"):
        return None, "malha LoRa: desligada"
    try:
        import meshtastic  # noqa: F401
    except ImportError:
        return None, "malha LoRa: falta a biblioteca (pip install -e '.[malha]')"
    folder = Path(getattr(settings, "db_path", Path("data/memoria.db"))).expanduser().parent / "malha"
    exclude = [settings.body_serial_port] if getattr(settings, "body_serial_port", None) else []
    from .ear import load_secret

    link = MeshLink(port, host, folder=folder, reserve=reserve, exclude=exclude, wifi=bool(getattr(settings, "mesh_wifi", True)),
                    secret=load_secret(folder))
    if host:
        where = f"no Wi‑Fi ({host})"
    elif port == "auto":
        where = "procurando a Heltec na USB" + (" (sem ela, a mesma placa no Wi‑Fi)" if link.wifi else "")
    else:
        where = f"em {port}"
    return link, f"malha LoRa (Heltec com Meshtastic): {where}"
