"""Placas de mentira: para os testes e para ver a tela sem hardware (`ROBO_BOARDS_FAKE=true`).

- `FakeNodeBoard`: a serial de uma placa (`write`/`read`/`close`, como o pyserial). Fala o protocolo do bip-node inteiro
  (hello com `boot`, autoteste, redes, config → reinício → Wi‑Fi) ou imita as outras placas que podem estar na USB
  (rosto, toque, servos, sensor de gás antigo, placa muda). Com `heartbeat=True` manda batimentos UDP assinados de
  verdade para `127.0.0.1:<porta da config>` depois que "entra no Wi‑Fi".
- `fake_comports()`: o que o pyserial listaria: `/dev/cu.placa-falsa` (ponte CH343) e `/dev/cu.rosto-falso` (USB nativa).
- `FakeRunner`: o esptool de mentira (version, flash-id, read-mac, write-flash com progresso). Guarda `argv` e `env`
  de cada chamada; ao "gravar", troca o firmware da placa falsa para o bip-node.

A senha do Wi‑Fi que a placa falsa recebe fica só em `FakeNodeBoard.configs` (é assim que os testes conferem que ela
não apareceu em nenhum outro lugar).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import random
import math
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .flash import RC_CANCEL, Esptool, Flasher, Tools

FAKE_PORT = "/dev/cu.placa-falsa"
FAKE_FACE_PORT = "/dev/cu.rosto-falso"
KINDS = ("node", "muda", "outra", "rosto", "toque", "servos", "gas-antigo")
ROLES = ("vazia", "gas")
# o vetor de teste do protocolo (o `autoteste` do firmware assina exatamente isto)
TEST_KEY = "000102030405060708090a0b0c0d0e0f"
TEST_BODY = b'{"fw":"bip-node/1.0","id":"5ce522750714","funcao":"gas","up":61,"b":7,"seq":57,"rssi":-61,"estado":"ok","raw":212,"base":198,"limiar":317'
CHIP_NAMES = {"esp32s3": "ESP32-S3", "esp8266": "ESP8266", "esp32c3": "ESP32-C3", "esp32": "ESP32"}
_BOOT_NOISE = b"\x00\xfe\x1c\xe0rl\x00l\x9c\x9e|\x00\x8cl\xe0|\x02\x0c\x0c{\x8c\xff "  # o boot do ESP8266 a 74880, lido a 115200


def _sign(body: bytes, key_hex: str) -> str:
    """A assinatura como o firmware a calcula: 8 primeiros bytes do HMAC‑SHA256, em hex."""
    return hmac.new(bytes.fromhex(key_hex), body, hashlib.sha256).digest()[:8].hex()


class FakeNodeBoard:
    """Uma placa na ponta do cabo. `kind` diz o que ela é; `wifi` diz como a rede responde depois do `config`:
    "ok" | "senha" | "rede" | "tempo" (a placa avisa o motivo) | "nunca" (fica tentando sem dizer nada)."""

    def __init__(self, fw: str = "bip-node/1.0", chip: str = "esp32s3", id: str = "5ce522750714", wifi: str = "ok", kind: str = "node", *,  # noqa: A002
                 cfg: dict | None = None, boot: int = 0, redes: list[dict] | None = None, redes_busy: int = 0,
                 autoteste: str = "ok", garbage: bool = False, reset_on_open: bool = True, heartbeat: bool = False,
                 wifi_delay_s: float = 0.05, scan_s: float = 0.02, estado_s: float = 2.0, beat_s: float = 1.0,
                 ip: str = "192.168.68.57", rssi: int = -58) -> None:
        if kind not in KINDS:
            raise ValueError(f"placa falsa: tipo desconhecido ({kind})")
        self.fw, self.chip, self.id, self.wifi_mode, self.kind = fw, chip, id, wifi, kind
        self.cfg: dict | None = dict(cfg) if cfg else None  # o que está "na EEPROM": ssid, senha, funcao, chave, porta
        self.boot = boot  # contador de boot persistente
        self.redes = list(redes) if redes is not None else [{"ssid": "Casa", "rssi": -48, "canal": 6}, {"ssid": "Vizinho 2G", "rssi": -71, "canal": 11}]
        self.redes_busy = redes_busy  # quantas vezes responde "ocupada" antes de listar
        self.autoteste = autoteste  # "ok" | "errado" (assina errado) | "sem" (firmware sem o comando)
        self.garbage, self.reset_on_open, self.heartbeat = garbage, reset_on_open, heartbeat
        self.wifi_delay_s, self.scan_s, self.estado_s, self.beat_s = wifi_delay_s, scan_s, estado_s, beat_s
        self.ip, self.rssi = ip, rssi
        self.wander = False  # True: o rssi dos batimentos balança de tempos em tempos (demonstração do radar)
        self.gas_estado = "ok"  # o que a função gás relata nos batimentos
        self.configs: list[dict] = []  # cada `config` recebido, inteiro (o único lugar onde a senha fica)
        self.rx: list[dict] = []  # os comandos recebidos (o `config` entra sem os valores)
        self.opens = 0
        self.closed = False
        self.gone = False  # cabo puxado
        self.wifi = "sem-config"  # sem-config | conectando | ok | erro
        self.beats = 0  # batimentos UDP mandados
        self._out = bytearray()
        self._in = b""
        self._lock = threading.RLock()
        self._booted = False
        self._t0 = time.time()
        self._seq = 0
        self._later: list[tuple[float, Callable[[], None]]] = []
        self._next_periodic = 0.0
        self._beat_stop = threading.Event()
        self._beat_thread: threading.Thread | None = None

    # ------------------------------------------------------------ a serial (como o pyserial)
    def opener(self, port: str | None = None, baud: int = 115200) -> "FakeNodeBoard":
        """Para passar como `opener=placa.opener`: abre (de novo) a porta; a placa reinicia, como um ESP de verdade."""
        with self._lock:
            if self.gone:
                raise OSError("porta não existe")
            self.closed = False
            self.opens += 1
            self._out.clear()
            self._in = b""
            if not self._booted or self.reset_on_open:
                self._boot()
        return self

    def write(self, data: bytes) -> int:
        with self._lock:
            self._alive()
            self._in += bytes(data)
            while b"\n" in self._in:
                raw, self._in = self._in.split(b"\n", 1)
                self._on_line(raw.decode("utf-8", "replace").strip())
        return len(data)

    def read(self, n: int = 1) -> bytes:
        time.sleep(0.005)
        with self._lock:
            self._alive()
            self._tick()
            chunk = bytes(self._out[:n])
            del self._out[:n]
        return chunk

    def close(self) -> None:
        self.closed = True

    def unplug(self) -> None:
        """Cabo puxado: a porta some e os batimentos param."""
        self.gone = True
        self.stop_heartbeat()

    def _alive(self) -> None:
        if self.closed or self.gone:
            raise OSError("cabo puxado")
        if not self._booted:
            self._boot()

    # ------------------------------------------------------------ o que a placa diz
    def _emit(self, msg: dict | str | bytes) -> None:
        if isinstance(msg, dict):
            msg = json.dumps(msg, ensure_ascii=False, separators=(",", ":"))
        self._out += msg if isinstance(msg, bytes) else (msg + "\n").encode("utf-8")

    def hello(self) -> dict:
        cfg = self.cfg
        return {"ev": "hello", "fw": self.fw, "id": self.id, "chip": self.chip, "funcao": cfg["funcao"] if cfg else "vazia", "cfg": cfg is not None,
                "wifi": cfg["ssid"] if cfg else "", "ip": self.ip if self.wifi == "ok" else None, "boot": self.boot}

    def _role_fields(self) -> dict:
        if not self.cfg or self.cfg["funcao"] != "gas":
            return {}
        raw = 205 + int(9 * math.sin(time.time() / 2.0))  # a leitura varia, como um sensor de verdade
        return {"estado": self.gas_estado, "raw": raw if self.gas_estado != "gas" else 520, "base": 198, "limiar": 317}

    def _boot(self) -> None:
        """Liga (ou reinicia): conta o boot e diz o que cada tipo de placa diz ao ligar."""
        self._booted = True
        self._t0, self._seq, self._later = time.time(), 0, []
        self._next_periodic = time.time() + (0.05 if self.kind == "toque" else self.estado_s if self.kind == "node" else 1.0)
        self.boot += 1
        if self.kind == "node":
            if self.garbage:
                self._emit(_BOOT_NOISE)  # sem fim de linha: o hello vem colado no lixo
            self.wifi = "conectando" if self.cfg else "sem-config"
            self._emit(self.hello())
            if self.cfg:
                self._emit({"ev": "wifi", "estado": "conectando", "ssid": self.cfg["ssid"]})
                if self.wifi_mode != "nunca":
                    self._later.append((time.time() + self.wifi_delay_s, self._wifi_result))
        elif self.kind == "rosto":
            self._emit({"ev": "hello", "fw": "bip-face/1.0", "w": 240, "h": 240, "exprs": 20})
        elif self.kind == "servos":
            self._emit({"ev": "hello", "fw": "bip-body/0.1", "servos": 16, "ip": "sem wifi"})
        elif self.kind == "gas-antigo":
            self._emit({"ev": "hello", "fw": "bip-gas/0.1", "local": "cozinha", "wifi": "MinhaRede"})
        elif self.kind == "toque":
            self._emit("I,toque-metal pronto")
        elif self.kind == "outra":
            self._emit("ets Jul 29 2019 12:21:46")
            self._emit("Blink pronto")

    def _wifi_result(self) -> None:
        if self.wifi_mode == "ok":
            self.wifi = "ok"
            self._emit({"ev": "wifi", "estado": "ok", "ip": self.ip, "rssi": self.rssi})
            if self.heartbeat and self.cfg:
                self.start_heartbeat(int(self.cfg["porta"]))
        else:
            self.wifi = "erro"
            self._emit({"ev": "wifi", "estado": "erro", "motivo": self.wifi_mode})

    def _tick(self) -> None:
        """O relógio da placa: o que estava marcado para depois e as linhas periódicas."""
        now = time.time()
        due = [fn for at, fn in self._later if at <= now]
        self._later = [(at, fn) for at, fn in self._later if at > now]
        for fn in due:
            fn()
        if now < self._next_periodic or self.kind in ("muda", "rosto", "servos", "outra"):
            return
        up = int(now - self._t0)
        if self.kind == "node":
            self._next_periodic = now + self.estado_s
            self._emit({"ev": "estado", "wifi": self.wifi, "ip": self.ip if self.wifi == "ok" else None, "up": up, **self._role_fields()})
        elif self.kind == "gas-antigo":
            self._next_periodic = now + 1.0
            self._emit({"fw": "bip-gas/0.1", "id": self.id[-6:], "local": "cozinha", "estado": "ok", "raw": 212, "base": 198, "limiar": 317, "up": up})
        elif self.kind == "toque":
            self._next_periodic = now + 0.1
            self._emit(f"V,{up * 1000},porta,16200,16200,16200,0")
            self._emit(f"V,{up * 1000},cerca,16000,16000,16000,0")

    # ------------------------------------------------------------ o que a placa ouve
    def _on_line(self, line: str) -> None:
        if self.kind in ("muda", "toque", "gas-antigo", "outra") or not line.startswith("{"):
            return
        try:
            msg = json.loads(line)
            cmd = str(msg["cmd"])
        except (ValueError, KeyError, TypeError):
            if self.kind == "node":
                self._emit({"ok": False, "cmd": "", "erro": "json"})
            return
        self.rx.append({"cmd": "config"} if cmd == "config" else msg)
        if self.kind == "rosto":
            if cmd == "hello":
                self._emit({"ev": "hello", "fw": "bip-face/1.0", "w": 240, "h": 240, "exprs": 20})
            elif cmd == "ping":
                self._emit({"ev": "pong", "expr": "neutro", "mode": "idle", "sleep": 0})
            return
        if self.kind == "servos":
            if cmd == "ping":
                self._emit({"ok": True, "cmd": "ping", "fw": "bip-body/0.1", "t": int((time.time() - self._t0) * 1000)})
            else:
                self._emit({"ok": False, "cmd": cmd, "error": "comando desconhecido"})
            return
        self._node_command(cmd, msg)

    def _node_command(self, cmd: str, msg: dict) -> None:
        if cmd == "hello":
            self._emit(self.hello())
        elif cmd == "autoteste" and self.autoteste != "sem":
            sig = _sign(TEST_BODY, TEST_KEY)
            self._emit({"ok": True, "cmd": "autoteste", "sig": sig if self.autoteste == "ok" else sig[::-1]})
        elif cmd == "redes":
            if self.redes_busy > 0:
                self.redes_busy -= 1
                self._emit({"ok": False, "cmd": "redes", "erro": "ocupada"})
            else:
                nets = sorted(self.redes, key=lambda n: -int(n.get("rssi", -100)))[:12]
                self._later.append((time.time() + self.scan_s, lambda: self._emit({"ok": True, "cmd": "redes", "redes": nets})))
        elif cmd == "config":
            erro = self._config_error(msg)
            if erro:
                self._emit({"ok": False, "cmd": "config", "erro": erro})
                return
            self.configs.append(dict(msg))
            self.cfg = {"ssid": msg["ssid"], "senha": msg["senha"], "funcao": msg["funcao"], "chave": msg["chave"], "porta": int(msg["porta"])}
            self._emit({"ok": True, "cmd": "config"})
            self._boot()  # grava e reinicia
        elif cmd == "piscar":
            self._emit({"ok": True, "cmd": "piscar"})
        elif cmd == "apagar":
            self.cfg = None
            self._emit({"ok": True, "cmd": "apagar"})
            self._boot()
        elif cmd == "reiniciar":
            self._emit({"ok": True, "cmd": "reiniciar"})
            self._boot()
        else:
            self._emit({"ok": False, "cmd": cmd, "erro": "comando desconhecido"})

    @staticmethod
    def _config_error(msg: dict) -> str:
        ssid, senha, chave, porta = msg.get("ssid"), msg.get("senha"), msg.get("chave"), msg.get("porta")
        if not isinstance(ssid, str) or not 1 <= len(ssid.encode("utf-8")) <= 32:
            return "ssid"
        if not isinstance(senha, str) or (senha != "" and not 8 <= len(senha.encode("utf-8")) <= 63):
            return "senha"
        if msg.get("funcao") not in ROLES:
            return "funcao"
        if not isinstance(chave, str) or len(chave) != 32 or any(c not in "0123456789abcdef" for c in chave.lower()):
            return "chave"
        if not isinstance(porta, int) or isinstance(porta, bool) or not 1 <= porta <= 65535:
            return "porta"
        return ""

    # ------------------------------------------------------------ fora da serial
    def sees(self, ssid: str, rssi: int = -52, canal: int = 6) -> None:
        """Põe uma rede entre as que a placa enxerga (o modo de mentira põe aqui a rede guardada no Bip)."""
        self.redes = [n for n in self.redes if n.get("ssid") != ssid] + [{"ssid": ssid, "rssi": rssi, "canal": canal}]

    def flash(self, fw: str = "bip-node/1.0") -> None:
        """O esptool de mentira gravou: a placa passa a ser um bip-node (a configuração que havia sobrevive)."""
        with self._lock:
            if self.kind != "node":
                self.cfg = None
            self.kind, self.fw = "node", fw
            self._booted = False
            self._out.clear()

    def packet(self) -> bytes:
        """Um batimento assinado, como o firmware manda: `fw,id,funcao,up,b,seq,rssi`, a leitura da função e o `sig`."""
        with self._lock:
            cfg = self.cfg or {"funcao": "vazia", "chave": TEST_KEY}
            self._seq += 1
            rssi = self.rssi
            if self.wander:  # para o radar ter o que mostrar: parado quase sempre e, a cada 45 s, "alguém passa" por uns 12 s
                rssi += random.choice((-7, -4, 0, 3, 5)) if (time.time() - self._t0) % 45 < 12 else random.choice((-1, 0, 0, 0))
            body = (f'{{"fw":"{self.fw}","id":"{self.id}","funcao":"{cfg["funcao"]}","up":{int(time.time() - self._t0)},"b":{self.boot},'
                    f'"seq":{self._seq},"rssi":{rssi}')
            for k, v in self._role_fields().items():
                body += f',"{k}":{json.dumps(v)}'
            raw = body.encode("utf-8")
            return raw + b',"sig":"' + _sign(raw, cfg["chave"]).encode("ascii") + b'"}'

    def start_heartbeat(self, port: int, host: str = "127.0.0.1") -> None:
        """Passa a mandar um batimento UDP assinado por `beat_s` para `host:port` enquanto o "Wi‑Fi" estiver ok."""
        if self._beat_thread is not None and self._beat_thread.is_alive():
            return
        self._beat_stop.clear()

        def loop() -> None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                while not self._beat_stop.is_set():
                    with self._lock:
                        self._tick()
                        ok = self.wifi == "ok" and self.cfg is not None and not self.gone
                    if ok:
                        try:
                            sock.sendto(self.packet(), (host, int(port)))
                            self.beats += 1
                        except OSError:
                            pass
                    self._beat_stop.wait(self.beat_s)
            finally:
                sock.close()

        self._beat_thread = threading.Thread(target=loop, name="placa-falsa", daemon=True)
        self._beat_thread.start()

    def stop_heartbeat(self) -> None:
        self._beat_stop.set()


def fake_opener(boards: dict[str, FakeNodeBoard]) -> Callable[[str, int], FakeNodeBoard]:
    """Um `opener(port, baud)` para várias placas falsas, por porta; porta que não existe dá `OSError`."""

    def opener(port: str, baud: int = 115200) -> FakeNodeBoard:
        board = boards.get(port)
        if board is None:
            raise OSError("porta não existe")
        return board.opener(port, baud)

    return opener


# ---------------------------------------------------------------- a USB de mentira
@dataclass
class FakePortInfo:
    """O que o `serial.tools.list_ports.comports()` devolve, só com o que o Bip lê."""

    device: str
    vid: int | None = None
    pid: int | None = None
    serial_number: str | None = None
    description: str = "n/a"
    location: str | None = None
    manufacturer: str | None = None
    product: str | None = None


def fake_comports(extra: list | None = None) -> list[FakePortInfo]:
    """A placa nova (ponte CH343) e uma placa de USB nativa (como o rosto), mais o que vier em `extra`."""
    return [FakePortInfo(FAKE_PORT, 0x1A86, 0x55D3, "5CE5227507", "USB Single Serial", "0-1.1"),
            FakePortInfo(FAKE_FACE_PORT, 0x303A, 0x1001, "34:85:18:AA:BB:CC", "USB JTAG/serial debug unit", "0-1.2"),
            *(extra or [])]


# ---------------------------------------------------------------- o esptool de mentira
_FLASH_ID_V5 = """esptool v{version}
Connected to {chip} on {port}:
Chip type:          {chip} (QFN56) (revision v0.2)
Features:           Wi-Fi, BT 5 (LE), Dual Core + LP Core, 240MHz, Embedded PSRAM 8MB (AP_3v3)
Crystal frequency:  40MHz
MAC:                {mac}

Stub flasher running.

Flash Memory Information:
=========================
Manufacturer: c8
Device: 4017
Detected flash size: {mb}MB
Flash type set in eFuse: quad (4 data lines)
Flash voltage set by eFuse: 3.3V

Hard resetting via RTS pin..."""
_FLASH_ID_V4 = """esptool.py v{version}
Serial port {port}
Connecting....
Detecting chip type... {chip}
Chip is {chip} (revision v0.2)
Features: WiFi, BLE, Embedded PSRAM 8MB (AP_3v3)
Crystal is 40MHz
MAC: {mac}
Uploading stub...
Running stub...
Stub running...
Manufacturer: c8
Device: 4017
Detected flash size: {mb}MB
Hard resetting via RTS pin..."""
_NO_CONNECT = "Connecting......................................\n\nA fatal error occurred: Failed to connect to Espressif device: No serial data received."


class FakeRunner:
    """O `runner` do `Flasher` sem esptool nem placa: responde `version`, `flash-id`, `read-mac` e `write-flash` com
    saídas enlatadas e guarda cada chamada em `calls` ({"argv", "env", "cwd"})."""

    def __init__(self, board: FakeNodeBoard | None = None, *, version: str = "5.4.0", chip: str | None = None, mac: str | None = None,
                 flash_mb: int = 8, fmt: str = "v5", connect_fail: bool = False, fail_writes: int = 0, fw: str = "bip-node/1.0",
                 step_s: float = 0.0) -> None:
        self.board = board
        self.version = version
        self.chip = chip or CHIP_NAMES.get(board.chip if board else "esp32s3", "ESP32-S3")  # o chip que "está" na porta
        ident = board.id if board else "5ce522750714"
        self.mac = mac or ":".join(ident[i:i + 2] for i in range(0, 12, 2))
        self.flash_mb = flash_mb
        self.fmt = fmt  # "v5" | "v4" (formato da saída do flash-id) | "nada" (não diz o chip: plano B)
        self.connect_fail = connect_fail  # a placa não entra em modo de gravação
        self.fail_writes = fail_writes  # quantas gravações falham antes de uma dar certo
        self.fw = fw
        self.step_s = step_s  # pausa entre as linhas de progresso (para a tela mostrar a barra andando)
        self.calls: list[dict] = []

    @property
    def argvs(self) -> list[list[str]]:
        return [c["argv"] for c in self.calls]

    def commands(self) -> list[str]:
        """O comando de cada chamada, sempre com hífen ("flash-id", "write-flash"…)."""
        return [self._command(a) for a in self.argvs]

    @staticmethod
    def _command(argv: list[str]) -> str:
        return next((a.replace("_", "-") for a in argv if a.replace("_", "-") in ("version", "flash-id", "read-mac", "write-flash")), "")

    @staticmethod
    def _option(argv: list[str], name: str) -> str:
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else ""

    def __call__(self, argv: list[str], *, env: dict[str, str], cwd: str | None = None, on_line: Callable[[str], None] | None = None,
                 cancel: threading.Event | None = None, timeout_s: float | None = None) -> int:
        argv = list(argv)
        self.calls.append({"argv": argv, "env": dict(env), "cwd": cwd})
        say = on_line or (lambda _line: None)
        cmd = self._command(argv)
        old = int(self.version.split(".")[0]) < 5
        if cmd == "version":
            say(f"esptool{'.py' if old else ''} v{self.version}")
            say(self.version)
            return 0
        if self.connect_fail:
            for line in _NO_CONNECT.splitlines():
                say(line)
            return 2
        port = self._option(argv, "--port")
        if cmd == "flash-id":
            if self.fmt == "nada":
                say(f"esptool v{self.version}")
                say("Hard resetting via RTS pin...")
                return 0
            text = (_FLASH_ID_V4 if self.fmt == "v4" else _FLASH_ID_V5).format(version=self.version, chip=self.chip, port=port, mac=self.mac, mb=self.flash_mb)
            for line in text.splitlines():
                say(line)
            return 0
        wanted = CHIP_NAMES.get(self._option(argv, "--chip"), "")
        if self._option(argv, "--chip") != "auto" and wanted != self.chip:
            say(f"A fatal error occurred: This chip is {self.chip}, not {wanted or '?'}. Wrong --chip argument?")
            return 2
        if cmd == "read-mac":
            say(f"esptool v{self.version}")
            say(f"MAC:                {self.mac}")
            say("Hard resetting via RTS pin...")
            return 0
        if cmd == "write-flash":
            return self._write(argv, cwd, say, cancel)
        say("A fatal error occurred: comando desconhecido")
        return 2

    def _write(self, argv: list[str], cwd: str | None, say: Callable[[str], None], cancel: threading.Event | None) -> int:
        rest = argv[next(i for i, a in enumerate(argv) if a.replace("_", "-") == "write-flash") + 1:]
        parts = [(rest[i], rest[i + 1]) for i in range(len(rest) - 1) if rest[i].startswith("0x")]
        say(f"esptool v{self.version}")
        say(f"Chip type:          {self.chip}")
        say(f"Changing baud rate to {self._option(argv, '--baud')}...")
        failing = self.fail_writes > 0
        if failing:
            self.fail_writes -= 1
        for offset, name in parts:
            for pct in (0.0, 25.0, 50.0, 75.0, 100.0):
                if cancel is not None and cancel.is_set():
                    return RC_CANCEL
                if self.step_s:
                    time.sleep(self.step_s)
                say(f"Writing at {offset} [{'=' * int(pct / 5):<20}] {pct:5.1f}% {name}")
                if failing and pct >= 25.0:
                    say("A fatal error occurred: Serial data stream stopped: Possible serial noise or corruption.")
                    return 2
            say(f"Wrote 1024 bytes (512 compressed) at {offset} in 0.1 seconds.")
            say("Hash of data verified.")
        say("Hard resetting via RTS pin...")
        if self.board is not None:
            fw = self.fw
            try:
                fw = str(json.loads((Path(cwd or ".") / "manifest.json").read_text(encoding="utf-8"))["fw"])
            except (OSError, ValueError, KeyError):
                pass
            self.board.flash(fw)
        return 0


# ---------------------------------------------------------------- firmware pronto de mentira
def make_fake_pronto(root: Path, fw: str = "bip-node/1.0") -> Path:
    """Escreve em `root` um `pronto/` de mentira (manifesto no formato de verdade e binários miúdos). Devolve `root`."""
    root = Path(root)
    files = {"esp32s3/bootloader.bin": "0x0", "esp32s3/partitions.bin": "0x8000", "esp32s3/boot_app0.bin": "0xe000",
             "esp32s3/firmware.bin": "0x10000", "esp8266/firmware.bin": "0x0"}
    shas: dict[str, str] = {}
    for name in files:
        data = (f"bip-node de mentira: {name} {fw}\n".encode() * (40 if name.endswith("firmware.bin") else 4))
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
        shas[name] = hashlib.sha256(data).hexdigest()

    def partes(prefix: str) -> list[dict]:
        return [{"offset": off, "arquivo": n, "sha256": shas[n]} for n, off in files.items() if n.startswith(prefix)]

    manifest = {"fw": fw, "fonte_sha256": "0" * 64, "feito_em": "2026-11-12T10:00:00", "envs": {
        "esp32s3": {"label": "ESP32‑S3", "chips": ["ESP32-S3"], "flash_min_mb": 4, "baud": 460800,
                    "args": ["--flash-mode", "dio", "--flash-freq", "80m", "--flash-size", "4MB"], "partes": partes("esp32s3/")},
        "esp8266": {"label": "ESP8266 (NodeMCU / D1 mini)", "chips": ["ESP8266"], "flash_min_mb": 4, "baud": 460800, "args": [],
                    "partes": partes("esp8266/")}}}
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return root


def fake_flasher(board: FakeNodeBoard, root: Path, *, runner: FakeRunner | None = None, comports: Callable[[], list] | None = None) -> Flasher:
    """Um `Flasher` inteiro de mentira: firmware pronto falso em `root`, esptool falso ligado à placa falsa e a USB falsa."""
    pronto = make_fake_pronto(root)
    runner = runner or FakeRunner(board, step_s=0.08)
    version = tuple(int(x) for x in runner.version.split("."))
    tools = Tools(Esptool(["esptool"], version, "de mentira"), pronto, Path(root) / "sem-fontes", "bip-node/1.0")
    return Flasher(tools, runner=runner, comports=comports or fake_comports)
