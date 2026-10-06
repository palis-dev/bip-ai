"""Modelo de sentimento: tom de voz (prosódia) + palavras + imagem, fundidos num estado afetivo
que enriquece o contexto do cérebro ("Agora") e as instruções da voz em tempo real."""

from .fusion import AffectEngine, AffectState, LABELS
from .prosody import ProsodyFeatures, analyze_prosody
from .text import TextAffect, analyze_text
from .vision import VisualCues, cues_from_description, cues_from_frames

__all__ = [
    "AffectEngine", "AffectState", "LABELS", "ProsodyFeatures", "analyze_prosody", "TextAffect", "analyze_text",
    "VisualCues", "cues_from_description", "cues_from_frames",
]
