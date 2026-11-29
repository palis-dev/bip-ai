"""A voz do Bip na placa: o caminho do ouvido (`ear.py`) ao contrário. Quando o Bip fala, a frase é sintetizada aqui no
notebook e vai pelo Wi‑Fi para o alto-falante I2S da Heltec (um MAX98357A; `BipVoice` no firmware).

A fala sai em pacotes UDP de 32 ms (`BIPV` + token + fala + sequência + flags + kHz + amostras int16 + assinatura) para a
porta `PORT` da placa, no ritmo em que toca: a placa só tem ~190 ms de fila. Cada pacote leva 8 bytes do HMAC dele com a
chave do token do ouvido (`voice_key`) — ninguém da rede fala pela placa — e o número da fala só cresce: uma fala gravada
da rede não toca de novo. O fim vai três vezes (é UDP).

A voz é a do notebook: o `say` do macOS (a mesma Luciana do Bip) ou o Piper, direto para a memória, sem tocar aqui.
"""

from __future__ import annotations

import hashlib
import hmac
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

HEAD = struct.Struct("<4sIIHBB")  # magic, token, fala, sequência, flags, kHz
MAC_BYTES = 8
MAGIC = b"BIPV"
F_START, F_END = 1, 2
F_PINS = 8  # o teste dos fios: a placa segura os três pinos do alto-falante em 3,3 V por 30 s
STAT = struct.Struct("<4sIHHHHHBB")  # o que a placa conta de volta: fala, tocados, sem token, assinatura, velhos, I2S…
STAT_MAGIC = b"BIPS"
I2S_STATE = {0: "nunca abriu", 1: "ok", 2: "a instalação falhou", 3: "os pinos falharam"}
PORT = 8769  # BIP_VOICE_PORT no firmware
RATE = 16000
BLOCK = 512  # amostras por pacote (32 ms): cabe num pacote sem fragmentar
BURST = 4  # os primeiros pacotes vão de uma vez (a folga da fila da placa); o resto, no ritmo da fala
MAX_SECONDS = 40.0
LEAD_S, TAIL_S = 0.06, 0.12  # silêncio antes e depois: o amplificador acorda e não corta a primeira sílaba
PEAK = 0.9  # a fala é normalizada para esse pico antes do volume

Synth = Callable[[str], "tuple[np.ndarray, int] | None"]


def voice_key(secret: str, token: int) -> bytes:
    """A chave da voz de um token: HMAC-SHA256 de "voz <token>" com o segredo do firmware (a do microfone é outra)."""
    return hmac.new(secret.encode(), f"voz {token:08x}".encode(), hashlib.sha256).digest()


def _read_wav(path: str) -> tuple[np.ndarray, int] | None:
    try:
        with wave.open(path, "rb") as w:
            if w.getsampwidth() != 2:
                return None
            data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
            if w.getnchannels() > 1:
                data = data.reshape(-1, w.getnchannels()).mean(axis=1).astype(np.int16)
            return data, w.getframerate()
    except (OSError, wave.Error, EOFError, ValueError):
        return None


def synth_say(text: str, voice: str | None, rate: int) -> tuple[np.ndarray, int] | None:
    """O `say` do macOS, para um arquivo (não toca no notebook)."""
    with tempfile.TemporaryDirectory(prefix="bip-voz-") as d:
        out = str(Path(d) / "fala.wav")
        cmd = ["say", "-r", str(rate), "-o", out, f"--data-format=LEI16@{RATE}"]
        if voice:
            cmd += ["-v", voice]
        try:
            subprocess.run([*cmd, text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return _read_wav(out)


def synth_piper(text: str, model: str, piper_bin: str = "piper") -> tuple[np.ndarray, int] | None:
    with tempfile.TemporaryDirectory(prefix="bip-voz-") as d:
        out = str(Path(d) / "fala.wav")
        try:
            subprocess.run([piper_bin, "--model", model, "--output_file", out], input=text.encode("utf-8"),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return _read_wav(out)


def build_synth(settings: Any) -> tuple[Synth | None, str]:
    """Quem sintetiza a voz para a placa, pela configuração da voz do Bip — mesmo no modo casa, em que o notebook não
    fala (quem fala lá são os aparelhos): o `say` e o Piper continuam aqui."""
    backend = str(getattr(settings, "tts_backend", "say") or "say")
    model = Path(str(getattr(settings, "piper_model", "") or ""))
    if backend == "piper" and shutil.which("piper") and model.is_file():
        return (lambda text: synth_piper(text, str(model))), f"piper:{model.stem}"
    if sys.platform == "darwin" and shutil.which("say"):
        voice = getattr(settings, "tts_voice", "Luciana") or None
        if voice:
            from brain.sim.voice import MacSayTTS

            if not MacSayTTS.has_voice(voice):
                voice = None
        rate = int(getattr(settings, "tts_rate", 185) or 185)
        return (lambda text: synth_say(text, voice, rate)), f"say:{voice or 'padrão'}"
    if shutil.which("piper") and model.is_file():
        return (lambda text: synth_piper(text, str(model))), f"piper:{model.stem}"
    return None, "sem voz no notebook (o `say` do macOS ou o Piper)"


def prepare(audio: np.ndarray, rate: int, volume: float = 0.8) -> np.ndarray:
    """A fala pronta para a placa: 16 kHz, int16, no volume pedido, com um respiro de silêncio antes e depois."""
    x = np.asarray(audio, dtype=np.float32)
    if x.size and rate != RATE:
        n = max(1, int(round(x.size * RATE / rate)))
        x = np.interp(np.linspace(0.0, x.size - 1, n), np.arange(x.size), x).astype(np.float32)
    x = x[: int(MAX_SECONDS * RATE)]
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > 0:
        x = x * (32767.0 * PEAK * max(0.0, min(1.0, volume)) / peak)
    pcm = np.clip(x, -32768, 32767).astype("<i2")
    return np.concatenate([np.zeros(int(LEAD_S * RATE), "<i2"), pcm, np.zeros(int(TAIL_S * RATE), "<i2")])


TONE = "♪"  # uma "fala" que começa assim é um tom de teste: "♪300 20" = 300 Hz por 20 s


def tone(text: str) -> tuple[np.ndarray, int] | None:
    """O tom de teste do alto-falante: contínuo, dá para medir em tensão alternada nos bornes do amplificador (uma
    fala não dá leitura estável). None se `text` não pede um tom."""
    if not text.startswith(TONE):
        return None
    try:
        hz, _, secs = text[len(TONE):].strip().partition(" ")
        hz, secs = min(4000.0, max(50.0, float(hz or 300))), min(MAX_SECONDS, max(0.5, float(secs or 10)))
    except ValueError:
        return None
    t = np.arange(int(secs * RATE), dtype=np.float32) / RATE
    return np.sin(2 * np.pi * hz * t).astype(np.float32), RATE


def packets(pcm: np.ndarray, token: int, stream: int, key: bytes) -> tuple[list[bytes], bytes]:
    """Os pacotes de uma fala, na ordem, e o pacote de fim (que vai três vezes)."""

    def seal(head: bytes, body: bytes = b"") -> bytes:
        return head + body + hmac.new(key, head + body, hashlib.sha256).digest()[:MAC_BYTES]

    out: list[bytes] = []
    data = np.asarray(pcm, dtype="<i2")
    for seq, at in enumerate(range(0, len(data), BLOCK)):
        out.append(seal(HEAD.pack(MAGIC, token, stream, seq, F_START if seq == 0 else 0, RATE // 1000), data[at:at + BLOCK].tobytes()))
    return out, seal(HEAD.pack(MAGIC, token, stream, len(out), F_END, RATE // 1000))


class BoardVoice:
    """Fala pelo alto-falante da placa. `say()` não espera: uma thread sintetiza e manda no ritmo da fala; uma fala nova
    interrompe a que está saindo."""

    def __init__(self, secret: str, synth: Synth | None, *, name: str = "", port: int = PORT,
                 send: Callable[[bytes, tuple], Any] | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Any] = time.sleep, start: bool = True) -> None:
        self.secret = (secret or "").strip()
        self.synth = synth
        self.name = name
        self.port = port
        self.clock = clock
        self.sleep = sleep
        self._sock: socket.socket | None = None
        self._send = send or self._udp
        self._job: tuple[str, str, int, float] | None = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._stream = 0
        self.said = 0
        self.last_at = 0.0
        self.last_s = 0.0
        self.last_error = "" if synth is not None else (name or "sem voz no notebook")
        self.board: dict | None = None  # o último diagnóstico que a placa mandou (contadores desde que ela ligou)
        self._thread: threading.Thread | None = None
        if start:
            self._thread = threading.Thread(target=self._run, name="malha-voz", daemon=True)
            self._thread.start()

    @property
    def ready(self) -> bool:
        return bool(self.secret) and self.synth is not None

    def _udp(self, data: bytes, addr: tuple) -> None:
        if self._sock is None:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.sendto(data, addr)

    def feed(self, data: bytes) -> None:
        """Um diagnóstico que a placa mandou de volta (os testes também chamam)."""
        if len(data) < STAT.size or data[:4] != STAT_MAGIC:
            return
        _, stream, played, no_token, bad_mac, stale, i2s_fail, i2s, listening = STAT.unpack_from(data)
        self.board = {"stream": stream, "played": played, "no_token": no_token, "bad_mac": bad_mac, "stale": stale,
                      "i2s_fail": i2s_fail, "i2s": I2S_STATE.get(i2s, str(i2s)), "listening": bool(listening), "at": time.time()}

    def _collect(self, wait_s: float) -> None:
        """Lê o que a placa respondeu (só com o socket de verdade)."""
        sock = self._sock
        if sock is None:
            return
        end = time.monotonic() + wait_s
        try:
            while (left := end - time.monotonic()) > 0:
                sock.settimeout(left)
                self.feed(sock.recvfrom(256)[0])
        except OSError:
            pass
        finally:
            try:
                sock.settimeout(None)
            except OSError:
                pass

    def verdict(self, before: dict | None) -> str:
        """O que deu errado na placa com a última fala, comparando o diagnóstico de antes e o de depois. "" = tocou."""
        now = self.board
        if now is None or (before is not None and now["at"] == before["at"]):
            return "a placa não respondeu (firmware sem alto-falante, ou a voz não chega nela pelo Wi‑Fi)"
        b = before or {}
        if now["played"] != b.get("played", 0) and now["i2s"] == "ok":
            return ""
        if now["listening"]:
            return "a placa estava ouvindo (botão segurado) e não tocou"
        if now["i2s"] not in ("ok", "nunca abriu"):
            return f"o I2S do alto-falante não abriu na placa ({now['i2s']})"
        if now["bad_mac"] != b.get("bad_mac", 0) or now["no_token"] != b.get("no_token", 0):
            return "a placa recusou a voz: a chave não bateu (o token do ouvido ainda não chegou nela?)"
        return "a placa recebeu a voz mas não tocou nenhum pacote"

    def say(self, text: str, ip: str, token: int, volume: float = 0.8) -> bool:
        """Põe a fala na fila (a última pedida ganha). False se não há como falar: sem segredo, sem voz, sem endereço."""
        text = " ".join(str(text or "").split())
        if not (self.ready and text and ip and token):
            return False
        with self._lock:
            self._job = (text, ip, int(token) & 0xFFFFFFFF, float(volume))
        self._wake.set()
        return True

    def pin_test(self, ip: str, token: int, only: int = 0) -> bool:
        """Pede à placa o teste dos fios do alto-falante: BCLK, LRC e DIN em 3,3 V parados por 30 s (fora disso, 0 V) —
        dá para medir com um multímetro, que não lê os sinais de uma fala. Com `only` (1 BCLK, 2 LRC, 3 DIN) só esse pino
        sobe e os outros dois ficam em 0 V: acha dois fios trocados entre si."""
        if not (self.secret and ip and token):
            return False
        self.shut_up()
        token = int(token) & 0xFFFFFFFF
        self._stream = max(self._stream + 1, int(time.time())) & 0xFFFFFFFF
        key = voice_key(self.secret, token)
        head = HEAD.pack(MAGIC, token, self._stream, 0, F_PINS, only if only in (1, 2, 3) else RATE // 1000)
        pkt = head + hmac.new(key, head, hashlib.sha256).digest()[:MAC_BYTES]
        try:
            for _ in range(3):  # é UDP; as cópias a placa descarta
                self._send(pkt, (ip, self.port))
                self.sleep(0.05)
        except OSError as exc:
            self.last_error = f"não consegui mandar o teste para {ip}: {exc}"
            return False
        return True

    def shut_up(self) -> None:
        """Para a fala que está saindo (e a que esperava)."""
        with self._lock:
            self._job = None
        self._wake.set()

    def _pending(self) -> bool:
        return self._wake.is_set() or self._stop.is_set()

    def speak_now(self, text: str, ip: str, token: int, volume: float = 0.8) -> bool:
        """Sintetiza e manda uma fala, esperando até o fim (a thread chama; os testes também). False se foi
        interrompida ou não saiu."""
        try:
            got = tone(text) or (self.synth(text) if self.synth is not None else None)
        except Exception as exc:  # noqa: BLE001 - uma síntese que deu errado não derruba a voz
            self.last_error = f"{type(exc).__name__}: {str(exc)[:120]}"
            return False
        if got is None or not len(got[0]):
            self.last_error = "a síntese da voz não devolveu áudio"
            return False
        pcm = prepare(got[0], got[1], volume)
        self._stream = max(self._stream + 1, int(time.time())) & 0xFFFFFFFF  # só cresce, mesmo depois de reiniciar o Bip
        pkts, end = packets(pcm, token, self._stream, voice_key(self.secret, token))
        addr = (ip, self.port)
        whole = True
        before = self.board
        try:
            t0 = self.clock()
            for i, pkt in enumerate(pkts):
                due = t0 + max(0, i - BURST) * BLOCK / RATE
                while (wait := due - self.clock()) > 0:
                    if self._pending():
                        break
                    self.sleep(min(wait, 0.02))
                if self._pending():  # outra fala chegou, ou mandaram calar: esta para aqui
                    whole = False
                    break
                self._send(pkt, addr)
            for _ in range(3):
                self._send(end, addr)
                self.sleep(0.02)
        except OSError as exc:
            self.last_error = f"não consegui mandar a voz para {ip}: {exc}"
            return False
        self._collect(1.5)  # o fim manda a placa contar o que tocou (ela ainda esvazia a fila do I2S antes de responder)
        self.said += 1
        self.last_at = time.time()
        self.last_s = len(pcm) / RATE
        self.last_error = self.verdict(before) if self._sock is not None else ""
        return whole

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(1.0)
            self._wake.clear()
            with self._lock:
                job, self._job = self._job, None
            if job is not None and not self._stop.is_set():
                self.speak_now(*job)

    def status(self) -> dict:
        return {"port": self.port, "ready": self.ready, "voice": self.name, "said": self.said, "last_at": self.last_at or None,
                "last_s": round(self.last_s, 1), "last_error": self.last_error, "board": self.board}

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
