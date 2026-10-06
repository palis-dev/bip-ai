"""Modelos do modo parental."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime

# áreas avaliadas: id -> (nome, descrição curta para pais e para o avaliador)
AREAS: dict[str, tuple[str, str]] = {
    "matematica": ("Matemática", "números, contas, lógica, padrões, noção de quantidade e tempo"),
    "ciencias": ("Ciências", "curiosidade sobre natureza, corpo, espaço, experimentos, explicações de causa e efeito"),
    "linguagem": ("Linguagem", "vocabulário, clareza ao se expressar, leitura, histórias, interesse por palavras"),
    "criatividade": ("Criatividade", "imaginação, invenção de histórias e jogos, arte, música, soluções fora do comum"),
    "socioemocional": ("Socioemocional", "fala sobre sentimentos, empatia, amizades, lida com frustração, respeito"),
    "curiosidade": ("Curiosidade e foco", "faz perguntas, persiste num assunto, quer entender o porquê das coisas"),
}
SEVERITIES: tuple[str, ...] = ("info", "atencao", "urgente")
RULE_KINDS: tuple[str, ...] = ("tema", "horario", "tempo", "linguagem", "comportamento", "outro")


@dataclass
class ChildProfile:
    entity_id: int
    name: str
    age: int | None = None
    birth_year: int | None = None
    grade: str | None = None
    interests: list[str] = field(default_factory=list)
    enabled: bool = True
    notes: str = ""
    source: str = "conversa"
    created_at: datetime | None = None
    updated_at: datetime | None = None
    gender: str | None = None
    relation: str | None = None  # rótulo em relação ao dono (filho, sobrinha…)

    @property
    def age_band(self) -> str:
        if self.age is None:
            return "crianca"
        if self.age <= 6:
            return "pequena"
        if self.age <= 9:
            return "media"
        if self.age <= 12:
            return "grande"
        return "adolescente"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["created_at"] = self.created_at.isoformat() if self.created_at else None
        d["updated_at"] = self.updated_at.isoformat() if self.updated_at else None
        d["age_band"] = self.age_band
        return d


@dataclass
class ParentalRule:
    id: int | None
    text: str
    kind: str = "tema"
    child_id: int | None = None  # None = vale para todas as crianças
    params: dict = field(default_factory=dict)
    active: bool = True
    created_by: str = "painel"
    created_at: datetime | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["created_at"] = self.created_at.isoformat() if self.created_at else None
        return d


@dataclass
class Assessment:
    id: int | None
    child_id: int
    ts: datetime
    areas: dict[str, dict]  # area -> {"score": 0..100, "confianca": 0..1, "evidencias": [...], "nota": str}
    summary: str = ""
    strengths: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    episodes: int = 0
    model: str | None = None

    def to_dict(self) -> dict:
        return {"id": self.id, "child_id": self.child_id, "ts": self.ts.isoformat(), "areas": self.areas, "summary": self.summary,
                "strengths": self.strengths, "suggestions": self.suggestions, "episodes": self.episodes, "model": self.model}


@dataclass
class AttentionPoint:
    id: int | None
    child_id: int
    ts: datetime
    text: str
    severity: str = "atencao"
    evidence: list[str] = field(default_factory=list)
    resolved: bool = False

    def to_dict(self) -> dict:
        return {"id": self.id, "child_id": self.child_id, "ts": self.ts.isoformat(), "text": self.text, "severity": self.severity,
                "evidence": self.evidence, "resolved": self.resolved}
