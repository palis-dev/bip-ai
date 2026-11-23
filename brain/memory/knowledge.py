"""Base de conhecimento: a fachada que todo mundo usa para escrever e ler sobre pessoas.

Garante a regra de ouro: cada pessoa é UM nó, e tudo sobre ela (atributos, fatos, histórias, rostos,
relações) pende desse nó. Referências relativas ("minha sogra", "o pai da Larissa") são resolvidas
pelo grafo a partir de quem está falando; quando ainda não dá para saber quem é, nasce um placeholder
que depois é fundido com a pessoa real.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Iterable

import numpy as np

from brain.config import Settings
from brain.llm.embedder import Embedder

from .graph import LABELS, Kinship, Placement, gender_label, parse_relation_word
from .models import (
    KINDS,
    LAYERS,
    PARENT_OF,
    PARTNER_OF,
    RELATED_TO,
    RELATION_TYPES,
    SIBLING_OF,
    SYMMETRIC,
    Document,
    Entity,
    Fact,
    Relation,
)
from .store import MemoryStore, fold_text

# atributos estruturados reconhecidos (vão para a ficha da pessoa)
ATTRIBUTE_KEYS = {
    "profissao": "profissão", "profissão": "profissão", "trabalho": "profissão", "ocupacao": "profissão",
    "aniversario": "aniversário", "aniversário": "aniversário", "nascimento": "aniversário",
    "idade": "idade", "cidade": "cidade", "mora": "cidade", "onde mora": "cidade", "apelido": "apelido",
    "telefone": "telefone", "comida favorita": "comida favorita", "time": "time", "hobby": "hobby", "signo": "signo",
}
_SELF_WORDS = {"eu", "mim", "me", "meu", "minha", "proprio", "própria", "própria pessoa", "quem fala", "falante", ""}
_MALE_A = {"luca", "joshua", "nicola", "jonata", "juca", "zeca", "andrea", "mustafa", "isaia"}

DUP_THRESHOLD = 0.92
JUDGE_THRESHOLD = 0.78


def guess_gender(name: str) -> str | None:
    n = fold_text(name.split()[0]) if name.strip() else ""
    if not n:
        return None
    if n in _MALE_A:
        return "M"
    if n.endswith("a") or n.endswith("ah"):
        return "F"
    if n.endswith("o") or n.endswith("os"):
        return "M"
    return None


@dataclass
class PersonRef:
    """Como o extrator/ferramentas se referem a alguém: por nome e/ou por relação com outra pessoa."""

    name: str | None = None
    relation: str | None = None  # "mãe", "sogra", "noiva"…
    of: str | None = None  # de quem: nome, ou None/"eu" = quem está falando
    gender: str | None = None

    @classmethod
    def parse(cls, raw) -> PersonRef | None:
        if raw is None:
            return None
        if isinstance(raw, str):
            raw = raw.strip()
            if not raw:
                return None
            m = re.match(r"^(?:minha|meu|a|o)?\s*(?P<rel>[\wãõáéíóúâêôç ]+?)\s+(?:d[oa]\s+)?(?P<of>[A-ZÀ-Ý][\wÀ-ÿ]+)$", raw)
            if m and parse_relation_word(m.group("rel")):
                return cls(relation=m.group("rel").strip(), of=m.group("of"))
            m = re.match(r"^(?:minha|meu)\s+(?P<rel>[\wãõáéíóúâêôç ]+)$", raw, re.IGNORECASE)
            if m and parse_relation_word(m.group("rel")):
                return cls(relation=m.group("rel").strip())
            return cls(name=raw)
        if isinstance(raw, dict):
            name = (raw.get("nome") or raw.get("name") or "").strip() or None
            rel = (raw.get("relacao") or raw.get("relação") or raw.get("relation") or "").strip() or None
            of = (raw.get("de") or raw.get("of") or "").strip() or None
            gender = raw.get("genero") or raw.get("gênero") or raw.get("gender")
            if name and name.lower() in ("null", "none"):
                name = None
            return cls(name=name, relation=rel, of=of, gender=gender) if (name or rel) else None
        return None


@dataclass
class IngestResult:
    action: str  # inserido | atualizado | repetido | ignorado
    fact: Fact | None = None
    note: str = ""


JudgeFn = Callable[[Fact, str], str]  # (fato antigo, texto novo) -> "igual" | "atualiza" | "nova"


class KnowledgeBase:
    def __init__(self, store: MemoryStore, embedder: Embedder, settings: Settings, judge: JudgeFn | None = None) -> None:
        self.store = store
        self.embedder = embedder
        self.s = settings
        self.kin = Kinship(store)
        self.judge = judge
        self.log: list[str] = []

    # ------------------------------------------------------------------ dono
    def ensure_owner(self) -> Entity:
        owner = self.store.owner()
        if owner is None:
            existing = self.store.find_entity(self.s.owner_name)
            if existing is not None:
                owner = self.store.update_entity(existing.id, is_owner=True, relation="dono", placeholder=False)  # type: ignore[arg-type]
            else:
                owner = self.store.add_entity(self.s.owner_name, relation="dono", gender=guess_gender(self.s.owner_name), is_owner=True)
        # fatos da camada owner sem sujeito passam a pendurar no nó do dono
        with self.store.conn:
            self.store.conn.execute("UPDATE facts SET entity_id=? WHERE layer='owner' AND entity_id IS NULL", (owner.id,))
        # legado: pessoas cadastradas só com o rótulo ("pai", "noiva") ganham a aresta no grafo
        for e in self.store.list_entities():
            if e.id is None or e.is_owner or not e.relation or e.relation == "dono":
                continue
            if not self.store.relations_of(e.id) and parse_relation_word(e.relation):
                self._place(e, owner, e.relation)
        return owner

    def is_owner_name(self, name: str) -> bool:
        cands = [self.s.owner_name, *[a.strip() for a in self.s.owner_aliases.split(",") if a.strip()]]
        n = fold_text(name)
        return any(fold_text(c) and (n == fold_text(c) or n.startswith(fold_text(c)) or fold_text(c).startswith(n)) for c in cands)

    # --------------------------------------------------------------- pessoas
    def _anchor(self, of: str | None, speaker: Entity | None) -> Entity | None:
        if of is None or fold_text(of) in _SELF_WORDS:
            return speaker or self.ensure_owner()
        if fold_text(of) in ("dono", "dona") or self.is_owner_name(of):
            return self.ensure_owner()
        if speaker is not None and fold_text(of) in {fold_text(speaker.name), *[fold_text(a) for a in speaker.aliases]}:
            return speaker
        return self.store.find_entity(of)

    def resolve_person(self, ref: PersonRef | dict | str | None, speaker: Entity | None = None, *, create: bool = True,
                       sources: Iterable[int] = ()) -> Entity | None:
        """Nome e/ou relação -> nó. Cria quando não existe (placeholder se só houver a relação)."""
        ref = PersonRef.parse(ref) if not isinstance(ref, PersonRef) else ref
        if ref is None:
            return None
        sources = list(sources)
        if ref.name and self.is_owner_name(ref.name):
            return self.ensure_owner()
        if ref.name and fold_text(ref.name) in _SELF_WORDS and speaker is not None:
            return speaker
        anchor = self._anchor(ref.of, speaker) if ref.relation else None
        parsed = parse_relation_word(ref.relation) if ref.relation else None
        rel_gender = parsed[1] if parsed else None
        gender = ref.gender or rel_gender or (guess_gender(ref.name) if ref.name else None)

        # 1) pela relação a partir de alguém conhecido
        if anchor is not None and anchor.id is not None and ref.relation and parsed:
            cands = [self.store.get_entity(c) for c in self.kin.resolve(anchor.id, ref.relation)]
            cands = [c for c in cands if c is not None]
            if ref.name:
                for c in cands:
                    if self._same_name(c, ref.name):
                        return self._fill(c, gender)
                placeholders = [c for c in cands if c.placeholder]
                if len(placeholders) == 1:
                    ph = placeholders[0]
                    return self.store.update_entity(ph.id, name=ref.name, gender=gender, placeholder=False)  # type: ignore[arg-type]
            else:
                real = [c for c in cands if not c.placeholder]
                if len(cands) == 1:
                    return cands[0]
                if len(real) == 1:
                    return real[0]
                if len(real) > 1:
                    self.log.append(f"referência ambígua: {ref.relation} de {anchor.name} ({', '.join(c.name for c in real)})")
                    return real[0]
                if cands:
                    return cands[0]

        # 2) pelo nome
        if ref.name:
            matches = self.store.find_entities(ref.name)
            if matches:
                if anchor is not None and ref.relation:
                    fits = [m for m in matches if m.id in self.kin.resolve(anchor.id, ref.relation)]  # type: ignore[arg-type]
                    chosen = fits[0] if fits else next((m for m in matches if not m.placeholder), matches[0])
                    if not fits:
                        self._place(chosen, anchor, ref.relation, sources)
                        chosen = self.store.get_entity(chosen.id) or chosen  # type: ignore[arg-type]
                else:
                    chosen = next((m for m in matches if not m.placeholder), matches[0])
                return self._fill(chosen, gender)
            if not create:
                return None
            e = self.store.add_entity(ref.name, gender=gender)
            if anchor is not None and ref.relation:
                self._place(e, anchor, ref.relation, sources)
                e = self.store.get_entity(e.id) or e  # type: ignore[arg-type]
            self.log.append(f"nova pessoa: {e.name}")
            return e

        # 3) só a relação ("minha sogra") -> placeholder estruturado
        if anchor is not None and anchor.id is not None and ref.relation and parsed and create:
            label = gender_label(parsed[0], gender, parsed[2])
            name = f"{label[0].upper()}{label[1:]} de {anchor.name}"
            e = self.store.add_entity(name, gender=gender, placeholder=True)
            self._place(e, anchor, ref.relation, sources)
            self.log.append(f"placeholder: {name}")
            return self.store.get_entity(e.id) or e  # type: ignore[arg-type]
        return None

    def _same_name(self, e: Entity, name: str) -> bool:
        n = fold_text(name)
        return fold_text(e.name) == n or any(fold_text(a) == n for a in e.aliases)

    def _fill(self, e: Entity, gender: str | None) -> Entity:
        if gender and not e.gender:
            return self.store.update_entity(e.id, gender=gender)  # type: ignore[arg-type]
        return e

    def _place(self, e: Entity, anchor: Entity, word: str, sources: Iterable[int] = ()) -> list[Relation]:
        """Liga `e` como 'word' de `anchor`, fundindo placeholders que já ocupavam a posição."""
        if e.id is None or anchor.id is None or e.id == anchor.id:
            return []
        pl = self.kin.placement(anchor.id, word)
        if pl is None:
            return []
        if pl.gender and not e.gender:
            e = self.store.update_entity(e.id, gender=pl.gender)
        if pl.edges and pl.edges[0][1] != RELATED_TO:
            for ph_id in self.kin.resolve_category(anchor.id, pl.category, pl.gender, pl.subtype):
                ph = self.store.get_entity(ph_id)
                if ph and ph.placeholder and ph.id != e.id:
                    self.store.merge_entities(e.id, ph.id)
                    self.log.append(f"{ph.name} era {e.name}")
        rels = []
        for src, typ, dst in pl.edges:
            attrs = {"subtipo": pl.subtype} if pl.subtype else None
            rels.append(self.store.add_relation(src if src is not None else e.id, typ, dst if dst is not None else e.id,
                                                label=pl.label if typ in (RELATED_TO,) or pl.label else None,
                                                attributes=attrs, source_episode_ids=sources))
            self._infer(typ, src if src is not None else e.id, dst if dst is not None else e.id, sources)
        if anchor.is_owner and not e.relation:
            self.store.update_entity(e.id, relation=self.kin.label(anchor.id, e.id))
        return rels

    def _infer(self, typ: str, src: int, dst: int, sources: Iterable[int] = ()) -> None:
        """Inferências de senso comum, com confiança menor (0.6):
        irmãos compartilham os pais conhecidos; um pai/mãe novo de alguém também é dos irmãos declarados."""
        sources = list(sources)
        if typ == SIBLING_OF:
            for a, b in ((src, dst), (dst, src)):
                for parent in self.kin.parents(b):
                    if parent not in self.kin.parents(a) and parent != a:
                        self.store.add_relation(parent, PARENT_OF, a, confidence=0.6, source_episode_ids=sources)
        elif typ == PARENT_OF:
            explicit_sibs = [r.dst_id if r.src_id == dst else r.src_id for r in self.store.relations_of(dst, SIBLING_OF)]
            for sib in explicit_sibs:
                if src not in self.kin.parents(sib) and sib != src:
                    self.store.add_relation(src, PARENT_OF, sib, confidence=0.6, source_episode_ids=sources)

    def person(self, name: str, *, gender: str | None = None, relation_to_owner: str | None = None, sources: Iterable[int] = ()) -> Entity:
        """Atalho: pessoa por nome, opcionalmente posicionada em relação ao dono."""
        if relation_to_owner:
            return self.resolve_person(PersonRef(name=name, relation=relation_to_owner, of="dono", gender=gender), sources=sources)  # type: ignore[return-value]
        return self.resolve_person(PersonRef(name=name, gender=gender), sources=sources)  # type: ignore[return-value]

    def relate(self, a: Entity, how: str, b: Entity, *, subtype: str | None = None, sources: Iterable[int] = ()) -> list[Relation]:
        """`a` é `how` de `b`: how pode ser um tipo canônico (pai_mae_de) ou uma palavra (mãe, noiva, amigo)."""
        if a.id is None or b.id is None or a.id == b.id:
            return []
        if how in RELATION_TYPES:
            attrs = {"subtipo": subtype} if subtype else None
            rel = self.store.add_relation(a.id, how, b.id, attributes=attrs, source_episode_ids=sources)
            self._infer(how, a.id, b.id, sources)
            self._refresh_owner_labels(a, b)
            return [rel]
        rels = self._place(a, b, how, sources)
        self._refresh_owner_labels(a, b)
        return rels

    def _refresh_owner_labels(self, *ents: Entity) -> None:
        owner = self.store.owner()
        if owner is None or owner.id is None:
            return
        for e in ents:
            if e.id is not None and e.id != owner.id:
                lab = self.kin.label(owner.id, e.id)
                if lab:
                    self.store.update_entity(e.id, relation=lab) if (self.store.get_entity(e.id) or e).relation != lab else None

    def label_for(self, viewer: Entity | None, target: Entity) -> str | None:
        """Como `viewer` chamaria `target` ('sogra', 'mãe'…); None se não há caminho."""
        if viewer is None or viewer.id is None or target.id is None:
            return None
        return self.kin.label(viewer.id, target.id)

    # ------------------------------------------------------------------ fatos
    def layer_for(self, subject: Entity | None, default: str = "life") -> str:
        if subject is None:
            return default if default in LAYERS else "life"
        if subject.is_owner:
            return "owner"
        return "people" if subject.type == "person" or subject.type == "pet" else "life"

    def add_fact(self, subject: Entity | None, text: str, *, kind: str = "fato", predicate: str | None = None,
                 value: str | None = None, importance: int = 3, sensitivity: str = "normal",
                 mentions: Iterable[Entity] = (), layer: str | None = None, sources: Iterable[int] = ()) -> IngestResult:
        text = " ".join(text.split())
        if len(text) < 4:
            return IngestResult("ignorado", note="texto curto demais")
        kind = kind if kind in KINDS else "fato"
        layer = layer if layer in LAYERS else self.layer_for(subject)
        sources = list(sources)
        importance = max(1, min(5, int(importance)))
        mention_ids = [m.id for m in mentions if m.id is not None and (subject is None or m.id != subject.id)]
        predicate = ATTRIBUTE_KEYS.get(fold_text(predicate), predicate.strip().lower()) if predicate else None

        # atributo estruturado: um valor por (pessoa, atributo) -> atualiza no lugar
        if subject is not None and predicate:
            current = self.store.list_facts(entity_id=subject.id, predicate=predicate, limit=5)
            same = [f for f in current if fold_text(f.value or "") == fold_text(value or "") and value]
            if same:
                self.store.confirm_fact(same[0].id, sources)  # type: ignore[arg-type]
                return IngestResult("repetido", same[0])
            vec = self.embedder.embed([text], kind="document")[0]  # antes de mexer no banco: se falhar, nada muda
            for old in current:
                self.store.supersede_fact(old.id)  # type: ignore[arg-type]
            self.store.update_entity(subject.id, attributes={predicate: value} if value else None)  # type: ignore[arg-type]
            fact = Fact(id=None, layer=layer, text=text, kind=kind, entity_id=subject.id, importance=importance,
                        sensitivity=sensitivity, source_episode_ids=sources, predicate=predicate, value=value, mentions=mention_ids)
            self.store.add_fact(fact, vec)
            return IngestResult("atualizado" if current else "inserido", fact)

        vec = self.embedder.embed([text], kind="document")[0]
        nearest = self.store.search_facts_vector(vec, top_n=1, entity_id=subject.id if subject else None,
                                                 layers=None if subject else [layer])
        if nearest:
            fid, sim = nearest[0]
            old = self.store.get_fact(fid)
            if old is not None:
                if sim >= DUP_THRESHOLD:
                    self.store.confirm_fact(fid, sources)
                    return IngestResult("repetido", old)
                if sim >= JUDGE_THRESHOLD and self.judge is not None:
                    verdict = self.judge(old, text)
                    if verdict == "igual":
                        self.store.confirm_fact(fid, sources)
                        return IngestResult("repetido", old)
                    if verdict == "atualiza":
                        self.store.supersede_fact(fid)
                        fact = Fact(id=None, layer=layer, text=text, kind=kind, entity_id=subject.id if subject else None,
                                    importance=max(importance, old.importance), sensitivity=sensitivity,
                                    source_episode_ids=sources, mentions=mention_ids)
                        self.store.add_fact(fact, vec)
                        return IngestResult("atualizado", fact)
        fact = Fact(id=None, layer=layer, text=text, kind=kind, entity_id=subject.id if subject else None, importance=importance,
                    sensitivity=sensitivity, source_episode_ids=sources, mentions=mention_ids)
        self.store.add_fact(fact, vec)
        return IngestResult("inserido", fact)

    # -------------------------------------------------------------- histórias
    def add_story(self, title: str, text: str, participants: Iterable[Entity], *, when: str | None = None,
                  importance: int = 3, kind: str = "historia", sources: Iterable[int] = ()) -> Document | None:
        text = " ".join(text.split())
        if len(text) < 20:
            return None
        ids = [p.id for p in participants if p.id is not None]
        vec = self.embedder.embed([f"{title}. {text}"], kind="document")[0]
        near = self.store.search_documents_vector(vec, top_n=1)
        if near and near[0][1] >= DUP_THRESHOLD:
            return self.store.get_document(near[0][0])
        doc = Document(id=None, kind=kind, title=title.strip() or text[:40], text=text, when=when, importance=max(1, min(5, int(importance))),
                       source_episode_ids=list(sources), entity_ids=ids)
        return self.store.add_document(doc, vec)

    # ------------------------------------------------------------------ fichas
    def profile(self, entity: Entity, *, viewer: Entity | None = None, max_facts: int = 12, max_stories: int = 3,
                include_private: bool = True) -> str:
        """Ficha da pessoa: quem é (em relação ao dono e a quem pergunta), atributos, família, fatos, histórias."""
        if entity.id is not None:
            entity = self.store.get_entity(entity.id) or entity  # sempre o estado atual
        owner = self.store.owner()
        header = entity.name
        tags: list[str] = []
        if entity.is_owner:
            tags.append("dono")
        else:
            if owner and owner.id is not None and entity.id is not None:
                lab = self.kin.label(owner.id, entity.id)
                if lab:
                    tags.append(f"{lab} de {owner.name}")
            if viewer is not None and viewer.id is not None and entity.id is not None and (owner is None or viewer.id != owner.id):
                lab = self.kin.label(viewer.id, entity.id)
                if lab:
                    tags.append(f"{lab} de {viewer.name}")
        if entity.placeholder:
            tags.append("nome ainda desconhecido")
        lines = [f"### {header}" + (f" ({' · '.join(tags)})" if tags else "")]
        if entity.aliases:
            lines.append(f"- também chamado(a) de: {', '.join(entity.aliases)}")
        if entity.attributes:
            lines.append("- " + " · ".join(f"{k}: {v}" for k, v in entity.attributes.items()))
        if entity.id is not None:
            rels = []
            for other, lab in self.kin.relatives(entity.id):
                rels.append(f"{other.name} ({lab})")
            if rels:
                lines.append("- relações: " + ", ".join(rels[:12]))
            facts = [f for f in self.store.list_facts(entity_id=entity.id, limit=max_facts * 2) if include_private or f.sensitivity != "privada"]
            facts = [f for f in facts if not f.predicate][:max_facts]  # atributos já estão acima
            for f in facts:
                lines.append(f"- {f.text}")
            stories = self.store.list_documents(entity_id=entity.id, kind="historia", limit=max_stories)
            if stories:
                lines.append("- histórias: " + "; ".join(f"{d.title}" + (f" ({d.when})" if d.when else "") for d in stories))
        return "\n".join(lines)

    def family_tree(self, root: Entity | None = None) -> str:
        root = root or self.store.owner()
        if root is None or root.id is None:
            return "ninguém cadastrado ainda"
        groups: dict[str, list[str]] = {}
        order = ["partner", "parent", "sibling", "child", "parent_in_law", "sibling_in_law", "grandparent", "grandchild",
                 "uncle_aunt", "cousin", "nephew_niece", "child_in_law", "stepparent", "stepchild", "friend", "pet", "colleague", "related"]
        titles = {"partner": "parceiro(a)", "parent": "pais", "sibling": "irmãos", "child": "filhos", "parent_in_law": "sogros",
                  "sibling_in_law": "cunhados", "grandparent": "avós", "grandchild": "netos", "uncle_aunt": "tios", "cousin": "primos",
                  "nephew_niece": "sobrinhos", "child_in_law": "genros/noras", "stepparent": "padrasto/madrasta", "stepchild": "enteados",
                  "friend": "amigos", "pet": "pets", "colleague": "trabalho", "related": "outras relações"}
        for e in self.store.list_entities():
            if e.id is None or e.id == root.id:
                continue
            cat, sub = self.kin.category(root.id, e.id)
            if cat is None:
                continue
            lab = self.kin.label(root.id, e.id) or cat
            name = e.name + (" (nome desconhecido)" if e.placeholder else "")
            groups.setdefault(cat, []).append(f"{name} — {lab}")
        lines = [f"## Família e pessoas de {root.name}"]
        for cat in order:
            if cat in groups:
                lines.append(f"- {titles[cat]}: " + "; ".join(groups[cat]))
        unplaced = [e.name for e in self.store.list_entities() if e.id != root.id and self.kin.category(root.id, e.id)[0] is None]  # type: ignore[arg-type]
        if unplaced:
            lines.append("- sem relação conhecida: " + ", ".join(unplaced))
        return "\n".join(lines)

    # ------------------------------------------------------------- manutenção
    def normalize(self) -> list[str]:
        """Estrutura relações declaradas e funde placeholders (chamar depois de cada consolidação)."""
        log = self.kin.normalize()
        # placeholders iguais na mesma posição (ex.: dois "Mãe de Larissa") -> um só
        seen: dict[tuple, int] = {}
        for e in self.store.list_entities():
            if not e.placeholder or e.id is None:
                continue
            rels = self.store.relations_of(e.id)
            key = tuple(sorted((r.type, r.src_id if r.src_id != e.id else -1, r.dst_id if r.dst_id != e.id else -1, r.label or "") for r in rels))
            key = (e.gender, *key)
            if key in seen and rels:
                self.store.merge_entities(seen[key], e.id)
                log.append(f"placeholder duplicado fundido: {e.name}")
            else:
                seen[key] = e.id
        self._refresh_owner_labels(*self.store.list_entities())
        self.log.extend(log)
        return log
