"""Grafo de parentesco: rótulos derivados por perspectiva e resolução de referências.

Guardamos só arestas canônicas (pai_mae_de, parceiro_de, irmao_de, amigo_de, pet_de, trabalha_com).
"Sogra", "cunhado", "avó", "tio" não são gravados: são calculados a partir de quem pergunta.
Assim "minha sogra" (dito pelo Leo) e "minha mãe" (dito pela Larissa) apontam para o mesmo nó, e
uma mudança nos dados da Ana aparece para os dois.

Quando alguém cita uma relação que ainda não existe no grafo ("minha sogra" antes de sabermos quem
é a parceira), criamos um nó placeholder ligado por uma aresta estrutural quando o caminho é
conhecido, ou por `relacionado_a` com o rótulo quando não é. `normalize()` tenta depois converter
esses placeholders em estrutura e fundi-los com pessoas reais.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import (
    COLLEAGUE_OF,
    FRIEND_OF,
    PARENT_OF,
    PARTNER_OF,
    PET_OF,
    RELATED_TO,
    SIBLING_OF,
    Entity,
    Relation,
)
from .store import MemoryStore, fold_text

# palavra (sem acento) -> (categoria estrutural, gênero exigido, extra)
# categorias: parent, child, partner, sibling, parent_in_law, sibling_in_law, grandparent, grandchild,
#             uncle_aunt, nephew_niece, cousin, child_in_law, friend, pet, colleague, owner, stepchild
WORDS: dict[str, tuple[str, str | None, str | None]] = {
    "pai": ("parent", "M", None), "mae": ("parent", "F", None),
    "filho": ("child", "M", None), "filha": ("child", "F", None),
    "irmao": ("sibling", "M", None), "irma": ("sibling", "F", None),
    "noivo": ("partner", "M", "noivado"), "noiva": ("partner", "F", "noivado"),
    "marido": ("partner", "M", "casamento"), "esposa": ("partner", "F", "casamento"), "esposo": ("partner", "M", "casamento"),
    "mulher": ("partner", "F", "casamento"),
    "namorado": ("partner", "M", "namoro"), "namorada": ("partner", "F", "namoro"),
    "companheiro": ("partner", "M", None), "companheira": ("partner", "F", None), "parceiro": ("partner", "M", None), "parceira": ("partner", "F", None),
    "sogro": ("parent_in_law", "M", None), "sogra": ("parent_in_law", "F", None),
    "cunhado": ("sibling_in_law", "M", None), "cunhada": ("sibling_in_law", "F", None),
    "avo": ("grandparent", None, None), "avoh": ("grandparent", "F", None), "vovo": ("grandparent", None, None),
    "vovoh": ("grandparent", "F", None), "vo": ("grandparent", None, None),
    "neto": ("grandchild", "M", None), "neta": ("grandchild", "F", None),
    "tio": ("uncle_aunt", "M", None), "tia": ("uncle_aunt", "F", None),
    "sobrinho": ("nephew_niece", "M", None), "sobrinha": ("nephew_niece", "F", None),
    "primo": ("cousin", "M", None), "prima": ("cousin", "F", None),
    "genro": ("child_in_law", "M", None), "nora": ("child_in_law", "F", None),
    "enteado": ("stepchild", "M", None), "enteada": ("stepchild", "F", None),
    "padrasto": ("stepparent", "M", None), "madrasta": ("stepparent", "F", None),
    "amigo": ("friend", "M", None), "amiga": ("friend", "F", None), "melhor amigo": ("friend", "M", None), "melhor amiga": ("friend", "F", None),
    "cachorro": ("pet", "M", None), "cachorra": ("pet", "F", None), "gato": ("pet", "M", None), "gata": ("pet", "F", None), "pet": ("pet", None, None),
    "chefe": ("colleague", None, "chefe"), "colega": ("colleague", None, "colega"), "socio": ("colleague", "M", "sócio"), "socia": ("colleague", "F", "sócia"),
    "dono": ("owner", "M", None), "dona": ("owner", "F", None),
}
# "avó" e "vovó" com acento viram "avo"/"vovo" ao tirar os diacríticos; tratamos o gênero pela forma original
_FEMALE_FORMS = {"avó", "vovó", "vó"}

LABELS: dict[str, tuple[str, str, str]] = {  # categoria -> (M, F, neutro)
    "parent": ("pai", "mãe", "pai/mãe"), "child": ("filho", "filha", "filho(a)"), "sibling": ("irmão", "irmã", "irmão(ã)"),
    "partner": ("parceiro", "parceira", "parceiro(a)"), "parent_in_law": ("sogro", "sogra", "sogro(a)"),
    "sibling_in_law": ("cunhado", "cunhada", "cunhado(a)"), "grandparent": ("avô", "avó", "avô/avó"),
    "grandchild": ("neto", "neta", "neto(a)"), "uncle_aunt": ("tio", "tia", "tio(a)"), "nephew_niece": ("sobrinho", "sobrinha", "sobrinho(a)"),
    "cousin": ("primo", "prima", "primo(a)"), "child_in_law": ("genro", "nora", "genro/nora"), "stepchild": ("enteado", "enteada", "enteado(a)"),
    "stepparent": ("padrasto", "madrasta", "padrasto/madrasta"), "friend": ("amigo", "amiga", "amigo(a)"), "pet": ("pet", "pet", "pet"),
    "colleague": ("colega", "colega", "colega"), "owner": ("dono", "dona", "dono(a)"),
}
PARTNER_LABELS: dict[str, tuple[str, str, str]] = {
    "noivado": ("noivo", "noiva", "noivo(a)"), "casamento": ("marido", "esposa", "cônjuge"), "namoro": ("namorado", "namorada", "namorado(a)"),
}


def parse_relation_word(word: str) -> tuple[str, str | None, str | None] | None:
    """'sogra' -> ('parent_in_law', 'F', None). Aceita acentos e variações."""
    w = word.strip().lower()
    if w in _FEMALE_FORMS:
        return ("grandparent", "F", None)
    folded = fold_text(w)
    if folded in WORDS:
        return WORDS[folded]
    # "melhor amiga", "minha mãe" etc.
    for key in sorted(WORDS, key=len, reverse=True):
        if folded.endswith(" " + key) or folded == key:
            return WORDS[key]
    return None


def gender_label(category: str, gender: str | None, partner_subtype: str | None = None) -> str:
    if category == "partner" and partner_subtype in PARTNER_LABELS:
        m, f, n = PARTNER_LABELS[partner_subtype]
    else:
        m, f, n = LABELS.get(category, (category, category, category))
    return m if gender == "M" else f if gender == "F" else n


@dataclass
class Placement:
    """Como encaixar um nó novo no grafo para que ele seja 'relação R de anchor'."""

    category: str
    gender: str | None
    edges: list[tuple[int | None, str, int | None]]  # (src, type, dst) com None = o nó novo
    subtype: str | None = None
    label: str | None = None  # para relacionado_a


class Kinship:
    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    # ------------------------------------------------------------- vizinhança
    def _rels(self, eid: int, type: str) -> list[Relation]:
        return self.store.relations_of(eid, type)

    def parents(self, eid: int) -> list[int]:
        return [r.src_id for r in self._rels(eid, PARENT_OF) if r.dst_id == eid]

    def children(self, eid: int) -> list[int]:
        return [r.dst_id for r in self._rels(eid, PARENT_OF) if r.src_id == eid]

    def partners(self, eid: int) -> list[int]:
        return [r.dst_id if r.src_id == eid else r.src_id for r in self._rels(eid, PARTNER_OF)]

    def partner_subtype(self, a: int, b: int) -> str | None:
        r = self.store.find_relation(a, PARTNER_OF, b)
        return r.attributes.get("subtipo") if r else None

    def siblings(self, eid: int) -> list[int]:
        out = [r.dst_id if r.src_id == eid else r.src_id for r in self._rels(eid, SIBLING_OF)]
        for p in self.parents(eid):  # irmãos por pai/mãe em comum
            out += [c for c in self.children(p) if c != eid]
        return list(dict.fromkeys(out))

    def friends(self, eid: int) -> list[int]:
        return [r.dst_id if r.src_id == eid else r.src_id for r in self._rels(eid, FRIEND_OF)]

    def pets(self, eid: int) -> list[int]:
        return [r.src_id for r in self._rels(eid, PET_OF) if r.dst_id == eid]

    def colleagues(self, eid: int) -> list[tuple[int, str | None]]:
        return [((r.dst_id if r.src_id == eid else r.src_id), r.label) for r in self._rels(eid, COLLEAGUE_OF)]

    # ------------------------------------------------------ rótulo derivado
    def category(self, x: int, y: int) -> tuple[str | None, str | None]:
        """Categoria de y em relação a x (y é o quê de x?) e subtipo (para parceiros)."""
        if x == y:
            return None, None
        if y in self.parents(x):
            return "parent", None
        if y in self.children(x):
            return "child", None
        if y in self.partners(x):
            return "partner", self.partner_subtype(x, y)
        if y in self.siblings(x):
            return "sibling", None
        partners = self.partners(x)
        for p in partners:
            if y in self.parents(p):
                return "parent_in_law", None
            if y in self.siblings(p):
                return "sibling_in_law", None
            if y in self.children(p) and y not in self.children(x):
                return "stepchild", None
        for s in self.siblings(x):
            if y in self.partners(s):
                return "sibling_in_law", None
            if y in self.children(s):
                return "nephew_niece", None
        for p in self.parents(x):
            if y in self.parents(p):
                return "grandparent", None
            if y in self.siblings(p):
                return "uncle_aunt", None
            for s in self.siblings(p):
                if y in self.partners(s):
                    return "uncle_aunt", None
                if y in self.children(s):
                    return "cousin", None
            if y in self.partners(p) and y not in self.parents(x):
                return "stepparent", None
        for c in self.children(x):
            if y in self.children(c):
                return "grandchild", None
            if y in self.partners(c):
                return "child_in_law", None
        if y in self.friends(x):
            return "friend", None
        if y in self.pets(x):
            return "pet", None
        for cid, label in self.colleagues(x):
            if cid == y:
                return "colleague", label
        for r in self._rels(x, RELATED_TO):
            if r.src_id == x and r.dst_id == y:
                return "related", r.label
        return None, None

    def label(self, x: int, y: int) -> str | None:
        """'mãe', 'sogra', 'cunhado'… de y em relação a x; None se não há caminho conhecido."""
        cat, sub = self.category(x, y)
        if cat is None:
            return None
        ey = self.store.get_entity(y)
        gender = ey.gender if ey else None
        if cat == "related":
            return sub
        if cat == "colleague" and sub:
            return sub
        return gender_label(cat, gender, sub)

    def relatives(self, x: int) -> list[tuple[Entity, str]]:
        """Todos os nós com caminho até x, com o rótulo visto de x."""
        out: list[tuple[Entity, str]] = []
        for e in self.store.list_entities():
            if e.id is None or e.id == x:
                continue
            lab = self.label(x, e.id)
            if lab:
                out.append((e, lab))
        return out

    # ------------------------------------------------- resolução de referência
    def resolve(self, anchor: int, word: str) -> list[int]:
        """Quem é 'word' (ex.: 'sogra') de `anchor`? Lista de candidatos pelo grafo."""
        parsed = parse_relation_word(word)
        if parsed is None:
            return []
        category, gender, subtype = parsed
        return self.resolve_category(anchor, category, gender, subtype)

    def resolve_category(self, anchor: int, category: str, gender: str | None = None, subtype: str | None = None,
                         include_declared: bool = True) -> list[int]:
        if category == "owner":
            o = self.store.owner()
            return [o.id] if o and o.id is not None else []
        cands: list[int] = []
        if category == "parent":
            cands = self.parents(anchor)
        elif category == "child":
            cands = self.children(anchor)
        elif category == "partner":
            cands = self.partners(anchor)
        elif category == "sibling":
            cands = self.siblings(anchor)
        elif category == "parent_in_law":
            cands = [g for p in self.partners(anchor) for g in self.parents(p)]
        elif category == "sibling_in_law":
            cands = [s for p in self.partners(anchor) for s in self.siblings(p)] + [q for s in self.siblings(anchor) for q in self.partners(s)]
        elif category == "grandparent":
            cands = [g for p in self.parents(anchor) for g in self.parents(p)]
        elif category == "grandchild":
            cands = [g for c in self.children(anchor) for g in self.children(c)]
        elif category == "uncle_aunt":
            cands = [t for p in self.parents(anchor) for t in self.siblings(p)]
            cands += [q for p in self.parents(anchor) for t in self.siblings(p) for q in self.partners(t)]
        elif category == "nephew_niece":
            cands = [n for s in self.siblings(anchor) for n in self.children(s)]
        elif category == "cousin":
            cands = [c for p in self.parents(anchor) for t in self.siblings(p) for c in self.children(t)]
        elif category == "child_in_law":
            cands = [q for c in self.children(anchor) for q in self.partners(c)]
        elif category == "stepchild":
            cands = [c for p in self.partners(anchor) for c in self.children(p) if c not in self.children(anchor)]
        elif category == "stepparent":
            cands = [q for p in self.parents(anchor) for q in self.partners(p) if q not in self.parents(anchor)]
        elif category == "friend":
            cands = self.friends(anchor)
        elif category == "pet":
            cands = self.pets(anchor)
        elif category == "colleague":
            cands = [c for c, lab in self.colleagues(anchor) if subtype is None or lab == subtype]
        if include_declared:  # placeholders ligados por relacionado_a com o mesmo rótulo também contam
            for r in self._rels(anchor, RELATED_TO):
                parsed = parse_relation_word(r.label or "")
                if r.src_id == anchor and parsed and parsed[0] == category:
                    cands.append(r.dst_id)
        cands = [c for c in dict.fromkeys(cands) if c != anchor]
        if gender:  # "mãe" nunca é alguém sabidamente homem; quem não tem gênero conhecido continua candidato
            cands = [c for c in cands if (self.store.get_entity(c) or Entity(None, "")).gender in (gender, None)]
        return cands

    def placement(self, anchor: int, word: str) -> Placement | None:
        """Como criar um nó novo que seja 'word' de anchor. None = palavra desconhecida."""
        parsed = parse_relation_word(word)
        if parsed is None:
            return None
        category, gender, subtype = parsed
        new = None
        if category == "parent":
            return Placement(category, gender, [(new, PARENT_OF, anchor)])
        if category == "child":
            return Placement(category, gender, [(anchor, PARENT_OF, new)])
        if category == "partner":
            return Placement(category, gender, [(anchor, PARTNER_OF, new)], subtype=subtype)
        if category == "sibling":
            return Placement(category, gender, [(anchor, SIBLING_OF, new)])
        if category == "friend":
            return Placement(category, gender, [(anchor, FRIEND_OF, new)])
        if category == "pet":
            return Placement(category, gender, [(new, PET_OF, anchor)])
        if category == "colleague":
            return Placement(category, gender, [(anchor, COLLEAGUE_OF, new)], label=subtype)
        if category == "parent_in_law":
            partners = self.partners(anchor)
            if len(partners) == 1:
                return Placement(category, gender, [(new, PARENT_OF, partners[0])])
        if category == "grandparent":
            parents = self.parents(anchor)
            # avó materna/paterna é ambíguo sem mais contexto: só estrutura se houver um único pai/mãe conhecido
            if len(parents) == 1:
                return Placement(category, gender, [(new, PARENT_OF, parents[0])])
        if category == "child_in_law":
            children = self.children(anchor)
            if len(children) == 1:
                return Placement(category, gender, [(children[0], PARTNER_OF, new)])
        if category == "uncle_aunt":
            parents = self.parents(anchor)
            if len(parents) == 1:
                return Placement(category, gender, [(parents[0], SIBLING_OF, new)])
        if category == "nephew_niece":
            sibs = self.siblings(anchor)
            if len(sibs) == 1:
                return Placement(category, gender, [(sibs[0], PARENT_OF, new)])
        # sem caminho estrutural determinável: relação declarada, a estruturar depois
        label = gender_label(category, gender, subtype) if gender or category not in LABELS else word.strip().lower()
        return Placement(category, gender, [(anchor, RELATED_TO, new)], label=label)

    # ------------------------------------------------------------- normalização
    def normalize(self) -> list[str]:
        """Converte relações declaradas (relacionado_a) em estrutura quando o grafo já permite e
        funde placeholders que ocupam a mesma posição que uma pessoa real. Retorna um log."""
        log: list[str] = []
        for r in list(self.store.list_relations()):
            if r.type != RELATED_TO or not r.label:
                continue
            anchor, node = r.src_id, r.dst_id
            parsed = parse_relation_word(r.label)
            if parsed is None:
                continue
            category = parsed[0]
            node_e = self.store.get_entity(node)
            if node_e is None:
                continue
            # alguém real já ocupa esse lugar? (ex.: agora sabemos que Ana é mãe da parceira)
            structural = [c for c in self._structural_candidates(anchor, category, node_e.gender) if c != node]
            if len(structural) == 1 and node_e.placeholder:
                self.store.merge_entities(structural[0], node)
                log.append(f"{node_e.name} fundido com {self.store.get_entity(structural[0]).name}")  # type: ignore[union-attr]
                continue
            pl = self.placement(anchor, r.label)
            if pl and pl.edges and pl.edges[0][1] != RELATED_TO:
                for src, typ, dst in pl.edges:
                    self.store.add_relation(src if src is not None else node, typ, dst if dst is not None else node,
                                            attributes={"subtipo": pl.subtype} if pl.subtype else None, source_episode_ids=r.source_episode_ids)
                self.store.delete_relation(r.id)  # type: ignore[arg-type]
                log.append(f"{node_e.name}: '{r.label}' virou estrutura")
        return log

    def _structural_candidates(self, anchor: int, category: str, gender: str | None = None) -> list[int]:
        """Candidatos só pela estrutura (ignora relacionado_a)."""
        return self.resolve_category(anchor, category, gender, include_declared=False)
