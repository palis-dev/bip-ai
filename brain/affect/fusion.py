"""Fusão das pistas (voz, texto, imagem) num estado afetivo com explicação e orientação.

Cada fonte produz um `Signal` (valência, ativação, pontuação por rótulo, pistas legíveis, peso). O
estado é a média ponderada dos sinais recentes com decaimento no tempo — a voz vale mais que o texto
para ativação (gritar, ofegar), o texto vale mais para a polaridade (raiva x alegria), a imagem
complementa. O resultado entra no bloco "Agora" do cérebro como descrição + orientação de resposta.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from .prosody import Baseline, ProsodyFeatures
from .text import TextAffect, analyze_text
from .vision import VisualCues

LABELS: tuple[str, ...] = ("neutro", "calmo", "feliz", "animado", "carinhoso", "surpreso", "bravo", "gritando", "ofegante",
                           "triste", "ansioso", "cansado")
HALF_LIFE_S = {"voz": 14.0, "texto": 30.0, "visao": 15.0}  # uma fala nova deve mandar; a anterior some rápido
MIN_BASELINE_SAMPLES = 3  # sem referência do falante, o tom de voz só dá pistas fracas (microfone/ganho variam demais)
BASE_WEIGHT = {"voz": 1.0, "texto": 0.9, "visao": 0.6}

_ADJ = {  # rótulo -> (masculino, feminino)
    "neutro": ("neutro", "neutra"), "calmo": ("calmo", "calma"), "feliz": ("feliz", "feliz"), "animado": ("animado", "animada"),
    "carinhoso": ("carinhoso", "carinhosa"), "surpreso": ("surpreso", "surpresa"), "bravo": ("bravo", "brava"),
    "gritando": ("gritando, muito alterado", "gritando, muito alterada"), "ofegante": ("ofegante", "ofegante"),
    "triste": ("triste", "triste"), "ansioso": ("ansioso", "ansiosa"), "cansado": ("cansado", "cansada"),
}
_GUIDANCE = {
    "gritando": "A pessoa está alterada. Não levante a voz, não brinque, não discuta: responda curto e muito calmo, reconheça o que ela sente "
                "antes de qualquer coisa e pergunte se pode ajudar.",
    "bravo": "A pessoa parece brava. Fale com calma, sem piadas e sem se justificar demais; valide o sentimento e seja prático.",
    "ofegante": "A pessoa parece ofegante ou agitada fisicamente. Pergunte se está tudo bem, fale devagar e dê espaço para ela respirar.",
    "triste": "A pessoa parece triste. Acolha com voz baixa e carinho, sem piadas; mostre que você está ali e ofereça companhia.",
    "ansioso": "A pessoa parece ansiosa. Transmita calma: frases curtas, uma coisa de cada vez, tom seguro.",
    "cansado": "A pessoa parece cansada. Seja breve e suave; não puxe assuntos longos.",
    "feliz": "A pessoa está feliz: acompanhe o clima, celebre junto e deixe a conversa fluir.",
    "animado": "A pessoa está animada: acompanhe a energia e demonstre entusiasmo (sem exagerar).",
    "carinhoso": "A pessoa está carinhosa: retribua com afeto e leveza.",
    "surpreso": "A pessoa se surpreendeu: reaja junto e explique com clareza o que for preciso.",
    "calmo": "", "neutro": "",
}
_VOICE_HINT = {
    "gritando": "voz baixa, lenta e firme, sem interjeições de alegria",
    "bravo": "voz calma e séria, ritmo pausado",
    "ofegante": "voz suave e lenta",
    "triste": "voz baixa, quente e lenta, com pausas",
    "ansioso": "voz tranquila e estável",
    "cansado": "voz suave e breve",
    "feliz": "voz alegre e leve",
    "animado": "voz animada, ritmo um pouco mais rápido",
    "carinhoso": "voz doce e próxima",
    "surpreso": "voz curiosa e viva",
}


@dataclass
class Signal:
    source: str  # voz | texto | visao
    ts: float
    valence: float
    arousal: float
    scores: dict[str, float]
    cues: list[str]
    weight: float
    speaker: str | None = None


@dataclass
class AffectState:
    label: str = "neutro"
    valence: float = 0.0
    arousal: float = 0.3
    confidence: float = 0.0
    cues: list[str] = field(default_factory=list)
    sources: dict[str, float] = field(default_factory=dict)
    scores: dict[str, float] = field(default_factory=dict)
    ts: float = 0.0
    speaker: str | None = None

    @property
    def notable(self) -> bool:
        return self.label not in ("neutro", "calmo") and self.confidence >= 0.42

    def is_fresh(self, now: float | None = None, max_age_s: float = 90.0) -> bool:
        return self.ts > 0 and ((now or time.time()) - self.ts) <= max_age_s

    def to_dict(self) -> dict:
        return {"label": self.label, "valence": round(self.valence, 3), "arousal": round(self.arousal, 3), "confidence": round(self.confidence, 3),
                "cues": list(self.cues), "sources": {k: round(v, 3) for k, v in self.sources.items()},
                "scores": {k: round(v, 3) for k, v in self.scores.items()}, "ts": self.ts, "speaker": self.speaker, "notable": self.notable}


def _add(scores: dict[str, float], label: str, value: float) -> None:
    scores[label] = min(1.0, scores.get(label, 0.0) + value)


def prosody_signal(f: ProsodyFeatures, deltas: dict[str, float], ts: float, speaker: str | None = None, *, calibrated: bool = True) -> Signal:
    """Prosódia -> sinal. Volume e tom só contam como DESVIO do normal do falante (`calibrated`): o nível absoluto depende do
    microfone e do ganho automático (um MacBook deixa qualquer fala perto de −10 dBFS), então sem referência ele não vira "grito"."""
    loud = deltas.get("loud_db", 0.0) if calibrated else 0.0
    pitch_st = deltas.get("pitch_st", 0.0) if calibrated else 0.0
    rate_ratio = deltas.get("rate_ratio", 1.0) if calibrated else 1.0
    scores: dict[str, float] = {}
    cues: list[str] = []
    if loud >= 9.0:
        _add(scores, "gritando", min(1.0, 0.55 + 0.04 * (loud - 9.0)))
        cues.append(f"fala muito alta ({loud:+.0f} dB acima do normal)")
    elif loud >= 5.0:
        _add(scores, "animado", 0.35)
        _add(scores, "bravo", 0.25 if f.harshness >= 0.3 else 0.1)
        cues.append(f"fala alta ({loud:+.0f} dB acima do normal)")
    fast = rate_ratio >= 1.3 or f.speech_rate >= 6.5
    if fast:
        strong = bool(scores) or rate_ratio >= 1.5  # rápida E alta/aguda pesa; só rápida é pista fraca
        _add(scores, "animado", 0.3 if strong else 0.18)
        _add(scores, "ansioso", 0.25 if strong else 0.1)
        cues.append("fala rápida")
    if f.breathiness >= 0.8 and f.speech_s >= 0.8:
        _add(scores, "ofegante", min(1.0, 0.45 + 0.25 * (f.breathiness - 0.8)))
        cues.append("respiração ofegante")
    if f.harshness >= 0.45 and loud >= 4.0:
        _add(scores, "bravo", 0.4)
        cues.append("voz tensa")
    if loud <= -5.0 and rate_ratio <= 0.8:
        _add(scores, "triste", 0.35)
        _add(scores, "cansado", 0.3)
        cues.append("voz baixa e lenta")
    elif f.pause_ratio >= 0.45 and rate_ratio <= 0.85:
        _add(scores, "cansado", 0.25)
        _add(scores, "triste", 0.15)
        cues.append("muitas pausas, fala arrastada")
    if pitch_st >= 3.0:
        _add(scores, "animado", 0.2)
        _add(scores, "surpreso", 0.15)
        cues.append(f"tom {pitch_st:.0f} semitons mais agudo que o normal")
    elif pitch_st <= -3.0:
        _add(scores, "triste", 0.15)
        _add(scores, "cansado", 0.15)
        cues.append("tom mais grave que o normal")
    arousal = 0.3 + 0.03 * loud + 0.25 * (rate_ratio - 1.0) + 0.03 * max(0.0, pitch_st) + 0.2 * min(f.breathiness, 2.0)
    arousal = max(0.0, min(1.0, arousal))
    valence = -0.5 * max(0.0, f.harshness - 0.3) + 0.15 * min(f.pitch_range_st / 8.0, 1.0) - (0.4 if scores.get("gritando") else 0.0)
    if not scores:
        _add(scores, "calmo" if arousal < 0.38 else "neutro", 0.4)
        if arousal < 0.38:
            cues.append("voz tranquila")
    weight = BASE_WEIGHT["voz"] * (0.6 if f.speech_s < 0.8 else 1.0)
    if cues == ["fala rápida"]:
        weight *= 0.5
    if not calibrated:  # ainda aprendendo o normal da pessoa: a voz pesa pouco e o texto decide
        weight *= 0.35
    return Signal("voz", ts, max(-1.0, min(1.0, valence)), arousal, scores, cues, weight, speaker)


def text_signal(t: TextAffect, ts: float, speaker: str | None = None) -> Signal:
    scores: dict[str, float] = {}
    for cat, v in t.scores.items():
        if cat == "raiva":
            _add(scores, "gritando" if t.shouting else "bravo", v)
            if t.shouting:
                _add(scores, "bravo", v * 0.6)
        elif cat == "alegria":
            _add(scores, "animado" if t.arousal > 0.65 else "feliz", v)
        elif cat == "tristeza":
            _add(scores, "triste", v)
        elif cat == "medo":
            _add(scores, "ansioso", v)
        elif cat == "surpresa":
            _add(scores, "surpreso", v)
        elif cat == "carinho":
            _add(scores, "carinhoso", v)
        elif cat == "urgencia":
            _add(scores, "ansioso", v * 0.8)
    weight = BASE_WEIGHT["texto"] if scores else 0.25
    if not scores:
        _add(scores, "neutro", 0.3)
    return Signal("texto", ts, t.valence, t.arousal, scores, list(t.cues), weight, speaker)


def vision_signal(v: VisualCues, ts: float, speaker: str | None = None) -> Signal:
    scores: dict[str, float] = {}
    if v.expression:
        _add(scores, v.expression, 0.6)
    if v.motion > 0.25:
        _add(scores, "animado", 0.3)
        _add(scores, "ofegante", 0.15)
    weight = BASE_WEIGHT["visao"] if scores else 0.15
    if not scores:
        _add(scores, "neutro", 0.2)
    return Signal("visao", ts, v.valence, max(v.arousal, 0.6 * v.motion), scores, list(v.cues), weight, speaker)


class AffectEngine:
    """Guarda os sinais recentes, funde e explica. Seguro para várias threads."""

    def __init__(self, max_signals: int = 40) -> None:
        self._lock = threading.Lock()
        self._signals: deque[Signal] = deque(maxlen=max_signals)
        self.baselines: dict[str, Baseline] = {}
        self.history: deque[dict] = deque(maxlen=240)
        self.listeners: list[Callable[[AffectState], None]] = []
        self.last_features: ProsodyFeatures | None = None
        self.last_text: TextAffect | None = None
        self.last_vision: VisualCues | None = None
        self._state = AffectState()

    # ----------------------------------------------------------------- entradas
    def update_prosody(self, features: ProsodyFeatures | None, speaker: str | None = None, now: float | None = None) -> AffectState:
        if features is None:
            return self.state(now)
        ts = now or time.time()
        with self._lock:
            base = self.baselines.setdefault(speaker or "_", Baseline())
            calibrated = base.samples >= MIN_BASELINE_SAMPLES
            deltas = base.deltas(features) if base.samples else {"loud_db": 0.0, "pitch_st": 0.0, "rate_ratio": 1.0}
            sig = prosody_signal(features, deltas, ts, speaker, calibrated=calibrated)
            # a referência aprende com as primeiras falas (são a referência) e depois só com falas "normais"
            # (senão uma pessoa que grita sempre vira o normal)
            if features.speech_s >= 0.6 and (not calibrated or not sig.scores.get("gritando")):
                base.update(features)
            self.last_features = features
            # a fala nova manda: os sinais de voz anteriores desta pessoa perdem metade do peso
            for old_sig in self._signals:
                if old_sig.source == "voz" and (old_sig.speaker or None) == (speaker or None):
                    old_sig.weight *= 0.5
            self._signals.append(sig)
        return self._refresh(ts, speaker)

    def update_text(self, text: str, speaker: str | None = None, now: float | None = None) -> AffectState:
        if not text or not text.strip():
            return self.state(now)
        ts = now or time.time()
        t = analyze_text(text)
        with self._lock:
            self.last_text = t
            self._signals.append(text_signal(t, ts, speaker))
        return self._refresh(ts, speaker)

    def update_vision(self, cues: VisualCues | None, speaker: str | None = None, now: float | None = None) -> AffectState:
        if cues is None:
            return self.state(now)
        ts = now or time.time()
        with self._lock:
            self.last_vision = cues
            if cues.expression or cues.motion > 0.12:
                self._signals.append(vision_signal(cues, ts, speaker))
        return self._refresh(ts, speaker)

    def reset(self) -> None:
        with self._lock:
            self._signals.clear()
            self._state = AffectState()

    # ------------------------------------------------------------------- fusão
    def _refresh(self, now: float, speaker: str | None) -> AffectState:
        st = self.state(now)
        st.speaker = speaker or st.speaker
        with self._lock:
            self._state = st
            self.history.append({"ts": st.ts, "label": st.label, "valence": round(st.valence, 3), "arousal": round(st.arousal, 3),
                                 "confidence": round(st.confidence, 3)})
        for cb in list(self.listeners):
            try:
                cb(st)
            except Exception:  # noqa: BLE001 - ouvintes não derrubam o motor
                pass
        return st

    def state(self, now: float | None = None, speaker: str | None = None) -> AffectState:
        """Estado fundido de todos os sinais recentes; com `speaker`, só os sinais atribuídos a essa pessoa
        (assim a raiva do Leo não "vaza" para o turno seguinte da Larissa)."""
        now = now or time.time()
        with self._lock:
            signals = list(self._signals)
        if speaker:
            key = speaker.strip().casefold()
            signals = [s for s in signals if s.speaker is None or s.speaker.strip().casefold() == key]
        scores: dict[str, float] = {}
        val_sum = aro_sum = total = 0.0
        sources: dict[str, float] = {}
        cues: list[tuple[float, str]] = []
        last_ts = 0.0
        speaker = None
        for s in signals:
            age = max(0.0, now - s.ts)
            w = s.weight * 0.5 ** (age / HALF_LIFE_S.get(s.source, 30.0))
            if w < 0.02:
                continue
            total += w
            val_sum += w * s.valence
            aro_sum += w * s.arousal
            sources[s.source] = sources.get(s.source, 0.0) + w
            for lab, v in s.scores.items():
                scores[lab] = scores.get(lab, 0.0) + w * v
            cues += [(w, c) for c in s.cues]
            if s.ts >= last_ts:
                last_ts, speaker = s.ts, s.speaker
        if total < 0.15 or not scores:
            return AffectState(ts=last_ts, speaker=speaker)
        valence = val_sum / total
        arousal = aro_sum / total
        norm = {k: v / total for k, v in scores.items()}
        # regras de combinação
        if norm.get("gritando", 0.0) >= 0.3 and (norm.get("bravo", 0.0) > 0 or valence < 0):
            norm["gritando"] += 0.2
        if arousal >= 0.75 and valence <= -0.3:
            norm["bravo"] = norm.get("bravo", 0.0) + 0.2
        if arousal <= 0.25 and valence <= -0.3:
            norm["triste"] = norm.get("triste", 0.0) + 0.15
        label = max(norm, key=lambda k: norm[k])
        top = norm[label]
        if label in ("neutro", "calmo") and top < 0.25:
            label = "calmo" if arousal < 0.35 else "neutro"
        confidence = min(1.0, total / 1.2) * min(1.0, top / max(1e-6, sum(norm.values())) * 1.6)
        confidence = max(0.0, min(1.0, confidence))
        seen: set[str] = set()
        ordered: list[str] = []
        for _, c in sorted(cues, key=lambda x: -x[0]):
            if c not in seen:
                seen.add(c)
                ordered.append(c)
        return AffectState(label=label, valence=round(valence, 3), arousal=round(arousal, 3), confidence=round(confidence, 3),
                           cues=ordered[:4], sources=sources, scores={k: round(v, 3) for k, v in norm.items()}, ts=last_ts, speaker=speaker)

    # --------------------------------------------------------------- linguagem
    @staticmethod
    def adjective(label: str, gender: str | None = None) -> str:
        m, f = _ADJ.get(label, (label, label))
        return f if gender == "F" else m

    def describe(self, state: AffectState | None = None, who: str = "A pessoa", gender: str | None = None) -> str:
        st = state or self._state
        if not st.notable:
            return ""
        adj = self.adjective(st.label, gender)
        how = ""
        srcs = [k for k, _ in sorted(st.sources.items(), key=lambda kv: -kv[1])]
        names = {"voz": "pelo tom de voz", "texto": "pelas palavras", "visao": "pela câmera"}
        if srcs:
            how = " (" + " e ".join(names[s] for s in srcs[:3] if s in names) + ")"
        cues = "; ".join(st.cues[:3])
        tail = f": {cues}" if cues else ""
        if st.label == "gritando":
            return f"{who} está {adj}{how}{tail}."
        intensity = "muito " if st.confidence >= 0.7 and st.label != "feliz" else ""
        return f"{who} parece {intensity}{adj}{how}{tail}."

    def guidance(self, state: AffectState | None = None) -> str:
        st = state or self._state
        return _GUIDANCE.get(st.label, "") if st.notable else ""

    def voice_hint(self, state: AffectState | None = None) -> str:
        st = state or self._state
        hint = _VOICE_HINT.get(st.label) if st.notable else None
        return f"Adapte a sua voz ao estado da pessoa: {hint}." if hint else ""

    def context_block(self, who: str = "A pessoa", gender: str | None = None, now: float | None = None, *, per_speaker: bool = True) -> str:
        """Linhas para o bloco 'Agora' do prompt (vazio quando não há nada digno de nota).
        Por padrão só considera os sinais de `who` — o estado de quem falou antes não é descrito como se fosse desta pessoa."""
        st = self.state(now, speaker=who if per_speaker and who and who != "A pessoa" else None)
        if not st.notable or not st.is_fresh(now):
            return ""
        lines = [f"- Estado emocional percebido: {self.describe(st, who, gender)}"]
        g = self.guidance(st)
        if g:
            lines.append(f"- Como responder: {g}")
        return "\n".join(lines)

    def to_dict(self, now: float | None = None, speaker: str | None = None) -> dict:
        st = self.state(now, speaker=speaker)
        return {
            "state": st.to_dict(), "description": self.describe(st), "guidance": self.guidance(st), "voice_hint": self.voice_hint(st),
            "history": list(self.history), "labels": list(LABELS),
            "prosody": self.last_features.to_dict() if self.last_features else None,
            "text": self.last_text.to_dict() if self.last_text else None,
            "vision": self.last_vision.to_dict() if self.last_vision else None,
            "baselines": {k: v.to_dict() for k, v in self.baselines.items()},
        }
