"""Sentimento pelas palavras (pt-BR): léxico por emoção + sinais de escrita (CAIXA ALTA, !!!, alongamentos).

Não é um classificador treinado — é o complemento leve e explicável do tom de voz e da imagem.
Cada acerto vira uma "pista" legível ("palavras de raiva: 'que saco'") que o cérebro recebe no contexto.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from brain.memory.store import fold_text

LEXICON: dict[str, tuple[str, ...]] = {
    "raiva": ("raiva", "odio", "odeio", "merda", "porra", "caralho", "droga", "cala a boca", "cala boca", "idiota", "burro", "burra",
              "irritad", "puto", "puta que", "que saco", "saco cheio", "chega!", "para com isso", "nao aguento", "inferno", "maldit",
              "nojo", "estupid", "imbecil", "detesto", "furios", "brav", "nervos", "ridicul", "absurdo", "palhacada", "desgraca"),
    "alegria": ("feliz", "que bom", "otimo", "otima", "maravilh", "adorei", "amei", "incrivel", "haha", "kkk", "rsrs", "legal", "uhu",
                "oba", "parabens", "animad", "obrigad", "show", "demais", "top", "massa", "sensacional", "perfeito", "consegui",
                "ganhei", "passei", "aprovad"),
    "tristeza": ("triste", "chatead", "deprimid", "saudade", "chorar", "chorando", "chorei", "sozinh", "cansad", "pessim", "perdi",
                 "morreu", "faleceu", "sinto falta", "desanimad", "sem vontade", "nao consigo", "fracass", "magoad", "decepcion",
                 "desisto", "mal hoje", "pra baixo", "exaust"),
    "medo": ("medo", "assustad", "nervos", "ansios", "preocupad", "socorro", "panico", "aflit", "tens", "apavorad", "receio",
             "inseguro", "insegura", "e se", "nao sei o que fazer", "desesperad"),
    "surpresa": ("nossa", "uau", "serio?", "nao acredito", "caramba", "eita", "meu deus", "jura", "mentira!", "o que?!", "como assim"),
    "carinho": ("te amo", "querid", "amor", "fofo", "fofa", "saudade de voce", "abraco", "beijo", "amo voce", "lindo", "linda",
                "obrigado por", "obrigada por"),
    "urgencia": ("rapido", "agora!", "urgente", "socorro", "ajuda!", "corre", "depressa", "ja!"),
}
# polaridade (valência) e ativação (arousal) típicas de cada categoria
_VALENCE = {"raiva": -0.8, "alegria": 0.8, "tristeza": -0.7, "medo": -0.6, "surpresa": 0.1, "carinho": 0.7, "urgencia": -0.3}
_AROUSAL = {"raiva": 0.85, "alegria": 0.65, "tristeza": 0.2, "medo": 0.7, "surpresa": 0.7, "carinho": 0.4, "urgencia": 0.9}

_ELONGATION = re.compile(r"([a-z])\1{2,}")
_MULTI_EXCL = re.compile(r"!{2,}")


@dataclass
class TextAffect:
    valence: float  # -1 .. 1
    arousal: float  # 0 .. 1
    scores: dict[str, float] = field(default_factory=dict)  # categoria -> intensidade 0..1
    cues: list[str] = field(default_factory=list)
    shouting: bool = False

    @property
    def dominant(self) -> str | None:
        if not self.scores:
            return None
        cat = max(self.scores, key=lambda k: self.scores[k])
        return cat if self.scores[cat] >= 0.2 else None

    def to_dict(self) -> dict:
        return {"valence": round(self.valence, 3), "arousal": round(self.arousal, 3), "scores": {k: round(v, 3) for k, v in self.scores.items()},
                "cues": list(self.cues), "shouting": self.shouting, "dominant": self.dominant}


def analyze_text(text: str) -> TextAffect:
    raw = text or ""
    folded = fold_text(raw)
    hits: dict[str, list[str]] = {}
    for cat, words in LEXICON.items():
        for w in words:
            if w in folded:
                hits.setdefault(cat, []).append(w.strip("!?"))
    scores = {cat: min(1.0, 0.45 + 0.25 * (len(ws) - 1)) for cat, ws in hits.items()}

    letters = [c for c in raw if c.isalpha()]
    caps_ratio = sum(1 for c in letters if c.isupper()) / len(letters) if len(letters) >= 6 else 0.0
    exclam = raw.count("!")
    shouting = caps_ratio > 0.6 or bool(_MULTI_EXCL.search(raw))
    arousal_boost = 0.0
    cues: list[str] = []
    for cat, ws in hits.items():
        label = {"raiva": "palavras de raiva", "alegria": "palavras alegres", "tristeza": "palavras tristes", "medo": "palavras de medo/ansiedade",
                 "surpresa": "surpresa", "carinho": "palavras carinhosas", "urgencia": "urgência"}[cat]
        cues.append(f"{label}: '{ws[0]}'")
    if shouting:
        cues.append("escrito/transcrito aos gritos (caixa alta ou !!!)")
        arousal_boost += 0.25
    elif exclam:
        arousal_boost += 0.08 * min(exclam, 3)
    if _ELONGATION.search(folded):
        cues.append("palavras alongadas")
        arousal_boost += 0.08

    if scores:
        total = sum(scores.values())
        valence = sum(_VALENCE[c] * s for c, s in scores.items()) / total
        arousal = sum(_AROUSAL[c] * s for c, s in scores.items()) / total
        if shouting and valence < 0:
            scores["raiva"] = max(scores.get("raiva", 0.0), 0.6)
    else:
        valence, arousal = 0.0, 0.3
    arousal = min(1.0, arousal + arousal_boost)
    return TextAffect(valence=round(valence, 3), arousal=round(arousal, 3), scores=scores, cues=cues, shouting=shouting)
