"""Sensor de gás: um MQ (placa MH-Sensor) num ESP8266 (`firmware/bip_gas`) avisa o Bip pelo Wi‑Fi de casa.

O ESP mede, decide sozinho se há gás e manda o estado atual uma vez por segundo, em broadcast UDP (porta 8267):

    {"fw":"bip-gas/0.1","id":"a1b2c3","local":"cozinha","estado":"ok","raw":120,"base":95,"limiar":173,"up":412}

    estado: aquecendo (2 min depois de ligar) | ok | gas | falha (fio do sensor solto)

Ninguém precisa do endereço de ninguém: o Bip só escuta a porta, e cada sensor (um por `id`) aparece sozinho. Como
cada pacote traz o estado inteiro, um pacote perdido não faz falta. Sensor calado por `SILENT_S` é sensor que caiu
(sem tomada, sem Wi‑Fi): vira evento também, porque um sensor de gás desligado sem ninguém saber é pior que nenhum.

Eventos para a thread principal (`events()`):
    {"ev":"conectado","id","local","ip"}                          primeiro pacote (ou voltou depois de sumir)
    {"ev":"estado","id","local","estado","antes","raw","base","limiar"}   o estado mudou (`antes` None no primeiro)
    {"ev":"sumiu","id","local"}                                   parou de mandar
    {"ev":"esquecido","id","local"}                               placa esquecida no meio de um alarme: o alarme acaba
"""

from __future__ import annotations

import ipaddress
import json
import socket
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from brain.config import Settings

STATES = ("aquecendo", "ok", "gas", "falha")


def parse_packet(data: bytes) -> dict | None:
    """Um pacote do firmware bip-gas vira {"id","local","estado","raw","base","limiar","up"}; qualquer outra coisa, None."""
    try:
        d = json.loads(data.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    if not isinstance(d, dict) or not str(d.get("fw", "")).startswith("bip-gas") or d.get("estado") not in STATES:
        return None
    clean = lambda v, default: str(v or default).encode("utf-8", "ignore").decode("utf-8")[:32].strip() or default  # noqa: E731 - vai para a tela
    out = {"id": clean(d.get("id"), "?"), "local": clean(d.get("local"), "casa").lower(), "estado": d["estado"]}
    for key in ("raw", "base", "limiar", "up"):
        try:
            out[key] = int(d.get(key) or 0)
        except (TypeError, ValueError):
            out[key] = 0
    return out


def _home_address(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a.is_loopback or a.is_link_local


def _open_socket(port: int) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):  # dois Bips no mesmo notebook (simulador e casa) ouvem o mesmo sensor
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    s.bind(("", port))
    s.settimeout(0.5)
    return s


class GasLink:
    """Os sensores de gás da casa pelo Wi‑Fi. Uma thread escuta a porta UDP e guarda os eventos; `events()` os entrega."""

    name = "sensor de gás"
    SILENT_S = 15.0  # o sensor manda 1×/s; calado por esse tempo, caiu
    RETRY_S = 10.0  # porta ocupada: tenta de novo depois disso

    def __init__(self, port: int = 8267, *, clock: Callable[[], float] = time.time, start: bool = True) -> None:
        self.port = port
        self.clock = clock
        self.sensors: dict[str, dict] = {}  # id → {"local","estado","raw","base","limiar","up","ip","last","online"}
        self.listening = False
        self.last_error = ""
        self._events: deque[dict] = deque(maxlen=200)
        self._lock = threading.Lock()  # `sensors` é alimentado por duas threads: a daqui e a das placas (brain/boards/link.py)
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if start:
            self._thread = threading.Thread(target=self._run, name="sensor-gas", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------ pacotes
    def feed(self, data: bytes, ip: str) -> None:
        """Um pacote chegou de `ip`: atualiza o sensor e gera os eventos do que mudou."""
        if not _home_address(ip):
            return
        p = parse_packet(data)
        if p is None:
            return
        self.feed_packet(p, ip)

    def feed_packet(self, p: dict, ip: str) -> None:
        """Um pacote já conferido ({"id","local","estado","raw","base","limiar","up"}): daqui ou de uma placa com função gás."""
        p = dict(p)
        sid = p.pop("id")
        with self._lock:
            old = self.sensors.get(sid)
            before = old["estado"] if old is not None and old["online"] else None
            self.sensors[sid] = {**p, "ip": ip, "last": self.clock(), "online": True}
            if before is None:
                self._events.append({"ev": "conectado", "id": sid, "local": p["local"], "ip": ip})
            if before != p["estado"]:
                self._events.append({"ev": "estado", "id": sid, "local": p["local"], "estado": p["estado"], "antes": before,
                                     "raw": p["raw"], "base": p["base"], "limiar": p["limiar"]})

    def forget(self, sid: str) -> None:
        """A placa foi esquecida: o sensor sai da lista. Se estava em alarme, o evento `esquecido` solta o alarme (sem fala)."""
        with self._lock:
            old = self.sensors.pop(sid, None)
            if old is not None and old["online"] and old["estado"] == "gas":
                self._events.append({"ev": "esquecido", "id": sid, "local": old["local"]})

    def report_missing(self, sid: str, local: str) -> None:
        """Placa de gás cadastrada que nunca apareceu depois da partida: vale como sensor que sumiu."""
        self._events.append({"ev": "sumiu", "id": sid, "local": local})

    def check_silence(self) -> None:
        now = self.clock()
        with self._lock:
            for sid, st in list(self.sensors.items()):
                if st["online"] and now - st["last"] > self.SILENT_S:
                    st["online"] = False
                    self._events.append({"ev": "sumiu", "id": sid, "local": st["local"]})

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._sock is None:
                try:
                    self._sock = _open_socket(self.port)
                    self.listening, self.last_error = True, ""
                except OSError as exc:
                    self.last_error = f"porta UDP {self.port}: {exc}"
                    self.check_silence()  # sem porta ninguém chega: quem estava online vira "sumiu"
                    self._stop.wait(self.RETRY_S)
                    continue
            try:
                data, addr = self._sock.recvfrom(1024)
            except socket.timeout:
                data, addr = b"", None
            except OSError as exc:  # rede caiu, socket fechado
                if not self._stop.is_set():
                    self.last_error = str(exc)
                self._close_socket()
                self._stop.wait(1.0)
                continue
            if addr is not None:
                self.feed(data, addr[0])
            self.check_silence()

    # ------------------------------------------------------------ para a thread principal
    def events(self) -> list[dict]:
        out: list[dict] = []
        while self._events:
            try:
                out.append(self._events.popleft())
            except IndexError:
                break
        return out

    def status(self) -> dict:
        now = self.clock()
        with self._lock:
            sensors = [{"id": sid, **{k: st[k] for k in ("local", "estado", "raw", "base", "limiar", "up", "ip", "online")},
                        "age_s": round(now - st["last"], 1)} for sid, st in sorted(self.sensors.items())]
        return {"port": self.port, "listening": self.listening, "last_error": self.last_error, "sensors": sensors}

    def _close_socket(self) -> None:
        self.listening = False
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._close_socket()


def build_gas(settings: "Settings") -> tuple[GasLink | None, str]:
    """O sensor de gás pela configuração: `ROBO_GAS_PORT` é a porta UDP (a do firmware); `ROBO_GAS_ENABLED=false` desliga."""
    port = int(getattr(settings, "gas_port", 8267) or 0)
    if not getattr(settings, "gas_enabled", True) or port <= 0:
        return None, "sensor de gás: desligado"
    return GasLink(port), f"sensor de gás (ESP8266 pelo Wi‑Fi): ouvindo a porta UDP {port}"
