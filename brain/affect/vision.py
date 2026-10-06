"""Pistas visuais para o sentimento.

Duas fontes baratas, sem rede neural extra:
  - quadros da câmera: quanta coisa se mexe (agitação), quão perto a pessoa está (tamanho do rosto),
    se está se aproximando — tudo por diferença de quadros e pelas caixas do detector de rostos.
  - descrições do modelo multimodal (`olhar`): "está sorrindo", "parece cansado", "chorando" viram
    pistas com emoção e peso.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from brain.memory.store import fold_text

# expressão/descrição -> (categoria, valência, ativação)
_DESCRIPTION_CUES: tuple[tuple[tuple[str, ...], str, float, float], ...] = (
    (("sorri", "sorrindo", "rindo", "gargalh", "alegre", "feliz", "contente", "animad"), "feliz", 0.75, 0.6),
    (("chorand", "lagrim", "triste", "cabisbaix", "abatid", "desanimad", "olhos vermelhos"), "triste", -0.75, 0.25),
    (("brav", "irritad", "cara fechada", "franzind", "furios", "cenho", "nervos", "tens"), "bravo", -0.7, 0.75),
    (("cansad", "bocej", "sonolent", "exaust", "olhos fechad", "deitad", "com sono"), "cansado", -0.2, 0.1),
    (("ofegant", "suand", "suado", "correu", "correndo", "respiracao", "sem folego", "esbaforid"), "ofegante", -0.1, 0.85),
    (("assustad", "medo", "apavorad", "preocupad", "ansios", "roendo"), "ansioso", -0.6, 0.7),
    (("surpres", "boca aberta", "espantad", "arregalad"), "surpreso", 0.1, 0.7),
    (("calm", "tranquil", "relaxad", "seren", "sossegad"), "calmo", 0.3, 0.15),
    (("abraç", "abrac", "carinho", "beij", "acaricia"), "carinhoso", 0.7, 0.4),
)


@dataclass
class VisualCues:
    faces: int = 0
    closeness: float = 0.0  # área do maior rosto / área do quadro (0..1)
    motion: float = 0.0  # fração de pixels que mudaram (0..1)
    approaching: bool = False
    expression: str | None = None  # feliz | triste | bravo | cansado | ofegante | ansioso | surpreso | calmo | carinhoso
    valence: float = 0.0
    arousal: float = 0.0
    cues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"faces": self.faces, "closeness": round(self.closeness, 4), "motion": round(self.motion, 4), "approaching": self.approaching,
                "expression": self.expression, "valence": round(self.valence, 3), "arousal": round(self.arousal, 3), "cues": list(self.cues)}


def cues_from_frames(prev_gray: np.ndarray | None, gray: np.ndarray, face_boxes: list[tuple[int, int, int, int]],
                     prev_closeness: float | None = None) -> VisualCues:
    """Agitação por diferença de quadros + proximidade pelo maior rosto. `gray` é uint8 (qualquer tamanho)."""
    h, w = gray.shape[:2]
    area = float(h * w) or 1.0
    closeness = 0.0
    if face_boxes:
        bx = max(face_boxes, key=lambda b: b[2] * b[3])
        closeness = min(1.0, (bx[2] * bx[3]) / area)
    motion = 0.0
    if prev_gray is not None and prev_gray.shape == gray.shape:
        diff = np.abs(gray.astype(np.int16) - prev_gray.astype(np.int16))
        motion = float(np.mean(diff > 25))
    approaching = prev_closeness is not None and closeness > prev_closeness * 1.25 and closeness > 0.02
    cues: list[str] = []
    arousal = 0.0
    if motion > 0.25:
        cues.append("muito movimento na frente da câmera")
        arousal = 0.6
    elif motion > 0.12:
        cues.append("pessoa se mexendo bastante")
        arousal = 0.4
    if closeness > 0.18:
        cues.append("bem perto da câmera")
    if approaching:
        cues.append("se aproximando")
    return VisualCues(faces=len(face_boxes), closeness=closeness, motion=motion, approaching=approaching, arousal=arousal, cues=cues)


def cues_from_description(text: str) -> VisualCues:
    """Transforma a descrição do modelo multimodal ('ela está sorrindo com uma caneca') em pistas."""
    folded = fold_text(text or "")
    out = VisualCues(faces=1 if folded else 0)
    for words, expr, val, aro in _DESCRIPTION_CUES:
        hit = next((w for w in words if w in folded), None)
        if hit and out.expression is None:
            out.expression, out.valence, out.arousal = expr, val, aro
            out.cues.append(f"pela câmera: parece {expr}")
    return out
