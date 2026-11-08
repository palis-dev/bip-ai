"""Coreografia: da resposta do cérebro (texto + emoção + o que o robô está sentindo) para comandos do corpo.

Três fontes de gesto, nesta ordem de prioridade:
1. *indicações de cena* que o próprio modelo escreve no começo da fala — "*acena*", "(dá de ombros)";
2. pistas no texto — saudação → acenar, "parabéns" → comemorar, "não sei" → dar de ombros, "haha" → rir…;
3. reações ao que a pessoa fez com ele (eventos emocionais) — ofensa → se encolher, elogio → estufar o peito.

A emoção vira a postura de fundo (intensidade = quão forte o robô está sentindo); a fala vira o ritmo
(cabeça e braços marcam as palavras com o volume do áudio); quem está na câmera vira o olhar.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from brain.memory.store import fold_text

from .poses import EMOTION_POSES, GESTURES, REACTIONS

# "*acena*" / "(acenando)" / "*dá de ombros*" no começo (ou no meio) da fala → gesto
_STAGE_RE = re.compile(r"(?:\*([^*\n]{2,40})\*|\(([^()\n]{2,40})\))")
_STAGE_WORDS: list[tuple[str, str]] = [
    ("acen", "acenar"), ("tchau", "acenar"), ("abrac", "abraco"), ("comemor", "comemorar"), ("pul", "comemorar"), ("vibr", "comemorar"),
    ("coc", "cocar_cabeca"), ("ombro", "dar_de_ombros"), ("apont", "apontar"), ("neg", "negar"), ("balanca a cabeca", "negar"),
    ("concord", "concordar"), ("assent", "concordar"), ("acena com a cabeca", "concordar"), ("encolh", "encolher"), ("recua", "encolher"),
    ("gargalh", "rir"), ("risad", "rir"), ("ri", "rir"), ("danc", "dancar"), ("bocej", "bocejar"), ("reverenc", "cumprimentar"), ("curva", "cumprimentar"),
    ("peito", "orgulho"), ("orgulh", "orgulho"), ("cintura", "maos_na_cintura"), ("olha em volta", "olhar_em_volta"), ("inclina", "inclinar"),
]

# pistas no texto falado (texto normalizado sem acento, minúsculo)
_TEXT_CUES: list[tuple[re.Pattern, str, float]] = [
    (re.compile(r"^(oi|ola|e ai|bom dia|boa tarde|boa noite|opa|fala)\b"), "acenar", 0.9),
    (re.compile(r"\b(tchau|ate mais|ate logo|ate amanha|boa noite, )"), "acenar", 0.8),
    (re.compile(r"\b(parabens|uhu|oba|eba|conseguiu|incrivel|maravilh|demais!|que maximo|boa!)"), "comemorar", 0.9),
    (re.compile(r"\b(nao sei|nao faco ideia|sei la|vai saber|talvez|quem sabe)\b"), "dar_de_ombros", 0.9),
    (re.compile(r"\b(haha|hehe|kkk|rsrs|hahaha|que engracado|morri de rir)"), "rir", 0.9),
    (re.compile(r"\b(obrigad|te amo|saudade|abraco|querid|adoro voce|gosto muito de voce)"), "abraco", 0.6),
    (re.compile(r"^(nao|nunca|jamais|de jeito nenhum)\b"), "negar", 0.9),
    (re.compile(r"^(sim|claro|com certeza|isso|exato|pode deixar|combinado|beleza|certo|aham)\b"), "concordar", 0.8),
    (re.compile(r"\b(hmm+|deixa eu pensar|deixa eu ver|sera que|pensando bem)"), "cocar_cabeca", 0.8),
    (re.compile(r"\b(olha (ali|la|isso|aquilo)|ali|aquele|aquela|naquele)\b"), "apontar", 0.8),
    (re.compile(r"\b(sono|bocej|cansad|dormir)"), "bocejar", 0.7),
    (re.compile(r"\b(danc|musica|bora dancar)"), "dancar", 0.8),
    (re.compile(r"\b(que vergonha|corei|sem graca)"), "encolher", 0.5),
    (re.compile(r"\b(muito prazer|prazer em|as suas ordens|bem-vind)"), "cumprimentar", 0.9),
    (re.compile(r"\b(eu consigo|eu sou bom|eu sei disso|me orgulho|sou o melhor)"), "orgulho", 0.9),
    (re.compile(r"\?\s*$"), "inclinar", 0.7),
]

EMOTION_INTENSITY_FLOOR = {"neutro": 0.0, "sono": 0.7, "surpreso": 0.9, "animado": 0.9}
EMOTION_ENERGY = {"animado": 1.0, "feliz": 0.75, "curioso": 0.7, "surpreso": 0.8, "carinhoso": 0.5, "neutro": 0.5, "pensativo": 0.35, "irritado": 0.55,
                  "ironico": 0.45, "confuso": 0.6, "envergonhado": 0.3, "triste": 0.2, "sono": 0.05, "ouvindo": 0.5,
                  "alerta": 0.9}


def split_stage_directions(text: str) -> tuple[str, list[str]]:
    """Separa "*acena*" / "(dá de ombros)" do texto falado. Devolve (texto limpo, gestos na ordem)."""
    gestures: list[str] = []

    def repl(m: re.Match) -> str:
        raw = (m.group(1) or m.group(2) or "").strip()
        name = gesture_from_words(raw)
        if name:
            gestures.append(name)
            return " "
        return m.group(0)  # parêntese comum (não é gesto): fica no texto

    cleaned = _STAGE_RE.sub(repl, text or "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned, gestures


def gesture_from_words(raw: str) -> str | None:
    """'acena', 'dá de ombros', 'coçando a cabeça' → nome do gesto; None se não é um gesto conhecido."""
    t = fold_text(raw)
    if not t or len(t.split()) > 6:
        return None
    if t in GESTURES:
        return t
    for stem, name in _STAGE_WORDS:
        if stem == "ri":  # 'ri' sozinho ou 'rindo', não 'ridículo'
            if re.search(r"\b(ri|rindo|riu)\b", t):
                return name
            continue
        if stem in t:
            return name
    return None


def gestures_from_text(text: str, emotion: str = "neutro", *, max_gestures: int = 2) -> list[tuple[str, float]]:
    """Pistas no texto falado → [(gesto, escala)], no máximo `max_gestures`, sem repetir."""
    t = fold_text(text or "")
    out: list[tuple[str, float]] = []
    for rx, name, scale in _TEXT_CUES:
        if rx.search(t) and all(n != name for n, _ in out):
            out.append((name, scale))
        if len(out) >= max_gestures:
            break
    # a emoção pode trocar a escala de alguns gestos ("acenar" triste é mais lento/curto)
    if emotion in ("triste", "sono", "envergonhado"):
        out = [(n, s * 0.6) for n, s in out]
    return out


def emotion_pose(emotion: str, intensity: float) -> dict[str, float]:
    """Postura de fundo da emoção, escalada pela intensidade (0..1)."""
    deltas = EMOTION_POSES.get(emotion, {})
    k = max(EMOTION_INTENSITY_FLOOR.get(emotion, 0.35), min(1.0, intensity))
    from .poses import NEUTRAL

    pose = dict(NEUTRAL)
    for j, d in deltas.items():
        pose[j] = NEUTRAL.get(j, 0.0) + d * k
    return pose


@dataclass
class Plan:
    emotion: str
    intensity: float
    energy: float
    base: dict[str, float]
    gestures: list[tuple[float, str, float]] = field(default_factory=list)  # (atraso em s, gesto, escala)
    speech_s: float = 0.0
    text: str = ""

    def to_dict(self) -> dict:
        return {"emotion": self.emotion, "intensity": round(self.intensity, 2), "energy": round(self.energy, 2), "speech_s": round(self.speech_s, 1),
                "gestures": [{"at_s": round(a, 2), "name": n, "label": GESTURES.get(n, {}).get("label", n), "scale": round(s, 2)} for a, n, s in self.gestures]}


def plan_reply(text: str, emotion: str, *, intensity: float = 0.7, directions: list[str] | None = None, reactions: list[str] | None = None,
               words_per_s: float = 2.6) -> Plan:
    """Monta a coreografia de uma resposta: postura (emoção × intensidade), gestos e seus instantes."""
    cleaned, found = split_stage_directions(text)
    directions = list(directions or []) + found
    speech_s = max(0.8, len(cleaned.split()) / max(1.0, words_per_s))
    gestures: list[tuple[float, str, float]] = []
    # 1) indicações de cena do modelo (no começo da fala)
    for i, name in enumerate(directions[:2]):
        if name in GESTURES:
            gestures.append((0.1 + 0.9 * i, name, 1.0))
    # 2) reações ao que a pessoa fez (antes de falar: a cara que ele faz quando ouve)
    for kind in reactions or []:
        if kind in REACTIONS and len(gestures) < 2:
            name, scale = REACTIONS[kind]
            if all(n != name for _, n, _ in gestures):
                gestures.insert(0, (0.0, name, scale))
    # 3) pistas no texto, encaixadas ao longo da fala
    for name, scale in gestures_from_text(cleaned, emotion):
        if len(gestures) >= 2 or any(n == name for _, n, _ in gestures):
            continue
        at = 0.15 if not gestures else min(speech_s * 0.45, 2.5)
        gestures.append((at, name, scale))
    gestures.sort(key=lambda g: g[0])
    energy = EMOTION_ENERGY.get(emotion, 0.5) * (0.6 + 0.4 * intensity)
    return Plan(emotion=emotion, intensity=intensity, energy=energy, base=emotion_pose(emotion, intensity), gestures=gestures, speech_s=speech_s, text=cleaned)
