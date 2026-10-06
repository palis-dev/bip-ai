"""Voz do simulador: microfone (push-to-talk), transcrição local e fala.

No hardware final: microfone USB/I2S + alto-falante no Pi. Aqui: microfone e alto-falante do Mac.

- Recorder: grava do microfone (sounddevice, 16 kHz mono) e para sozinho depois de ~1 s de
  silêncio após a pessoa falar (ou no tempo máximo). Expõe o nível para o medidor da janela.
- STT: faster-whisper (CPU, int8; roda no Pi também) ou mlx-whisper (Apple Silicon, opcional).
- TTS: `say` do macOS (voz Luciana, pt-BR) hoje; Piper no Pi. A fala roda como subprocesso para a
  boca animar enquanto ele fala e para poder ser interrompida.
"""

from __future__ import annotations

import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Protocol

import numpy as np

SAMPLE_RATE = 16000


# ----------------------------------------------------------------------------- microfone
class Recorder:
    """Grava blocos de áudio; a lógica de parada por silêncio é independente do dispositivo
    (`feed` recebe blocos — do sounddevice ou de um teste)."""

    def __init__(
        self,
        *,
        sample_rate: int = SAMPLE_RATE,
        silence_s: float = 1.0,
        max_s: float = 15.0,
        min_speech_s: float = 0.3,
        device: int | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.silence_s = silence_s
        self.max_s = max_s
        self.min_speech_s = min_speech_s
        self.device = device
        self._blocks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._stream = None
        self.active = False
        self.level = 0.0  # 0..1 para o medidor
        self.noise_floor = 0.01
        self._started_at = 0.0
        self._speech_seconds = 0.0
        self._silence_seconds = 0.0
        self._spoke = False
        self._last_block_time = 0.0

    # -- ciclo de vida ------------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            self._blocks = []
        self.active = True
        self._started_at = time.time()
        self._speech_seconds = self._silence_seconds = 0.0
        self._spoke = False
        self.level = 0.0
        self._open_stream()

    def _open_stream(self) -> None:
        try:
            import sounddevice as sd
        except Exception as exc:  # noqa: BLE001 - sem PortAudio / sem microfone
            raise RuntimeError(f"microfone indisponível ({exc}); instale com pip install -e '.[voice]'") from exc

        def callback(indata, frames, time_info, status):  # noqa: ARG001
            self.feed(indata[:, 0].copy())

        self._stream = sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32",
                                      blocksize=int(self.sample_rate * 0.05), device=self.device, callback=callback)
        self._stream.start()

    def stop(self) -> np.ndarray:
        self.active = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None
        with self._lock:
            blocks, self._blocks = self._blocks, []
        self.level = 0.0
        if not blocks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(blocks).astype(np.float32)

    # -- lógica -----------------------------------------------------------------------
    def feed(self, block: np.ndarray) -> None:
        """Recebe um bloco mono float32. Atualiza nível e contadores de fala/silêncio."""
        if not self.active:
            return
        block = np.asarray(block, dtype=np.float32)
        with self._lock:
            self._blocks.append(block)
        rms = float(np.sqrt(np.mean(block * block))) if block.size else 0.0
        dur = block.size / self.sample_rate
        threshold = max(0.012, self.noise_floor * 3.0)
        self.level = float(min(1.0, rms / 0.15))
        if rms >= threshold:
            self._speech_seconds += dur
            self._silence_seconds = 0.0
            if self._speech_seconds >= self.min_speech_s:
                self._spoke = True
        else:
            self._silence_seconds += dur
            # piso de ruído adaptativo: só aprende com blocos quietos, antes de a pessoa falar
            if not self._spoke and rms > 0:
                self.noise_floor = min(self.noise_floor * 0.9 + rms * 0.1, 0.03)

    @property
    def should_stop(self) -> bool:
        """Parou de falar há `silence_s` (depois de ter falado) ou estourou o tempo máximo."""
        if not self.active:
            return False
        elapsed = time.time() - self._started_at
        if elapsed >= self.max_s:
            return True
        return self._spoke and self._silence_seconds >= self.silence_s

    @property
    def spoke(self) -> bool:
        return self._spoke


# ----------------------------------------------------------------------------- STT
class STT(Protocol):
    name: str

    def transcribe(self, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str: ...


class FasterWhisperSTT:
    """faster-whisper (CTranslate2). `small` é bom para pt-BR; `base` no Pi; `large-v3-turbo` se sobrar CPU."""

    def __init__(self, model: str = "small", language: str = "pt", device: str = "cpu", compute_type: str = "int8") -> None:
        self.model_name, self.language, self.device, self.compute_type = model, language, device, compute_type
        self.name = f"faster-whisper:{model}"
        self._model = None
        self._lock = threading.Lock()

    def load(self) -> None:
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(self.model_name, device=self.device, compute_type=self.compute_type)

    def transcribe(self, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str:
        if audio.size < sample_rate * 0.3:
            return ""
        with self._lock:
            self.load()
            segments, _ = self._model.transcribe(  # type: ignore[union-attr]
                audio.astype(np.float32), language=self.language, beam_size=1, vad_filter=True,
                condition_on_previous_text=False,
            )
            return " ".join(s.text.strip() for s in segments).strip()


class MlxWhisperSTT:
    """mlx-whisper (Apple Silicon). pip install mlx-whisper. Repo padrão: whisper-small em MLX."""

    def __init__(self, repo: str = "mlx-community/whisper-small-mlx", language: str = "pt") -> None:
        self.repo, self.language = repo, language
        self.name = f"mlx-whisper:{repo.rsplit('/', 1)[-1]}"

    def transcribe(self, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str:
        if audio.size < sample_rate * 0.3:
            return ""
        import mlx_whisper

        out = mlx_whisper.transcribe(audio.astype(np.float32), path_or_hf_repo=self.repo, language=self.language)
        return str(out.get("text", "")).strip()


class NullSTT:
    name = "sem-stt"

    def transcribe(self, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str:
        return ""


# ----------------------------------------------------------------------------- TTS
class Speech:
    """Uma fala em andamento (subprocesso). `alive()` para animar a boca; `stop()` interrompe."""

    def __init__(self, proc: subprocess.Popen | None, text: str, cleanup: list[str] | None = None) -> None:
        self.proc = proc
        self.text = text
        self.started = time.time()
        self._cleanup = cleanup or []

    def alive(self) -> bool:
        if self.proc is None:
            return False
        if self.proc.poll() is None:
            return True
        self._clean()
        return False

    def wait(self, timeout: float | None = None) -> None:
        if self.proc is not None:
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                pass
        self._clean()

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
        self._clean()

    def _clean(self) -> None:
        for p in self._cleanup:
            try:
                Path(p).unlink(missing_ok=True)
            except OSError:
                pass
        self._cleanup = []


class TTS(Protocol):
    name: str

    def speak(self, text: str) -> Speech: ...


def _clean_for_speech(text: str) -> str:
    # tira marcadores que o modelo possa ter deixado e emojis comuns
    for junk in ("[[AJUDA]]", "*", "`", "#"):
        text = text.replace(junk, "")
    return " ".join(text.split()).lstrip("-—– ")  # `say` trataria um "-" inicial como opção


class MacSayTTS:
    """`say` do macOS. Voz pt-BR: Luciana (baixe em Ajustes > Acessibilidade > Conteúdo Falado > Vozes)."""

    def __init__(self, voice: str | None = "Luciana", rate: int = 185) -> None:
        self.voice = voice
        self.rate = rate
        self.name = f"say:{voice or 'padrão'}"
        if shutil.which("say") is None:
            raise RuntimeError("`say` não encontrado (TTS do macOS)")
        if voice and not self.has_voice(voice):
            self.voice = None
            self.name = "say:padrão (Luciana não instalada)"

    @staticmethod
    def has_voice(voice: str) -> bool:
        try:
            out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            return False
        return any(line.split()[0].lower() == voice.lower() for line in out.splitlines() if line.strip())

    @staticmethod
    def pt_br_voices() -> list[str]:
        try:
            out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            return []
        return [line.split()[0] for line in out.splitlines() if "pt_BR" in line]

    def speak(self, text: str) -> Speech:
        text = _clean_for_speech(text)
        if not text:
            return Speech(None, text)
        cmd = ["say", "-r", str(self.rate)]
        if self.voice:
            cmd += ["-v", self.voice]
        cmd.append(text)
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return Speech(proc, text)


class PiperTTS:
    """Piper (Raspberry Pi / Linux): `piper --model voz.onnx --output_file f.wav` e depois `aplay`.
    Voz pt-BR recomendada: pt_BR-faber-medium (https://github.com/rhasspy/piper/blob/master/VOICES.md)."""

    def __init__(self, model: str | Path, piper_bin: str = "piper", player: str | None = None) -> None:
        self.model = str(model)
        self.piper_bin = piper_bin
        self.player = player or ("afplay" if sys.platform == "darwin" else "aplay")
        self.name = f"piper:{Path(self.model).stem}"
        if shutil.which(piper_bin) is None:
            raise RuntimeError("piper não encontrado (pip install piper-tts)")
        if not Path(self.model).exists():
            raise FileNotFoundError(f"voz do Piper não encontrada em {self.model}")

    def prepare(self, text: str) -> str | None:
        """Sintetiza o áudio (lento: ~1 s) fora da thread principal; `speak(text, prepared=wav)` só toca."""
        text = _clean_for_speech(text)
        if not text:
            return None
        wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
        subprocess.run([self.piper_bin, "--model", self.model, "--output_file", wav], input=text.encode("utf-8"),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=120)
        return wav

    def speak(self, text: str, prepared: str | None = None) -> Speech:
        text = _clean_for_speech(text)
        if not text:
            return Speech(None, text)
        wav = prepared if prepared and Path(prepared).exists() else self.prepare(text)
        if not wav:
            return Speech(None, text)
        proc = subprocess.Popen([self.player, wav], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return Speech(proc, text, cleanup=[wav])


class NullTTS:
    name = "sem-tts"

    def speak(self, text: str) -> Speech:
        return Speech(None, text)


# ----------------------------------------------------------------------------- fábricas
def build_stt(backend: str, model: str, language: str) -> tuple[STT, str]:
    if backend == "none":
        return NullSTT(), "transcrição desligada"
    if backend == "mlx":
        try:
            import mlx_whisper  # noqa: F401
        except ImportError:
            return NullSTT(), "mlx-whisper não instalado (pip install mlx-whisper) — transcrição desligada"
        return MlxWhisperSTT(model if "/" in model else f"mlx-community/whisper-{model}-mlx", language), f"stt: mlx-whisper {model}"
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return NullSTT(), "faster-whisper não instalado (pip install -e '.[voice]') — transcrição desligada"
    return FasterWhisperSTT(model, language), f"stt: faster-whisper {model}"


def build_tts(backend: str, voice: str | None, rate: int, piper_model: Path) -> tuple[TTS, str]:
    if backend == "none":
        return NullTTS(), "fala desligada"
    if backend == "piper":
        try:
            tts = PiperTTS(piper_model)
            return tts, f"tts: {tts.name}"
        except (RuntimeError, FileNotFoundError) as exc:
            return NullTTS(), f"{exc} — fala desligada"
    if sys.platform != "darwin":
        return NullTTS(), "tts `say` só existe no macOS; use ROBO_TTS_BACKEND=piper no Pi — fala desligada"
    try:
        tts = MacSayTTS(voice, rate)
    except RuntimeError as exc:
        return NullTTS(), f"{exc} — fala desligada"
    msg = f"tts: {tts.name}"
    if tts.voice is None and voice:
        msg += " (instale a voz Luciana em Ajustes > Acessibilidade > Conteúdo Falado > Vozes do Sistema > Gerenciar)"
    return tts, msg


def microphone_available() -> tuple[bool, str]:
    try:
        import sounddevice as sd

        dev = sd.query_devices(kind="input")
        return True, f"mic: {dev['name']}"
    except Exception as exc:  # noqa: BLE001
        return False, f"microfone indisponível ({str(exc).splitlines()[0][:80]})"
