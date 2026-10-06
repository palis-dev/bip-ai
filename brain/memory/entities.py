"""Detecção de pessoas citadas numa fala: por nome/apelido e por referência relativa
("minha sogra", "o pai da Larissa"), resolvida pelo grafo a partir de quem está falando.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .graph import WORDS, Kinship, gender_label, parse_relation_word
from .models import Entity
from .store import MemoryStore, fold_text

RELATION_WORDS: dict[str, str] = {k: k for k in WORDS}  # compatibilidade com código antigo

_WORDS_ALT = "|".join(sorted((re.escape(w) for w in [*WORDS, "avó", "vovó", "vó"]), key=len, reverse=True))
# "minha sogra", "meu pai", "a mãe da Larissa", "o pai do Leo", "pai dele"
_REF_RE = re.compile(
    rf"\b(?:(?P<poss>minha|meu|minhas|meus)\s+(?P<rel1>{_WORDS_ALT})\b"
    rf"|(?:[oa]s?\s+)?(?P<rel2>{_WORDS_ALT})\s+(?:d[oa]s?\s+(?P<of>[A-Za-zÀ-ÿ][\w'\-]+)|(?P<pron>dele|dela)))",
    re.IGNORECASE,
)


@dataclass
class EntityMentions:
    entities: list[Entity] = field(default_factory=list)
    unknown_relations: list[str] = field(default_factory=list)  # ex.: "sogra" citada mas sem ninguém no grafo
    references: list[tuple[str, str | None]] = field(default_factory=list)  # (relação, de quem) encontradas

    @property
    def ids(self) -> set[int]:
        return {e.id for e in self.entities if e.id is not None}


def detect_entities(text: str, store: MemoryStore, speaker: Entity | None = None) -> EntityMentions:
    folded = fold_text(text)
    found: dict[int, Entity] = {}
    entities = store.list_entities()
    kin = Kinship(store)
    owner = store.owner()
    anchor_default = speaker or owner

    # nomes e apelidos
    for e in entities:
        if e.placeholder:
            continue
        for n in [e.name, *e.aliases]:
            fn = fold_text(n)
            if len(fn) < 2:
                continue
            if re.search(rf"\b{re.escape(fn)}\b", folded):
                if e.id is not None:
                    found[e.id] = e
                break

    # referências relativas (no texto sem acentos, como as palavras do dicionário)
    mentions = EntityMentions()
    for m in _REF_RE.finditer(folded):
        grp = "rel1" if m.group("rel1") else "rel2"
        rel = (m.group(grp) or "").lower()
        parsed = parse_relation_word(rel)
        if not rel or parsed is None:
            continue
        if parsed[1]:
            rel = gender_label(parsed[0], parsed[1], parsed[2])  # "irma" -> "irmã"
        elif len(folded) == len(text):
            rel = text[m.start(grp):m.end(grp)].lower()  # sem gênero no dicionário: mantém a grafia original ("vó")
        of_name = m.group("of")
        anchor: Entity | None
        if m.group("poss") or m.group("pron") or not of_name:
            anchor = anchor_default
        else:
            anchor = store.find_entity(of_name)
            if anchor is None and owner is not None and fold_text(of_name) == fold_text(owner.name):
                anchor = owner
        mentions.references.append((rel, anchor.name if anchor else of_name))
        # "pai dele/dela": quem é "ele"? usamos a última pessoa citada antes, senão o dono
        if m.group("pron") and found:
            anchor = list(found.values())[-1]
        cands = kin.resolve(anchor.id, rel) if anchor is not None and anchor.id is not None else []
        if not cands and (anchor is None or owner is None or anchor.id == owner.id):
            # legado/sem grafo: pessoa cadastrada só com o rótulo em relação ao dono
            cands = [e.id for e in entities if e.relation and fold_text(e.relation) == fold_text(rel) and e.id is not None]
        if cands:
            for c in cands:
                e = store.get_entity(c)
                if e is not None and e.id is not None:
                    found[e.id] = e
        elif rel not in mentions.unknown_relations:
            mentions.unknown_relations.append(rel)

    mentions.entities = list(found.values())
    return mentions
