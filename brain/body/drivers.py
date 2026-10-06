"""Transportes do protocolo do corpo: emulador em processo (simulador), serial (USB) e TCP (Wi‑Fi do ESP8266).

Todos têm a mesma cara: `send(cmd) -> resposta | None`, `pose()` (ângulos reais, quando há telemetria),
`step(now)` (só o emulador precisa) e `events()` (telemetria/eventos pendentes).
"""

from __future__ import annotations

import socket
import threading
import time
from collections import deque
from typing import TYPE_CHECKING

from .controller import ServoController
from .protocol import encode, parse_line

if TYPE_CHECKING:
    from brain.config import Settings


class BodyDriver:
    name = "none"
    connected = False

    def send(self, cmd: dict) -> dict | None:  # pragma: no cover - interface
        raise NotImplementedError

    def pose(self) -> dict[str, float] | None:
        return None

    def step(self, now: float | None = None) -> None:
        return None

    def events(self) -> list[dict]:
        return []

    def status(self) -> dict:
        return {"driver": self.name, "connected": self.connected}

    def close(self) -> None:
        return None


class SimBodyDriver(BodyDriver):
    """O firmware emulado, em processo: o que o simulador desenha na janela."""

    name = "sim"
    connected = True

    def __init__(self, controller: ServoController | None = None) -> None:
        self.controller = controller or ServoController()
        self.sent = 0

    def send(self, cmd: dict) -> dict | None:
        self.sent += 1
        return self.controller.handle(cmd)

    def pose(self) -> dict[str, float]:
        return self.controller.pose()

    def step(self, now: float | None = None) -> None:
        self.controller.step(now)

    def events(self) -> list[dict]:
        return self.controller.drain_events()

    def status(self) -> dict:
        return {"driver": self.name, "connected": True, **self.controller.status()}


class _LineDriver(BodyDriver):
    """Base para transportes de linhas JSON com uma thread de leitura (telemetria)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pose: dict[str, float] | None = None
        self._events: deque[dict] = deque(maxlen=200)
        self._last_rx = 0.0
        self.sent = 0
        self.errors = 0
        self.last_error = ""
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def _on_line(self, line: bytes) -> None:
        msg = parse_line(line)
        if not msg:
            return
        self._last_rx = time.time()
        if msg.get("ev") == "pose" and isinstance(msg.get("joints"), dict):
            with self._lock:
                self._pose = {k: float(v) for k, v in msg["joints"].items()}
        elif "ev" in msg:
            self._events.append(msg)

    def pose(self) -> dict[str, float] | None:
        with self._lock:
            return dict(self._pose) if self._pose else None

    def events(self) -> list[dict]:
        out = list(self._events)
        self._events.clear()
        return out

    def status(self) -> dict:
        return {"driver": self.name, "connected": self.connected, "sent": self.sent, "errors": self.errors, "last_error": self.last_error,
                "telemetry_age_s": round(time.time() - self._last_rx, 1) if self._last_rx else None}


class SerialBodyDriver(_LineDriver):
    """ESP ligado por USB (pyserial, JSON por linha, 115200)."""

    name = "serial"

    def __init__(self, port: str, baud: int = 115200) -> None:
        super().__init__()
        self.port, self.baud = port, baud
        self._ser = None
        try:
            import serial  # type: ignore

            self._ser = serial.Serial(port, baud, timeout=0.05)
            self.connected = True
            self._thread = threading.Thread(target=self._reader, name="corpo-serial", daemon=True)
            self._thread.start()
        except Exception as exc:  # noqa: BLE001
            self.connected = False
            self.last_error = f"serial {port}: {exc}"

    def _reader(self) -> None:
        buf = b""
        while not self._stop.is_set() and self._ser is not None:
            try:
                chunk = self._ser.read(256)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                self.connected = False
                break
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._on_line(line)

    def send(self, cmd: dict) -> dict | None:
        if self._ser is None or not self.connected:
            return None
        try:
            self._ser.write(encode(cmd))
            self.sent += 1
        except Exception as exc:  # noqa: BLE001
            self.errors += 1
            self.last_error = str(exc)
            self.connected = False
        return None

    def close(self) -> None:
        self._stop.set()
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:  # noqa: BLE001
                pass


class TcpBodyDriver(_LineDriver):
    """ESP8266/ESP32 na rede (TCP, porta 8266 por padrão): reconecta sozinho quando cai."""

    name = "tcp"

    def __init__(self, host: str, port: int = 8266, *, connect: bool = True) -> None:
        super().__init__()
        self.host, self.port = host, port
        self._sock: socket.socket | None = None
        self._next_try = 0.0
        if connect:
            self._connect()
            self._thread = threading.Thread(target=self._reader, name="corpo-tcp", daemon=True)
            self._thread.start()

    def _connect(self) -> bool:
        if time.time() < self._next_try:
            return False
        try:
            s = socket.create_connection((self.host, self.port), timeout=1.5)
            s.settimeout(0.2)
            self._sock = s
            self.connected = True
            return True
        except OSError as exc:
            self.connected = False
            self.last_error = f"tcp {self.host}:{self.port}: {exc}"
            self._next_try = time.time() + 3.0
            return False

    def _reader(self) -> None:
        buf = b""
        while not self._stop.is_set():
            if self._sock is None:
                if not self._connect():
                    time.sleep(0.5)
                continue
            try:
                chunk = self._sock.recv(512)
            except socket.timeout:
                continue
            except OSError as exc:
                self.last_error = str(exc)
                self._drop()
                continue
            if not chunk:
                self._drop()
                continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._on_line(line)

    def _drop(self) -> None:
        self.connected = False
        try:
            if self._sock is not None:
                self._sock.close()
        except OSError:
            pass
        self._sock = None

    def send(self, cmd: dict) -> dict | None:
        if self._sock is None and not self._connect():
            return None
        try:
            assert self._sock is not None
            self._sock.sendall(encode(cmd))
            self.sent += 1
        except OSError as exc:
            self.errors += 1
            self.last_error = str(exc)
            self._drop()
        return None

    def close(self) -> None:
        self._stop.set()
        self._drop()


def build_body_driver(settings: "Settings") -> tuple[BodyDriver | None, str]:
    """Escolhe o transporte pela configuração: sim (padrão) | serial | tcp | off."""
    kind = (settings.body_driver or "sim").lower()
    if not settings.body_enabled or kind == "off":
        return None, "corpo desligado"
    if kind == "serial":
        if not settings.body_serial_port:
            return SimBodyDriver(), "corpo: ROBO_BODY_SERIAL_PORT vazio; usando o emulador"
        d = SerialBodyDriver(settings.body_serial_port, settings.body_baud)
        return d, (f"corpo: ESP por serial em {settings.body_serial_port}" if d.connected else f"corpo: {d.last_error} (emulador na janela continua)")
    if kind == "tcp":
        d = TcpBodyDriver(settings.body_tcp_host, settings.body_tcp_port)
        return d, (f"corpo: ESP por TCP em {settings.body_tcp_host}:{settings.body_tcp_port}" if d.connected else f"corpo: {d.last_error} (reconecta sozinho)")
    return SimBodyDriver(), "corpo: emulador de servos (janela)"
