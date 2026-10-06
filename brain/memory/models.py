"""Modelos da memória.

A memória é um pequeno grafo de conhecimento + documentos, numa única base SQLite:

  entities   nós: pessoas (e, no futuro, lugares, pets, objetos). Cada pessoa é uma "fonte de
             conhecimento" própria: atributos estruturados (profissão, aniversário…), fatos, histórias
             e rostos ficam pendurados no nó. "Mãe da Larissa" e "sogra do Leo" são o MESMO nó.
  relations  arestas canônicas entre nós (pai_mae_de, parceiro_de, irmao_de, amigo_de…). Rótulos como
             "sogra", "cunhado", "avó" nunca são gravados: são derivados do grafo a partir da
             perspectiva de quem pergunta (memory/graph.py).
  facts      memória semântica: um fato atômico sobre um sujeito (nó), com atributo/valor opcional
             (profissão=engenheiro), importância, confiança, sensibilidade, status e proveniência.
  documents  histórias e resumos: trechos narrativos ligados a uma ou mais pessoas, com embedding.
  episodes   memória episódica bruta: cada fala, com quem falou, timestamp e embedding.
  faces      vetores de rosto (SFace) ligados a pessoas.

Camadas (facts.layer) continuam como "prateleiras" de leitura:
  self   -> o robô · owner -> o dono · people -> outras pessoas · life -> casa/rotina/eventos · world -> geral
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

LAYERS: tuple[str, ...] = ("self", "owner", "life", "people", "world")
KINDS: tuple[str, ...] = ("fato", "preferencia", "evento", "relacao", "rotina", "procedimento")
SENSITIVITIES: tuple[str, ...] = ("normal", "privada")
ENTITY_TYPES: tuple[str, ...] = ("person", "pet", "place", "org", "thing")

# tipos canônicos de aresta (direcionais, exceto onde indicado)
PARENT_OF = "pai_mae_de"      # a é pai/mãe de b
PARTNER_OF = "parceiro_de"    # simétrica; subtipo em attributes: namoro | noivado | casamento
SIBLING_OF = "irmao_de"       # simétrica
FRIEND_OF = "amigo_de"        # simétrica
PET_OF = "pet_de"             # a é pet de b
COLLEAGUE_OF = "trabalha_com" # simétrica; rótulo opcional (chefe, colega)
RELATED_TO = "relacionado_a"  # a tem relação "label" com b, ainda não estruturada ("sogra" sem saber o caminho)
RELATION_TYPES: tuple[str, ...] = (PARENT_OF, PARTNER_OF, SIBLING_OF, FRIEND_OF, PET_OF, COLLEAGUE_OF, RELATED_TO)
SYMMETRIC: frozenset[str] = frozenset({PARTNER_OF, SIBLING_OF, FRIEND_OF, COLLEAGUE_OF})


@dataclass
class Entity:
    id: int | None
    name: str
    relation: str | None = None  # rótulo em relação ao dono, só para exibição rápida ("pai", "noiva", "dono")
    aliases: list[str] = field(default_factory=list)
    notes: str = ""
    created_at: datetime | None = None
    type: str = "person"
    gender: str | None = None  # "F" | "M" | None
    attributes: dict = field(default_factory=dict)  # atributos estruturados (profissão, aniversário, cidade…)
    is_owner: bool = False
    placeholder: bool = False  # criado por referência ("minha sogra") antes de saber o nome

    @property
    def label(self) -> str:
        return f"{self.name} ({self.relation})" if self.relation else self.name


@dataclass
class Relation:
    id: int | None
    src_id: int
    dst_id: int
    type: str
    label: str | None = None  # para relacionado_a / trabalha_com ("sogra", "chefe")
    attributes: dict = field(default_factory=dict)  # ex.: {"subtipo": "noivado"}
    confidence: float = 0.8
    created_at: datetime | None = None
    source_episode_ids: list[int] = field(default_factory=list)


@dataclass
class Episode:
    id: int | None
    session_id: str
    ts: datetime
    role: str  # "user" | "robot" | "obs"
    text: str
    importance: int = 1
    consolidated: bool = False
    speaker_id: int | None = None  # quem falou (nó), quando se sabe


@dataclass
class Fact:
    id: int | None
    layer: str
    text: str
    kind: str = "fato"
    entity_id: int | None = None  # sujeito do fato
    importance: int = 3  # 1..5
    confidence: float = 0.8
    sensitivity: str = "normal"  # normal | privada (nunca vai para a nuvem)
    status: str = "ativa"  # ativa | superada
    created_at: datetime | None = None
    updated_at: datetime | None = None
    last_accessed_at: datetime | None = None
    access_count: int = 0
    source_episode_ids: list[int] = field(default_factory=list)
    predicate: str | None = None  # atributo estruturado ("profissão", "aniversário", "cidade")
    value: str | None = None
    mentions: list[int] = field(default_factory=list)  # outras pessoas citadas no fato


@dataclass
class Document:
    id: int | None
    kind: str  # "historia" | "resumo"
    title: str
    text: str
    when: str | None = None  # "quando Leo era criança", "em 2015"
    importance: int = 3
    status: str = "ativa"
    created_at: datetime | None = None
    updated_at: datetime | None = None
    source_episode_ids: list[int] = field(default_factory=list)
    entity_ids: list[int] = field(default_factory=list)


@dataclass
class RetrievedFact:
    fact: Fact
    score: float
    components: dict[str, float] = field(default_factory=dict)
    entity: Entity | None = None


@dataclass
class RetrievedDocument:
    document: Document
    score: float
    components: dict[str, float] = field(default_factory=dict)


@dataclass
class RetrievedEpisode:
    episode: Episode
    score: float
