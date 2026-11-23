"""Toque no metal: a placa de toque capacitivo (ESP32-S3, projeto `palis-site/toque-metal`) sente quando alguém encosta
na porta ou na cerca de metal da casa.

O firmware mede, classifica e manda linhas CSV pela USB (115200):

    E,<ms>,<canal>,toque,<pico %>                começou a encostar
    E,<ms>,<canal>,rapido,<duração ms>           soltou antes de virar contínuo
    E,<ms>,<canal>,continuo,<ms segurando>       ainda encostado depois de 2 s (ajustável na placa: `continuo <ms>`)
    E,<ms>,<canal>,solto,<duração ms>,<pico %>   soltou (vem sempre por último, também depois do contínuo)
    V,<ms>,<canal>,<leitura>,<base>,<limiar>,<0|1>   10× por segundo por canal: é por elas que a placa é reconhecida

Liga sozinho, como o rosto: com `ROBO_TOUCH_PORT=auto` (padrão) procura a placa nas portas USB e reconecta quando o
cabo volta. O rosto tem a preferência: abrir a serial dele o reinicia, então o toque só experimenta uma porta que o
rosto já recusou (e, ao achar a placa, avisa o rosto para nunca mais abri-la). O ESP dos servos nunca é tocado.
"""

from __future__ import annotations

import glob
import re
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from brain.config import Settings

    from .face import FaceLink

PORT_PATTERNS = ("/dev/cu.usbmodem*", "/dev/cu.usbserial*", "/dev/cu.wchusbserial*", "/dev/cu.SLAB_USBtoUART*", "/dev/ttyACM*", "/dev/ttyUSB*")
EVENTS = ("toque", "rapido", "continuo", "solto")
_VALUES_RE = re.compile(r"^V,\d+,[a-z_]+,")


def parse_line(line: str) -> dict | None:
    """Uma linha `E,...` da placa vira {"ev", "canal", "ms"?, "pico"?}; as outras, None."""
    p = line.strip().split(",")
    if len(p) < 5 or p[0] != "E" or p[3] not in EVENTS:
        return None
    ev: dict = {"ev": p[3], "canal": p[2]}
    try:
        if p[3] == "toque":
            ev["pico"] = float(p[4])
        else:
            ev["ms"] = int(p[4])
            if p[3] == "solto" and len(p) > 5:
                ev["pico"] = float(p[5])
    except ValueError:
        return None
    return ev


def _open_serial(port: str, baud: int):
    import serial  # type: ignore

    s = serial.Serial()
    s.port, s.baudrate, s.timeout, s.write_timeout = port, baud, 0.05, 0.5
    s.dtr = s.rts = False  # não reinicia a placa (ela recalibraria a base com alguém encostando)
    s.open()
    return s


class TouchLink:
    """A placa de toque pela USB. Uma thread acha a placa, lê e guarda os eventos; `events()` os entrega à thread principal."""

    name = "toque no metal"
    RETRY_S = 10.0  # porta que não pareceu nada conhecido: tenta de novo depois disso
    SILENT_S = 5.0  # a placa manda valores 10×/s; sem nada por esse tempo, caiu

    def __init__(self, port: str = "auto", baud: int = 115200, *, exclude: tuple[str, ...] | list[str] = (), face: "FaceLink | None" = None,
                 opener: Callable[[str, int], object] | None = None, ports: Callable[[], list[str]] | None = None,
                 scan_s: float = 2.0, probe_s: float = 2.5, start: bool = True) -> None:
        self.port_cfg = port or "auto"
        self.baud = baud
        self.exclude = {p for p in exclude if p}
        self.face = face
        self._opener = opener or _open_serial
        self._ports = ports or self._list_ports
        self.scan_s, self.probe_s = scan_s, probe_s
        self._ser = None
        self.port: str | None = None
        self.connected = False
        self.last_error = ""
        self.last_event: dict | None = None
        self.touching: set[str] = set()  # canais encostados agora
        self._rejected: set[str] = set()  # falou JSON (rosto, servos): não abre de novo enquanto estiver ligada
        self._retry_at: dict[str, float] = {}
        self.probing: str | None = None  # a porta que a sonda está olhando agora (quem reserva uma porta espera por isto)
        self._events: deque[dict] = deque(maxlen=200)
        self._last_rx = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if start:
            self._thread = threading.Thread(target=self._run, name="toque-metal", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------ API
    def events(self) -> list[dict]:
        out = []
        while self._events:
            out.append(self._events.popleft())
        return out

    def status(self) -> dict:
        return {"port": self.port, "connected": self.connected, "last_error": self.last_error, "last_event": self.last_event,
                "touching": sorted(self.touching)}

    def close(self) -> None:
        self._stop.set()
        self._drop(quiet=True)

    # ------------------------------------------------------------ portas
    @staticmethod
    def _list_ports() -> list[str]:
        return sorted({p for pat in PORT_PATTERNS for p in glob.glob(pat)})

    def _face_allows(self, port: str) -> bool:
        """O rosto escolhe primeiro: com porta fixa, todas menos ela; conectado, todas menos a dele (ele parou de procurar);
        procurando, só as que ele já recusou ou que estão no `exclude` dele (essas ele nunca abre)."""
        f = self.face
        if f is None:
            return True
        if f.port_cfg != "auto":
            return port != f.port_cfg
        if getattr(f, "connected", False):
            return port != f.port
        return port != f.port and (port in f.rejected_ports() or port in f.exclude)

    def _candidates(self) -> list[str]:
        if self.port_cfg != "auto":
            return [self.port_cfg]
        present = [p for p in self._ports() if p not in self.exclude]
        self._rejected &= set(present)  # tirou e pôs de volta: pode ser outra placa
        now = time.time()
        return [p for p in present if p not in self._rejected and self._retry_at.get(p, 0.0) <= now and self._face_allows(p)]

    def _probe(self, port: str):
        """A sonda de uma porta. Marca `probing` ANTES de conferir o `exclude` (ver `FaceLink._probe`): porta reservada
        no meio da varredura não é aberta, nem rejeitada, nem posta na espera."""
        self.probing = port
        try:
            if port in self.exclude:
                return None
            return self._probe_open(port)
        finally:
            self.probing = None

    def _probe_open(self, port: str):
        """Abre a porta e espera as linhas de valores da placa de toque."""
        try:
            ser = self._opener(port, self.baud)
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{port}: {exc}"
            self._retry_at[port] = time.time() + self.RETRY_S
            return None
        buf, t0, json_seen = b"", time.time(), False
        try:
            while time.time() - t0 < self.probe_s and not self._stop.is_set():
                buf += ser.read(256) or b""
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    line = raw.decode(errors="replace").strip()
                    if _VALUES_RE.match(line) or line.startswith("I,toque-metal"):
                        return ser
                    json_seen = json_seen or line.startswith("{")
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{port}: {exc}"
        try:
            ser.close()
        except Exception:  # noqa: BLE001
            pass
        if self.port_cfg == "auto":
            if json_seen:
                self._rejected.add(port)
            else:
                self._retry_at[port] = time.time() + self.RETRY_S
        return None

    def _connect(self) -> bool:
        for port in self._candidates():
            ser = self._probe(port)
            if ser is None:
                continue
            self._ser, self.port, self.connected = ser, port, True
            self._last_rx = time.time()
            self.last_error = ""
            if self.face is not None:
                self.face.exclude.add(port)  # o rosto não abre mais esta porta
            self._events.append({"ev": "conectado", "port": port})
            return True
        return False

    def _drop(self, quiet: bool = False) -> None:
        ser, was = self._ser, self.connected
        self._ser, self.connected = None, False
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001
                pass
        if self.touching:  # caiu com alguém encostando: quem estava em alarme precisa saber que acabou
            for canal in sorted(self.touching):
                self._events.append({"ev": "solto", "canal": canal, "ms": 0, "queda": True})
            self.touching.clear()
        if was and not quiet:
            self._events.append({"ev": "desconectado", "port": self.port})

    def _on_line(self, line: bytes) -> None:
        self._last_rx = time.time()
        ev = parse_line(line.decode(errors="replace"))
        if ev is None:
            return
        if ev["ev"] == "toque":
            self.touching.add(ev["canal"])
        elif ev["ev"] == "solto":
            self.touching.discard(ev["canal"])
        self.last_event = {**ev, "ts": time.time()}
        self._events.append(ev)

    def _run(self) -> None:
        buf = b""
        while not self._stop.is_set():
            if not self.connected:
                if not self._connect():
                    self._stop.wait(self.scan_s)
                    continue
                buf = b""
            ser = self._ser
            try:
                chunk = ser.read(256) if ser is not None else b""
            except Exception as exc:  # noqa: BLE001 - cabo puxado
                self.last_error = str(exc)
                self._drop()
                continue
            if chunk:
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self._on_line(line)
            if self.connected and time.time() - self._last_rx > self.SILENT_S:
                self.last_error = "a placa de toque parou de mandar leituras"
                self._drop()


def build_touch(settings: "Settings", face: "FaceLink | None" = None, exclude: tuple[str, ...] | list[str] = ()) -> tuple[TouchLink | None, str]:
    """A placa de toque pela configuração: `ROBO_TOUCH_PORT=auto` (procura sozinho) | caminho da porta | `off`."""
    port = (getattr(settings, "touch_port", "auto") or "auto").strip()
    if not getattr(settings, "touch_enabled", True) or port.lower() in ("off", "nao", "não", "0", "false"):
        return None, "toque no metal: desligado"
    try:
        import serial  # type: ignore  # noqa: F401
    except ImportError:
        return None, "toque no metal: falta o pyserial (pip install pyserial)"
    exclude = ([settings.body_serial_port] if settings.body_serial_port else []) + list(exclude)
    link = TouchLink(port, getattr(settings, "touch_baud", 115200), exclude=exclude, face=face)
    where = "procurando na USB" if port == "auto" else f"em {port}"
    return link, f"toque no metal (porta/cerca): {where}"
