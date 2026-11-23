"""O rosto de verdade: ESP32-S3 com a tela redonda de 1,28" (`firmware/bip_face/`).

O rosto é uma parte do corpo. Tudo o que o `Body` faz (postura da emoção, gesto, fala com o volume, olhar para quem a
câmera vê, ouvindo/pensando/falando) também vai para a tela, como intenção; quem anima (piscar, olhar em volta, a boca
acompanhando a voz, o anel de estado) é o firmware, a ~40 fps. Mensagens JSON por linha pela USB (115200); o contrato
está no cabeçalho de `firmware/bip_face/src/main.cpp`.

Liga sozinho: com `ROBO_FACE_PORT=auto` (padrão) procura a placa nas portas USB que aparecerem (ela responde
`{"ev":"hello","fw":"bip-face/…"}`), reconecta quando o cabo volta e reenvia o estado. Sem placa, não faz nada.
Uma porta que não respondeu como rosto não é aberta de novo enquanto continuar ligada (abrir a serial reinicia a
maioria dos ESP — não dá para ficar cutucando o ESP dos servos).
"""

from __future__ import annotations

import glob
import re
import threading
import time
import unicodedata
from collections import deque
from typing import TYPE_CHECKING, Callable

from .protocol import encode, parse_line

if TYPE_CHECKING:
    from brain.config import Settings

FACE_FW = "bip-face"
PORT_PATTERNS = ("/dev/cu.usbmodem*", "/dev/cu.usbserial*", "/dev/cu.wchusbserial*", "/dev/cu.SLAB_USBtoUART*", "/dev/ttyACM*", "/dev/ttyUSB*")

# gesto do corpo → reação rápida do rosto (os de ritmo da fala — concordar, inclinar — ficam de fora)
GESTURE_FACE: dict[str, tuple[str, int]] = {
    "rir": ("riso", 1600), "comemorar": ("animado", 1800), "dancar": ("riso", 2600), "abraco": ("love", 2200),
    "acenar": ("feliz", 1400), "cumprimentar": ("feliz", 1400), "orgulho": ("feliz", 1500), "cocar_cabeca": ("confuso", 1800),
    "dar_de_ombros": ("ironico", 1400), "encolher": ("envergonhado", 1600), "bocejar": ("sono", 2200), "negar": ("ironico", 900),
}


def speech_text(text: str, limit: int = 400) -> str:
    """O texto da fala como a boca da tela lê: minúsculo, sem acento, sem emoji; "ch" vira "x" (o bico do "ch")."""
    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.replace("ch", "x").replace("lh", "l").replace("nh", "n").replace("qu", "k").replace("gu", "g")
    t = re.sub(r"[^a-z0-9 ,.;:!?]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:limit]


def _open_serial(port: str, baud: int):
    import serial  # type: ignore

    s = serial.Serial()
    s.port, s.baudrate, s.timeout, s.write_timeout = port, baud, 0.05, 0.5
    s.dtr = s.rts = False  # não segura a placa em reset nem em modo de gravação
    s.open()
    return s


class FaceLink:
    """A tela do Bip pela USB. Os métodos só guardam o estado e mandam o que mudou; uma thread conecta, lê e manda o batimento."""

    name = "rosto"

    def __init__(self, port: str = "auto", baud: int = 115200, *, exclude: tuple[str, ...] | list[str] = (),
                 opener: Callable[[str, int], object] | None = None, scan_s: float = 2.0, hello_timeout_s: float = 4.0,
                 ports: Callable[[], list[str]] | None = None, start: bool = True) -> None:
        self.port_cfg = port or "auto"
        self.baud = baud
        self.exclude = {p for p in exclude if p}
        self._opener = opener or _open_serial
        self._ports = ports or self._list_ports
        self.scan_s, self.hello_timeout_s = scan_s, hello_timeout_s
        self._lock = threading.Lock()
        self._ser = None
        self.port: str | None = None
        self.fw = ""
        self.connected = False
        self.last_error = ""
        self.sent = 0
        self.last_pong: dict = {}
        self._last_rx = 0.0
        self._rejected: set[str] = set()
        self.probing: str | None = None  # a porta que a sonda está olhando agora (quem reserva uma porta espera por isto)
        self._events: deque[dict] = deque(maxlen=100)
        # estado desejado: reenviado inteiro quando a placa (re)conecta
        self._expr = ("neutro", 0.6)
        self._mode = "idle"
        self._talk = False
        self._level: float | None = None
        self._look = (0.0, 0.0)
        self._seen = False
        self._sleep = False
        self._fx: dict[str, bool] = {}  # efeitos por cima da expressão (as nuvens do alarme de gás)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if start:
            self._thread = threading.Thread(target=self._run, name="rosto-usb", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------ intenções
    def expression(self, emotion: str, intensity: float = 0.6) -> None:
        e = (str(emotion or "neutro"), round(max(0.0, min(1.0, float(intensity))), 2))
        if e != self._expr:
            self._expr = e
            self._send({"cmd": "face", "expr": e[0], "intensity": e[1]})

    def mode(self, mode: str) -> None:
        if mode != self._mode:
            self._mode = mode
            self._send({"cmd": "mode", "mode": mode})

    def talk(self, on: bool, level: float | None = None) -> None:
        """`level` só quando é o volume medido da voz; sem ele a boca do rosto fala sozinha."""
        if not on and not self._talk:
            return
        self._talk = on
        self._level = level if on else None
        msg: dict = {"cmd": "talk", "on": on}
        if on and level is not None:
            msg["level"] = round(max(0.0, min(1.0, level)), 2)
        self._send(msg)

    def say(self, text: str) -> None:
        """O que ele vai falar (ou começou a falar): a boca da tela forma as sílabas desse texto."""
        t = speech_text(text)
        if t:
            self._send({"cmd": "say", "text": t})

    def look(self, yaw: float, pitch: float) -> None:
        lk = (round(float(yaw), 1), round(float(pitch), 1))
        if lk != self._look:
            self._look = lk
            self._send({"cmd": "look", "yaw": lk[0], "pitch": lk[1]})

    def seen(self, flag: bool) -> None:
        """Tem alguém na frente da câmera: o rosto não pega no sono."""
        if flag != self._seen:
            self._seen = flag
            self._send({"cmd": "ping", "seen": flag})

    def react(self, expr: str, ms: int = 1500) -> None:
        self._send({"cmd": "react", "expr": expr, "ms": int(ms)})

    def gesture(self, name: str) -> None:
        r = GESTURE_FACE.get(name)
        if r:
            self.react(*r)

    def fx(self, name: str, on: bool) -> None:
        """Um efeito por cima da expressão. Hoje só `gas`: nuvens subindo pela tela enquanto o alarme de gás durar."""
        if bool(on) != self._fx.get(name, False):
            self._fx[name] = bool(on)
            self._send({"cmd": "fx", "name": name, "on": bool(on)})

    def sleep(self, on: bool) -> None:
        self._sleep = on
        self._send({"cmd": "sleep", "on": on})

    # ------------------------------------------------------------ leitura
    def events(self) -> list[dict]:
        out = list(self._events)
        self._events.clear()
        return out

    def status(self) -> dict:
        return {"driver": self.name, "connected": self.connected, "port": self.port, "fw": self.fw, "sent": self.sent,
                "last_error": self.last_error, "state": self.last_pong or None,
                "rx_age_s": round(time.time() - self._last_rx, 1) if self._last_rx else None}

    def close(self) -> None:
        self._stop.set()
        self._drop(quiet=True)

    # ------------------------------------------------------------ transporte
    def _send(self, msg: dict) -> bool:
        with self._lock:
            ser = self._ser if self.connected else None
            if ser is None:
                return False
            try:
                ser.write(encode(msg))
                self.sent += 1
                return True
            except Exception as exc:  # noqa: BLE001 - cabo puxado: a thread reconecta
                self.last_error = str(exc)
        self._drop()
        return False

    def _resync(self) -> None:
        self._send({"cmd": "face", "expr": self._expr[0], "intensity": self._expr[1]})
        self._send({"cmd": "mode", "mode": self._mode})
        self._send({"cmd": "look", "yaw": self._look[0], "pitch": self._look[1]})
        if self._talk:
            self._send({"cmd": "talk", "on": True})
        if self._sleep:
            self._send({"cmd": "sleep", "on": True})
        for name, on in self._fx.items():
            self._send({"cmd": "fx", "name": name, "on": on})
        self._send({"cmd": "ping", "seen": self._seen})

    def rejected_ports(self) -> set[str]:
        """Portas que já não responderam como rosto: outra placa (o toque no metal) pode abri-las sem reiniciar a tela."""
        try:
            return set(self._rejected)
        except RuntimeError:  # a thread do rosto mexeu no conjunto bem agora: na próxima volta
            return set()

    @staticmethod
    def _list_ports() -> list[str]:
        return sorted({p for pat in PORT_PATTERNS for p in glob.glob(pat)})

    def _candidates(self) -> list[str]:
        if self.port_cfg != "auto":
            return [self.port_cfg]
        present = [p for p in self._ports() if p not in self.exclude]
        self._rejected &= set(present)  # tirou e pôs de volta: pode ser outra placa, tenta de novo
        return [p for p in present if p not in self._rejected]

    def _probe(self, port: str):
        """A sonda de uma porta. Marca `probing` ANTES de conferir o `exclude`: quem reserva a porta (`brain/boards/usb.py`)
        põe em `exclude` e espera `probing` soltar; porta reservada no meio da varredura não é aberta nem rejeitada."""
        self.probing = port
        try:
            if port in self.exclude:
                return None, None
            return self._probe_open(port)
        finally:
            self.probing = None

    def _probe_open(self, port: str):
        """Abre a porta e espera o hello do rosto (a placa reinicia ao abrir: o hello do boot ou o da pergunta)."""
        try:
            ser = self._opener(port, self.baud)
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{port}: {exc}"
            return None, None
        buf, t0, asked = b"", time.time(), 0
        try:
            while time.time() - t0 < self.hello_timeout_s and not self._stop.is_set():
                if asked < 2 and time.time() - t0 > (0.3 if asked == 0 else 1.6):
                    ser.write(encode({"cmd": "hello"}))
                    asked += 1
                buf += ser.read(256) or b""
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    msg = parse_line(line)
                    if msg and msg.get("ev") == "hello" and str(msg.get("fw", "")).startswith(FACE_FW):
                        return ser, msg
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{port}: {exc}"
        try:
            ser.close()
        except Exception:  # noqa: BLE001
            pass
        if self.port_cfg == "auto":
            self._rejected.add(port)
        return None, None

    def _connect(self) -> bool:
        for port in self._candidates():
            ser, hello = self._probe(port)
            if ser is None:
                continue
            with self._lock:
                self._ser, self.port, self.connected = ser, port, True
                self.fw = str(hello.get("fw", ""))
                self._last_rx = time.time()
            self.last_error = ""
            self._resync()
            self._events.append({"ev": "conectado", "port": port, "fw": self.fw})
            return True
        return False

    def _drop(self, quiet: bool = False) -> None:
        with self._lock:
            ser, was = self._ser, self.connected
            self._ser, self.connected = None, False
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001
                pass
        if was and not quiet:
            self._events.append({"ev": "desconectado", "port": self.port})

    def _on_line(self, line: bytes) -> None:
        msg = parse_line(line)
        if not msg:
            return
        self._last_rx = time.time()
        ev = msg.get("ev")
        if ev == "pong":
            self.last_pong = {k: v for k, v in msg.items() if k != "ev"}
        elif ev == "hello":  # a placa reiniciou sozinha (botão RST): manda o estado de novo
            self.fw = str(msg.get("fw", self.fw))
            self._resync()
        elif ev:
            self._events.append(msg)

    def _run(self) -> None:
        buf, next_ping = b"", 0.0
        while not self._stop.is_set():
            if not self.connected:
                if not self._connect():
                    self._stop.wait(self.scan_s)
                    continue
                buf, next_ping = b"", 0.0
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
            now = time.time()
            if now >= next_ping:
                next_ping = now + 1.0
                self._send({"cmd": "ping", "seen": self._seen})
            if self.connected and now - self._last_rx > 6.0:  # não responde mais: fecha e procura de novo
                self.last_error = "o rosto parou de responder"
                self._drop()


def build_face(settings: "Settings", exclude: tuple[str, ...] | list[str] = ()) -> tuple[FaceLink | None, str]:
    """O rosto pela configuração: `ROBO_FACE_PORT=auto` (procura sozinho) | caminho da porta | `off`. `exclude`: portas
    de outras placas que ele nunca abre (a da malha LoRa)."""
    port = (getattr(settings, "face_port", "auto") or "auto").strip()
    if not getattr(settings, "face_enabled", True) or port.lower() in ("off", "nao", "não", "0", "false"):
        return None, "rosto: desligado"
    try:
        import serial  # type: ignore  # noqa: F401
    except ImportError:
        return None, "rosto: falta o pyserial (pip install pyserial)"
    exclude = ([settings.body_serial_port] if settings.body_serial_port else []) + list(exclude)
    face = FaceLink(port, getattr(settings, "face_baud", 115200), exclude=exclude)
    where = "procurando na USB" if port == "auto" else f"em {port}"
    return face, f"rosto (ESP32 com tela redonda): {where}"
