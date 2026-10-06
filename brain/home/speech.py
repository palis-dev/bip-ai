"""Voz local para os aparelhos (sem OpenAI): o notebook transcreve (Whisper) e sintetiza (say do macOS / Piper) e o
aparelho só grava e toca. Se nada disso estiver instalado, o app usa o reconhecimento e a voz do próprio navegador.
"""

from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from collections import OrderedDict
from pathlib import Path

import numpy as np

from brain.sim.voice import NullSTT, _clean_for_speech, build_stt

STT_RATE = 16000


def decode_wav(data: bytes) -> tuple[np.ndarray, int]:
    """WAV PCM16/float32 mono ou estéreo → float32 mono, taxa original."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            ch, width, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(n)
    except (wave.Error, EOFError) as exc:
        raise ValueError(f"WAV inválido: {exc}") from exc
    if width == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    elif width == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"WAV com {width * 8} bits não suportado")
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, rate


def resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or x.size == 0:
        return x
    n = int(round(x.size * dst / src))
    return np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x).astype(np.float32)


class ServerSpeech:
    def __init__(self, settings, *, stt=None) -> None:
        self.s = settings
        self._stt = stt
        self._stt_msg = ""
        self._stt_lock = threading.Lock()
        self._tts_cache: OrderedDict[str, bytes] = OrderedDict()
        self._tts_lock = threading.Lock()
        self.tts_backend = self._detect_tts()

    # ------------------------------------------------------------------ ouvir
    def stt(self):
        with self._stt_lock:
            if self._stt is None:
                self._stt, self._stt_msg = build_stt(self.s.stt_backend, self.s.stt_model, self.s.stt_language)
            return self._stt

    @property
    def stt_available(self) -> bool:
        return not isinstance(self.stt(), NullSTT)

    def warm_up(self) -> None:
        """Carrega o Whisper em fundo (a primeira fala não espera o modelo carregar)."""
        def run() -> None:
            stt = self.stt()
            load = getattr(stt, "load", None)
            if load is not None:
                try:
                    load()
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=run, name="whisper-carregando", daemon=True).start()

    @staticmethod
    def decode(data: bytes) -> np.ndarray:
        """WAV do aparelho → float32 mono a 16 kHz (o que o Whisper e o reconhecimento de voz esperam)."""
        audio, rate = decode_wav(data)
        return resample(audio, rate, STT_RATE)

    def transcribe(self, audio: np.ndarray) -> str:
        if audio.size < STT_RATE * 0.3:
            return ""
        return self.stt().transcribe(audio, STT_RATE)

    def transcribe_wav(self, data: bytes) -> str:
        return self.transcribe(self.decode(data))

    # ------------------------------------------------------------------ falar
    def _detect_tts(self) -> str | None:
        backend = self.s.tts_backend
        if backend == "none":
            return None
        if backend == "piper":
            return "piper" if shutil.which("piper") and Path(self.s.piper_model).exists() else None
        return "say" if sys.platform == "darwin" and shutil.which("say") else None

    @property
    def tts_available(self) -> bool:
        return self.tts_backend is not None

    def tts_wav(self, text: str, *, voice: str | None = None, rate: int | None = None) -> bytes | None:
        text = _clean_for_speech(text)[:1200]
        if not text or self.tts_backend is None:
            return None
        key = hashlib.sha1(f"{self.tts_backend}|{voice}|{rate}|{text}".encode()).hexdigest()
        with self._tts_lock:
            if key in self._tts_cache:
                self._tts_cache.move_to_end(key)
                return self._tts_cache[key]
        with tempfile.TemporaryDirectory(prefix="bip-tts-") as tmp:
            out = Path(tmp) / "fala.wav"
            try:
                if self.tts_backend == "say":
                    cmd = ["say", "-r", str(rate or self.s.tts_rate), "-o", str(out), "--data-format=LEI16@22050"]
                    v = voice or self.s.tts_voice
                    if v:
                        cmd += ["-v", v]
                    subprocess.run([*cmd, text], check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    subprocess.run(["piper", "--model", str(self.s.piper_model), "--output_file", str(out)], input=text.encode("utf-8"),
                                   check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                data = out.read_bytes()
            except (OSError, subprocess.SubprocessError):
                if self.tts_backend == "say" and voice:  # voz escolhida não instalada: tenta a padrão
                    return self.tts_wav(text, voice=None, rate=rate)
                return None
        with self._tts_lock:
            self._tts_cache[key] = data
            while len(self._tts_cache) > 40:
                self._tts_cache.popitem(last=False)
        return data
