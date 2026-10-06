"""Modo parental: crianças da casa (detecção pela conversa, persona de amigo da mesma idade),
restrições definidas pelos pais e avaliação do desenvolvimento por área com pontos de atenção."""

from .models import AREAS, Assessment, AttentionPoint, ChildProfile, ParentalRule
from .service import ParentalService, parse_age
from .store import ParentalStore

__all__ = ["AREAS", "Assessment", "AttentionPoint", "ChildProfile", "ParentalRule", "ParentalService", "ParentalStore", "parse_age"]
