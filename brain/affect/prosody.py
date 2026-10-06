"""Prosódia: o que a voz diz além das palavras.

Extrai de um trecho de áudio (mono, float32) medidas simples e robustas, sem modelo treinado — rodam
no Pi em milissegundos:

  volume (dBFS) e dinâmica, tom (f0 por autocorrelação) e sua variação, velocidade de fala (picos de
  energia ≈ sílabas/s), pausas, "ofegância" (rajadas ruidosas sem tom) e aspereza (energia aguda).

As medidas absolutas dependem do microfone e da pessoa; por isso `Baseline` aprende o normal de cada
falante (EMA) e a fusão trabalha com os desvios ("+9 dB acima do normal", "tom 4 semitons mais alto").
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import numpy as np

FRAME_MS = 25
HOP_MS = 10
F0_MIN, F0_MAX = 70.0, 420.0
WORK_SR = 16000


@dataclass
class ProsodyFeatures:
    duration_s: float
    speech_s: float  # tempo com fala (sem pausas)
    loudness_db: float  # RMS médio dos quadros com fala (dBFS)
    peak_db: float  # quadro mais alto
    dynamic_db: float  # variação de volume entre quadros com fala (p90 - p10)
    pitch_hz: float | None  # f0 mediana dos quadros vozeados
    pitch_range_st: float  # amplitude do tom em semitons (p90 - p10)
    voiced_ratio: float  # fração dos quadros de fala com tom claro
    speech_rate: float  # picos de energia por segundo de fala (≈ sílabas/s)
    pause_ratio: float  # fração de silêncio dentro do trecho falado
    breathiness: float  # rajadas ruidosas sem tom, por segundo (ofegante)
    harshness: float  # energia acima de 1,5 kHz / total (voz tensa)

    def to_dict(self) -> dict:
        return {k: (None if v is None else round(float(v), 3)) for k, v in asdict(self).items()}


def _resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or x.size == 0:
        return x.astype(np.float32, copy=False)
    n_out = int(round(x.size * dst / src))
    xp = np.linspace(0.0, 1.0, num=x.size, endpoint=False)
    xq = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(xq, xp, x).astype(np.float32)


def _frames(x: np.ndarray, sr: int) -> np.ndarray:
    n = int(sr * FRAME_MS / 1000)
    h = int(sr * HOP_MS / 1000)
    if x.size < n:
        return np.empty((0, n), dtype=np.float32)
    count = 1 + (x.size - n) // h
    idx = np.arange(n)[None, :] + h * np.arange(count)[:, None]
    return x[idx]


def _db(rms: np.ndarray) -> np.ndarray:
    return 20.0 * np.log10(np.maximum(rms, 1e-6))


def _f0_batch(frames: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray]:
    """f0 (Hz) e confiança (pico da autocorrelação normalizada) por quadro."""
    if frames.shape[0] == 0:
        return np.zeros(0), np.zeros(0)
    n = frames.shape[1]
    fr = frames - frames.mean(axis=1, keepdims=True)
    win = np.hanning(n).astype(np.float32)
    spec = np.fft.rfft(fr * win, 2 * n, axis=1)
    ac = np.fft.irfft(spec * np.conj(spec), axis=1)[:, :n]
    ac = ac / (ac[:, :1] + 1e-12)
    lo = max(2, int(sr / F0_MAX))
    hi = min(n - 2, int(sr / F0_MIN))
    if hi <= lo:
        return np.zeros(frames.shape[0]), np.zeros(frames.shape[0])
    seg = ac[:, lo:hi]
    k = np.argmax(seg, axis=1) + lo
    rows = np.arange(frames.shape[0])
    conf = ac[rows, k]
    a, b, c = ac[rows, k - 1], ac[rows, k], ac[rows, k + 1]
    denom = a - 2 * b + c
    shift = np.where(np.abs(denom) > 1e-9, 0.5 * (a - c) / np.where(np.abs(denom) > 1e-9, denom, 1.0), 0.0)
    kf = k + np.clip(shift, -1.0, 1.0)
    f0 = sr / np.maximum(kf, 1.0)
    return f0, conf


def _peaks(env: np.ndarray, threshold: float, min_dist: int) -> int:
    count, last = 0, -min_dist
    for i in range(1, env.size - 1):
        if env[i] >= threshold and env[i] >= env[i - 1] and env[i] > env[i + 1] and i - last >= min_dist:
            count += 1
            last = i
    return count


def analyze_prosody(audio: np.ndarray, sr: int) -> ProsodyFeatures | None:
    """Mede a prosódia de um trecho. Retorna None se o trecho for curto ou não tiver fala."""
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    if x.size < sr * 0.25:
        return None
    if sr != WORK_SR:
        x = _resample(x, sr, WORK_SR)
        sr = WORK_SR
    x = x - float(np.mean(x))
    frames = _frames(x, sr)
    if frames.shape[0] < 5:
        return None
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    db = _db(rms)
    floor = float(np.percentile(db, 10))
    speech_thr = max(floor + 10.0, -55.0)
    speech = db > speech_thr
    n_speech = int(speech.sum())
    hop_s = HOP_MS / 1000.0
    duration = x.size / sr
    if n_speech < 8:
        return None
    first, last = int(np.argmax(speech)), int(len(speech) - np.argmax(speech[::-1]) - 1)
    span = speech[first : last + 1]
    pause_ratio = float(1.0 - span.mean()) if span.size else 0.0

    f0, conf = _f0_batch(frames, sr)
    voiced = speech & (conf > 0.55) & (f0 >= F0_MIN) & (f0 <= F0_MAX)
    pitch_hz: float | None = None
    pitch_range = 0.0
    if voiced.sum() >= 3:
        vf = f0[voiced]
        pitch_hz = float(np.median(vf))
        st = 12.0 * np.log2(vf / max(pitch_hz, 1e-6))
        pitch_range = float(np.percentile(st, 90) - np.percentile(st, 10))

    # velocidade: picos do envelope suavizado dentro da fala
    env = np.convolve(rms, np.ones(5) / 5.0, mode="same")
    thr = float(np.mean(env[speech]))
    speech_s = n_speech * hop_s
    rate = _peaks(env, thr, min_dist=10) / max(speech_s, 0.3)

    # ofegante: rajadas (>= 3 quadros) com energia mas sem tom, ruidosas (muitos cruzamentos por zero)
    zcr = np.mean(np.abs(np.diff(np.sign(frames), axis=1)) > 0, axis=1)
    noisy = speech & (conf <= 0.45) & (zcr > 0.12)
    bursts, run = 0, 0
    for flag in noisy:
        run = run + 1 if flag else 0
        if run == 3:
            bursts += 1
    breathiness = bursts / max(duration, 0.5)

    # aspereza: proporção de energia acima de 1,5 kHz nos quadros de fala
    sp = np.abs(np.fft.rfft(frames[speech] * np.hanning(frames.shape[1]), axis=1)) ** 2
    freqs = np.fft.rfftfreq(frames.shape[1], 1.0 / sr)
    total = sp.sum(axis=1) + 1e-12
    harsh = float(np.mean(sp[:, freqs >= 1500.0].sum(axis=1) / total))

    sdb = db[speech]
    return ProsodyFeatures(
        duration_s=round(duration, 2), speech_s=round(speech_s, 2), loudness_db=float(np.mean(sdb)), peak_db=float(np.max(sdb)),
        dynamic_db=float(np.percentile(sdb, 90) - np.percentile(sdb, 10)), pitch_hz=pitch_hz, pitch_range_st=pitch_range,
        voiced_ratio=float(voiced.sum() / n_speech), speech_rate=float(rate), pause_ratio=pause_ratio,
        breathiness=float(breathiness), harshness=harsh,
    )


@dataclass
class Baseline:
    """O 'normal' de um falante: média móvel exponencial das medidas, para falar em desvios."""

    loudness_db: float | None = None
    pitch_hz: float | None = None
    speech_rate: float | None = None
    samples: int = 0
    alpha: float = 0.2

    def update(self, f: ProsodyFeatures) -> None:
        def ema(old: float | None, new: float) -> float:
            return new if old is None else (1 - self.alpha) * old + self.alpha * new

        self.loudness_db = ema(self.loudness_db, f.loudness_db)
        if f.pitch_hz:
            self.pitch_hz = ema(self.pitch_hz, f.pitch_hz)
        if f.speech_rate > 0:
            self.speech_rate = ema(self.speech_rate, f.speech_rate)
        self.samples += 1

    def deltas(self, f: ProsodyFeatures) -> dict[str, float]:
        """Desvios em relação ao normal (0 quando ainda não há referência)."""
        out = {"loud_db": 0.0, "pitch_st": 0.0, "rate_ratio": 1.0}
        if self.loudness_db is not None:
            out["loud_db"] = f.loudness_db - self.loudness_db
        if self.pitch_hz and f.pitch_hz:
            out["pitch_st"] = 12.0 * math.log2(f.pitch_hz / self.pitch_hz)
        if self.speech_rate and f.speech_rate > 0:
            out["rate_ratio"] = f.speech_rate / self.speech_rate
        return out

    def to_dict(self) -> dict:
        return {k: (None if v is None else round(float(v), 2)) for k, v in asdict(self).items() if k != "alpha"}


@dataclass
class ProsodyAccumulator:
    """Junta blocos de áudio de um turno de fala (ex.: enquanto o espaço está apertado)."""

    sample_rate: int
    max_s: float = 20.0
    _chunks: list[np.ndarray] = field(default_factory=list)
    _n: int = 0

    def feed(self, block: np.ndarray) -> None:
        if self._n >= self.sample_rate * self.max_s:
            return
        b = np.asarray(block, dtype=np.float32).reshape(-1)
        self._chunks.append(b)
        self._n += b.size

    @property
    def seconds(self) -> float:
        return self._n / self.sample_rate

    def finish(self) -> np.ndarray:
        audio = np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.float32)
        self._chunks, self._n = [], 0
        return audio
