"""Expressão visível: atuação e emoção, sem mudar a emoção registrada da resposta."""

from __future__ import annotations

from brain.profile import Profile

EXPRESSIONS = frozenset({
    "neutro", "feliz", "carinhoso", "curioso", "triste", "sono",
    "pensativo", "ouvindo", "confuso", "envergonhado",
})


def acting_mode(profile: Profile) -> str:
    """Modo visual derivado do jeito configurado pelo dono."""
    traits = profile.traits
    if profile.humanity < 20:
        return "serio"
    if traits["calma"] >= 75 or traits["energia"] <= 30:
        return "calmo"
    if traits["humor"] <= 30 and traits["energia"] <= 45:
        return "serio"
    if traits["energia"] >= 70 and traits["humor"] >= 60:
        return "alegre"
    return "natural"


def visual_expression(emotion: str, profile: Profile) -> str:
    """Limita exageros e nunca transforma irritação ou ironia em um rosto hostil."""
    if emotion == "irritado":
        return "pensativo"
    if emotion == "ironico":
        return "neutro"
    if emotion in ("animado", "surpreso"):
        emotion = "feliz"
    if emotion not in EXPRESSIONS:
        return "neutro"
    mode = acting_mode(profile)
    if mode == "serio" and emotion in ("feliz", "carinhoso"):
        return "neutro"
    if mode == "alegre" and emotion == "neutro":
        return "feliz"
    return emotion
