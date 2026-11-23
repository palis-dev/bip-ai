"""As portas USB do notebook e a conversa pelo cabo com uma placa bip-node.

Três peças:
- `list_usb()`: o que está plugado (só portas com VID; o mesmo aparelho com dois nomes aparece uma vez). Não abre nada.
- `PortGuard`: quem é dono de cada porta (rosto, toque, servos) e a reserva de uma porta para as placas. O rosto e o
  toque procuram placas sozinhos na USB; antes de abrir uma porta o Bip a reserva (`claim`), e os dois param de olhá-la.
- `NodeSerial`: o protocolo serial do firmware `bip-node` (hello, autoteste, redes, config). Só abre a porta quando uma
  tarefa pede e fecha no `close()`. A senha do Wi‑Fi passa por `configure` e não sai dali: nem em exceção, nem em evento.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from brain.config import Settings

NATIVE_VID = 0x303A  # USB nativa da Espressif (é assim que o rosto aparece): nunca é gravada
NATIVE_ESP = (0x303A, 0x1001)
BRIDGES: dict[tuple[int, int], str] = {
    (0x1A86, 0x55D3): "CH343", (0x1A86, 0x7523): "CH340", (0x1A86, 0x55D4): "CH9102", (0x10C4, 0xEA60): "CP210x",
    (0x0403, 0x6001): "FTDI", (0x0403, 0x6015): "FTDI",
}
NATIVE_LABEL = "USB nativa Espressif"
FACE_LOOKING = "o rosto ainda está olhando esta porta — espere uns segundos"
OWNER_TEXT = {"rosto": "esta porta é do rosto do Bip — não mexo nela", "toque": "esta porta é da placa de toque do Bip — não mexo nela",
              "servos": "esta porta é dos servos do Bip — não mexo nela",
              "malha": "esta porta é da placa da malha LoRa, ligada no Bip — para gravar, use ./scripts/malha-firmware --gravar"}
# nomes da mesma ponte USB no macOS: o primeiro que casar é o que fica na lista
_NAME_ORDER = ("/dev/cu.usbmodem", "/dev/cu.usbserial", "/dev/cu.wchusbserial", "/dev/cu.SLAB_USBtoUART", "/dev/ttyACM", "/dev/ttyUSB")
_VALUES_RE = re.compile(r"^V,\d+,")
_WIFI_REASONS = ("senha", "rede", "tempo")
_DECODER = json.JSONDecoder(strict=False)  # SSID vizinho pode ter byte de controle, e a placa o manda cru

_aliases: dict[str, frozenset[str]] = {}  # porta → todos os nomes do mesmo aparelho, pela última `list_usb()`


@dataclass
class UsbPort:
    port: str
    vid: int | None
    pid: int | None
    serial: str
    label: str  # "CH343", "CH340", "CP210x", "USB nativa Espressif", ou a descrição que o sistema dá
    aliases: tuple[str, ...] = ()  # outros nomes do mesmo aparelho (dois drivers do CH34x no macOS)

    @property
    def native(self) -> bool:
        return self.vid == NATIVE_VID

    def public(self) -> dict:
        return {"port": self.port, "label": self.label, "vid": self.vid, "pid": self.pid, "serial": self.serial, "native": self.native}


def _label(vid: int, pid: int | None, description: str) -> str:
    if vid == NATIVE_VID:
        return NATIVE_LABEL
    known = BRIDGES.get((vid, pid or 0))
    if known:
        return known
    text = (description or "").strip()
    return text if text and text.lower() != "n/a" else "USB serial"


def _name_rank(port: str) -> tuple[int, str]:
    for i, prefix in enumerate(_NAME_ORDER):
        if port.startswith(prefix):
            return i, port
    return len(_NAME_ORDER), port


def list_usb(comports: Callable[[], list] | None = None) -> list[UsbPort]:
    """As portas seriais USB plugadas agora, sem abrir nenhuma. Porta sem VID (Bluetooth, console) fica de fora."""
    global _aliases
    if comports is None:
        from serial.tools import list_ports  # type: ignore

        comports = list_ports.comports
    groups: dict[tuple, list] = {}
    for p in comports() or []:
        vid, dev = getattr(p, "vid", None), str(getattr(p, "device", "") or "")
        if vid is None or not dev:
            continue
        pid, serial = getattr(p, "pid", None), str(getattr(p, "serial_number", None) or "")
        where = str(getattr(p, "location", None) or "")
        # o mesmo aparelho com dois nomes tem VID, PID, número de série e posição iguais; ponte sem série e sem posição
        # conhecida não dá para comparar: fica como aparelho próprio (melhor repetir do que esconder uma placa)
        key = (vid, pid, serial, where) if (serial or where) else (vid, pid, dev)
        groups.setdefault(key, []).append(p)
    out: list[UsbPort] = []
    aliases: dict[str, frozenset[str]] = {}
    for (vid, pid, *_), items in groups.items():
        names = sorted({str(p.device) for p in items}, key=_name_rank)
        first = next(p for p in items if str(p.device) == names[0])
        out.append(UsbPort(names[0], vid, pid, str(getattr(first, "serial_number", None) or ""),
                           _label(vid, pid, str(getattr(first, "description", "") or "")), tuple(names[1:])))
        for n in names:
            aliases[n] = frozenset(names)
    _aliases = aliases
    return sorted(out, key=lambda u: u.port)


def aliases_of(port: str) -> set[str]:
    """A porta e os outros nomes do mesmo aparelho (pela última `list_usb()`)."""
    names = set(_aliases.get(port, ())) | {port}
    for n in list(names):  # no macOS a mesma placa tem os dois nomes; o .env pode citar um e a lista da USB trazer o outro
        for a, b in (("/dev/cu.", "/dev/tty."), ("/dev/tty.", "/dev/cu.")):
            if n.startswith(a):
                names.add(b + n[len(a):])
    return names


class PortBusy(RuntimeError):
    """A porta não pôde ser reservada: um link ainda está com ela aberta."""

    code = "rosto_olhando"


class PortGuard:
    """Quem pode abrir cada porta. Lê os links do simulador a cada consulta: eles nascem depois e podem ser trocados."""

    def __init__(self, sim: Any = None, settings: "Settings | None" = None) -> None:
        self.sim = sim
        self.settings = settings
        self.claimed: set[str] = set()
        self._added: dict[str, list[tuple[set, str]]] = {}  # por porta reservada: o que pus no `exclude` de cada link
        self._lock = threading.Lock()

    # ------------------------------------------------------------ os links, como estão agora
    def _face(self) -> Any:
        return getattr(getattr(self.sim, "body", None), "face", None)

    def _touch(self) -> Any:
        return getattr(getattr(self.sim, "touch", None), "link", None)

    def _servo_port(self) -> tuple[str, bool]:
        driver = getattr(getattr(self.sim, "body", None), "driver", None)
        port = getattr(driver, "port", None)  # o driver TCP também tem `port`, mas é número
        if isinstance(port, str) and port:
            return port, bool(getattr(driver, "connected", False))
        return str(getattr(self.settings, "body_serial_port", None) or ""), False

    @staticmethod
    def _owns(link: Any, names: set[str]) -> bool:
        if link is None:
            return False
        cfg = str(getattr(link, "port_cfg", "auto") or "auto")
        if cfg != "auto" and cfg in names:
            return True
        return bool(getattr(link, "connected", False)) and getattr(link, "port", None) in names

    # ------------------------------------------------------------ consultas
    def owner_of(self, port: str) -> str:
        """"rosto" | "toque" | "servos" quando a porta é de um deles (conectado nela ou configurada como fixa); senão ""."""
        names = aliases_of(port)
        if self._owns(self._face(), names):
            return "rosto"
        if self._owns(self._touch(), names):
            return "toque"
        if self._servo_port()[0] in names:
            return "servos"
        if self._owns(getattr(getattr(self.sim, "mesh", None), "link", None), names):
            return "malha"
        return ""

    def _face_done_with(self, port: str, names: set[str]) -> bool:
        """O rosto não vai abrir esta porta: não existe, tem porta fixa, já está conectado (parou de procurar), já a
        recusou, ela está no `exclude` dele ou nem aparece na lista de portas que ele varre."""
        face = self._face()
        if face is None or str(getattr(face, "port_cfg", "auto") or "auto") != "auto" or getattr(face, "connected", False):
            return True
        try:
            if names & set(face.rejected_ports()) or names & set(getattr(face, "exclude", ())):
                return True
            scan = getattr(face, "_ports", None)
            return callable(scan) and not names & set(scan())
        except Exception:  # noqa: BLE001 - o rosto mexeu nos conjuntos bem agora: na dúvida, espera
            return False

    def busy(self, port: str) -> str:
        """"" = as placas podem abrir esta porta; senão o motivo, em português."""
        owner = self.owner_of(port)
        if owner:
            return OWNER_TEXT[owner]
        if port in self.claimed:
            return ""
        return "" if self._face_done_with(port, aliases_of(port)) else FACE_LOOKING

    # ------------------------------------------------------------ reserva
    def claim(self, port: str, *, wait_s: float = 6.0) -> None:
        """Reserva a porta para as placas: rosto e toque deixam de abri-la. Espera a sonda em andamento soltar (até
        `wait_s`); se não soltar, desfaz a reserva e levanta `PortBusy`."""
        names = aliases_of(port)
        with self._lock:
            added = self._added.setdefault(port, [])
            for link in (self._face(), self._touch()):
                exclude = getattr(link, "exclude", None)
                if not isinstance(exclude, set):
                    continue
                for n in names:
                    if n not in exclude:
                        exclude.add(n)
                        added.append((exclude, n))
            self.claimed.add(port)
        deadline = time.time() + max(0.0, wait_s)
        while self._probing(names):
            if time.time() >= deadline:
                self.release(port)
                raise PortBusy(FACE_LOOKING)
            time.sleep(0.05)

    def _probing(self, names: set[str]) -> bool:
        return any(getattr(link, "probing", None) in names for link in (self._face(), self._touch()) if link is not None)

    def release(self, port: str) -> None:
        """Devolve a porta: rosto e toque voltam a poder olhá-la (só tira do `exclude` o que a reserva pôs)."""
        with self._lock:
            self.claimed.discard(port)
            for exclude, name in self._added.pop(port, []):
                exclude.discard(name)

    def prune(self, present: set[str]) -> None:
        """Solta as portas reservadas que sumiram da USB (a placa foi tirada)."""
        here = set(present)
        for port in [p for p in list(self.claimed) if not aliases_of(p) & here]:
            self.release(port)

    def wired(self) -> list[dict]:
        """Rosto, toque e servos ligados no notebook, para a tela (só leitura). Link em `auto` que ainda procura não entra."""
        out: list[dict] = []
        for kind, link in (("rosto", self._face()), ("toque", self._touch())):
            if link is None:
                continue
            cfg = str(getattr(link, "port_cfg", "auto") or "auto")
            connected = bool(getattr(link, "connected", False))
            port = (getattr(link, "port", None) if connected else None) or (cfg if cfg != "auto" else "")
            if port:
                out.append({"kind": kind, "port": str(port), "connected": connected, "fw": str(getattr(link, "fw", "") or "") if connected else ""})
        port, connected = self._servo_port()
        if port:
            out.append({"kind": "servos", "port": port, "connected": connected, "fw": ""})
        return out


# ---------------------------------------------------------------- o que a placa fala
def parse_json(line: str) -> dict | None:
    """O objeto JSON de uma linha, tolerando lixo antes dele (o ESP8266 cospe o boot a 74880 antes do hello)."""
    start = line.find("{")
    tries = 0
    while start >= 0 and tries < 8:
        try:
            data, _ = _DECODER.raw_decode(line, start)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
        start, tries = line.find("{", start + 1), tries + 1
    return None


def classify(lines: list[str]) -> tuple[str, dict | None]:
    """Que placa é, pelo que ela fala: ("node" | "gas-antigo" | "rosto" | "servos" | "toque" | "outra" | "muda", a linha
    que decidiu ou None). Rosto, servos e toque ganham de qualquer outra leitura: essas nunca são gravadas."""
    found: dict[str, dict | None] = {}
    said = False
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if _VALUES_RE.match(line) or line.startswith("I,toque-metal"):
            found.setdefault("toque", None)
            continue
        msg = parse_json(line)
        if msg is None:
            said = said or sum(c.isalnum() for c in line) >= 4  # texto de outro firmware; ruído solto não conta
            continue
        said = True
        fw = str(msg.get("fw", "") or "")
        if fw.startswith("bip-face"):
            found.setdefault("rosto", msg)
        elif fw.startswith("bip-body"):
            found.setdefault("servos", msg)
        elif fw.startswith("bip-node"):
            if msg.get("ev") == "hello" or "node" not in found:
                found["node"] = msg
        elif fw.startswith("bip-gas"):
            found.setdefault("gas-antigo", msg)
        elif msg.get("ok") is False and msg.get("error") == "comando desconhecido":  # o esp_body responde assim ao hello
            found.setdefault("servos?", msg)
    for kind in ("rosto", "servos", "toque", "node", "gas-antigo"):
        if kind in found:
            return kind, found[kind]
    if "servos?" in found:
        return "servos", found["servos?"]
    return ("outra" if said else "muda"), None


class NodeSerialError(RuntimeError):
    """Falha na conversa pelo cabo. `code` é do catálogo de erros das placas; o texto é fixo (nunca leva dado da linha)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


_ERR_OPEN = ("porta_ocupada", "não consegui abrir a porta da placa — feche o monitor serial de outro programa e tente de novo")
_ERR_IO = ("porta_sumiu", "a placa parou de responder pelo cabo — confira o cabo USB e tente de novo")


class NodeSerial:
    """A serial de configuração de uma placa (115200, um JSON por linha). Abre na primeira chamada e fecha no `close()`;
    depois de fechada, a chamada seguinte abre de novo (é o que a tarefa faz em volta do esptool)."""

    HELLO_AT = (0.3, 1.6)  # quando perguntar "hello" depois de abrir (como o rosto faz)
    MAX_LINE = 4096

    def __init__(self, port: str, *, opener: Callable[[str, int], object] | None = None, baud: int = 115200) -> None:
        self.port = port
        self.baud = baud
        self._opener = opener
        self._ser: Any = None
        self._buf = b""

    def __enter__(self) -> "NodeSerial":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------ transporte
    def _open(self) -> Any:
        if self._ser is None:
            opener = self._opener
            if opener is None:
                from brain.body.face import _open_serial as opener  # dtr/rts em False: não segura a placa em reset
            try:
                self._ser = opener(self.port, self.baud)
            except Exception:  # noqa: BLE001 - porta ocupada ou tirada: vira erro de texto fixo
                self._ser = None
            if self._ser is None:
                raise NodeSerialError(*_ERR_OPEN) from None
            self._buf = b""
        return self._ser

    def close(self) -> None:
        ser, self._ser, self._buf = self._ser, None, b""
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001 - já tinha caído
                pass

    def _write(self, msg: dict) -> None:
        ser = self._open()
        failed = False
        try:
            ser.write((json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
        except Exception:  # noqa: BLE001 - a exceção do driver pode citar o que foi escrito: não sobe
            failed = True
        if failed:
            self.close()
            raise NodeSerialError(*_ERR_IO) from None

    def _read_lines(self) -> list[str]:
        ser = self._open()
        failed = False
        try:
            chunk = ser.read(256) or b""
        except Exception:  # noqa: BLE001 - cabo puxado
            failed, chunk = True, b""
        if failed:
            self.close()
            raise NodeSerialError(*_ERR_IO) from None
        if not chunk:
            return []
        self._buf += chunk
        out: list[str] = []
        while b"\n" in self._buf:
            raw, self._buf = self._buf.split(b"\n", 1)
            out.append(raw.decode("utf-8", "replace").strip())
        if len(self._buf) > self.MAX_LINE:  # enxurrada sem fim de linha (taxa errada): joga fora
            self._buf = b""
        return out

    def _flush_input(self, quiet_s: float = 0.15) -> None:
        """Joga fora o que já estava no cabo, para a resposta que vier ser mesmo a do comando."""
        t0 = time.time()
        while time.time() - t0 < quiet_s:
            self._read_lines()

    def _ask(self, cmd: str, timeout_s: float, cancel: threading.Event | None = None, *, extra: dict | None = None) -> dict | None:
        """Manda um comando e devolve a resposta `{"ok":…,"cmd":cmd,…}` (ou None se não veio a tempo)."""
        self._flush_input()
        self._write({"cmd": cmd, **(extra or {})})
        deadline = time.time() + timeout_s
        while time.time() < deadline and not (cancel is not None and cancel.is_set()):
            for line in self._read_lines():
                msg = parse_json(line)
                if msg is not None and msg.get("cmd") == cmd and "ok" in msg:
                    return msg
        return None

    # ------------------------------------------------------------ o protocolo
    def identify(self, timeout_s: float = 4.0, *, cancel: threading.Event | None = None) -> tuple[str, dict | None]:
        """Ouve a placa (e pergunta "hello") até saber o que ela é; placa calada ou estranha gasta o tempo todo."""
        self._open()
        lines: list[str] = []
        t0, asked = time.time(), 0
        while time.time() - t0 < timeout_s and not (cancel is not None and cancel.is_set()):
            if asked < len(self.HELLO_AT) and time.time() - t0 > self.HELLO_AT[asked]:
                self._write({"cmd": "hello"})
                asked += 1
            got = self._read_lines()
            if got:
                lines += got
                del lines[:-200]
                kind, hello = classify(lines)
                if kind in ("rosto", "servos", "toque", "gas-antigo") and (hello is not None or kind == "toque"):
                    return kind, hello
                if kind == "node" and hello is not None and hello.get("ev") == "hello":
                    return kind, hello
        return classify(lines)

    def wait_hello(self, timeout_s: float = 12.0, *, fw: str | None = None, cancel: threading.Event | None = None) -> dict | None:
        """Espera o hello do bip-node (a placa acabou de ligar ou de ser gravada). Com `fw`, só serve o hello dessa versão."""
        self._open()
        t0, next_ask = time.time(), time.time() + 0.5
        while time.time() - t0 < timeout_s and not (cancel is not None and cancel.is_set()):
            if time.time() >= next_ask:
                self._write({"cmd": "hello"})
                next_ask = time.time() + 1.5
            for line in self._read_lines():
                msg = parse_json(line)
                if msg is None or msg.get("ev") != "hello":
                    continue
                got = str(msg.get("fw", "") or "")
                if (got == fw) if fw else got.startswith("bip-node"):
                    return msg
        return None

    def autotest(self, timeout_s: float = 5.0, *, cancel: threading.Event | None = None) -> str | None:
        """Pede o `autoteste` e devolve a assinatura que a placa calculou (16 hex), para comparar com `AUTOTESTE_SIG`;
        None se ela não respondeu ou recusou o comando."""
        msg = self._ask("autoteste", timeout_s, cancel)
        if msg is None or msg.get("ok") is not True:
            return None
        return str(msg.get("sig", "") or "").strip().lower() or None

    def scan_networks(self, timeout_s: float = 10.0, *, cancel: threading.Event | None = None) -> list[dict] | None:
        """As redes Wi‑Fi que a placa enxerga: [{"ssid", "rssi", "canal"}], a mais forte primeiro; None se ela não soube
        responder (firmware sem o comando, tempo esgotado). Lista vazia = respondeu e não vê rede nenhuma."""
        deadline = time.time() + timeout_s
        while time.time() < deadline and not (cancel is not None and cancel.is_set()):
            msg = self._ask("redes", max(0.2, deadline - time.time()), cancel)
            if msg is None:
                return None
            if msg.get("ok") is True and isinstance(msg.get("redes"), list):
                return _networks(msg["redes"])
            if msg.get("erro") != "ocupada":
                return None
            time.sleep(min(1.0, max(0.0, deadline - time.time())))  # varredura em andamento: pergunta de novo
        return None

    def configure(self, *, ssid: str, password: str, role: str, key: str, port: int, on_event: Callable[[dict], None] | None = None,
                  cancel: threading.Event | None = None, timeout_s: float = 35.0) -> dict:
        """Manda rede, senha, função e chave, e acompanha a placa reiniciar e entrar no Wi‑Fi.

        Devolve {"ok", "ip", "reason"}: `reason` é "" (entrou), "senha" | "rede" | "tempo" (o que a placa disse, ou o
        tempo daqui esgotou), "config" (a placa recusou a linha; o código dela vem em "erro") ou "cancelada".
        Qualquer falha da serial vira `NodeSerialError` de texto fixo: nada do que foi escrito aparece na exceção."""
        result: dict | None = None
        error = _ERR_IO
        try:
            result = self._configure(ssid, password, role, key, port, on_event, cancel, timeout_s)
        except NodeSerialError as exc:  # já é de texto fixo; sobe uma nova, sem o rastro da original
            error = (exc.code, exc.message)
        except Exception:  # noqa: BLE001 - nem a exceção original sobe: ela pode carregar a linha com a senha
            pass
        if result is None:
            self.close()
            raise NodeSerialError(*error) from None
        return result

    def _configure(self, ssid: str, password: str, role: str, key: str, port: int, on_event: Callable[[dict], None] | None,
                   cancel: threading.Event | None, timeout_s: float) -> dict:
        def tell(msg: dict) -> None:
            if on_event is None:
                return
            try:  # só os campos de estado: nunca a linha crua da placa
                on_event({k: msg[k] for k in ("ev", "estado", "motivo", "ip", "rssi", "ok", "cmd", "erro") if k in msg})
            except Exception:  # noqa: BLE001 - quem acompanha falhou: a configuração da placa segue
                pass

        self._flush_input()
        self._write({"cmd": "config", "ssid": ssid, "senha": password, "funcao": role, "chave": key, "porta": int(port)})
        t0 = time.time()
        acked = rebooted = False
        while time.time() - t0 < timeout_s:
            if cancel is not None and cancel.is_set():
                return {"ok": False, "ip": None, "reason": "cancelada"}
            if not acked and time.time() - t0 > 6.0:
                return {"ok": False, "ip": None, "reason": "config", "erro": "sem-resposta"}
            for line in self._read_lines():
                msg = parse_json(line)
                if msg is None:
                    continue
                if msg.get("cmd") == "config" and "ok" in msg:
                    tell(msg)
                    if msg.get("ok") is not True:
                        return {"ok": False, "ip": None, "reason": "config", "erro": str(msg.get("erro", "") or "")[:24]}
                    acked = True
                    continue
                ev = msg.get("ev")
                if not acked:
                    continue  # antes da resposta ao comando, o que chega é do estado antigo da placa
                if ev == "hello" and msg.get("cfg") is True:
                    rebooted = True  # reiniciou já com a configuração nova
                    tell(msg)
                elif ev == "wifi":
                    tell(msg)
                    if msg.get("estado") == "ok":
                        return {"ok": True, "ip": _ip(msg.get("ip")), "reason": "", "rssi": msg.get("rssi")}
                    if msg.get("estado") == "erro":
                        reason = str(msg.get("motivo", "") or "")
                        return {"ok": False, "ip": None, "reason": reason if reason in _WIFI_REASONS else "tempo"}
                elif rebooted and ev == "estado" and msg.get("wifi") == "ok" and _ip(msg.get("ip")):
                    return {"ok": True, "ip": _ip(msg.get("ip")), "reason": "", "rssi": msg.get("rssi")}
        return {"ok": False, "ip": None, "reason": "tempo"}


def _ip(value: object) -> str | None:
    text = str(value or "")
    return text if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", text) else None


def _networks(items: list) -> list[dict]:
    """Limpa a lista de redes da placa: SSID vazio fora, sem repetir, a mais forte primeiro, no máximo 12."""
    best: dict[str, dict] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        ssid = str(it.get("ssid", "") or "")
        if not ssid or len(ssid.encode("utf-8")) > 32 or any(ord(ch) < 32 or ord(ch) == 127 for ch in ssid):
            continue
        try:
            net = {"ssid": ssid, "rssi": int(it.get("rssi", -100)), "canal": int(it.get("canal", 0))}
        except (TypeError, ValueError):
            continue
        if ssid not in best or net["rssi"] > best[ssid]["rssi"]:
            best[ssid] = net
    return sorted(best.values(), key=lambda n: -n["rssi"])[:12]
