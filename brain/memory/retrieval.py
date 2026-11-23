"""Recuperação (RAG) para uma fala: grafo + vetores + léxico, fundidos por RRF.

Pipeline:
  1. Pessoas citadas: nomes/apelidos e referências relativas ("minha sogra") resolvidas pelo grafo
     a partir de quem fala.
  2. Candidatos: busca vetorial (sqlite-vec) e lexical (FTS5) em fatos E histórias; fatos das pessoas
     citadas entram garantidamente.
  3. Fusão por Reciprocal Rank Fusion (RRF) + bônus de recência, importância, pessoa citada e camada.
  4. Contexto: ficha de cada pessoa citada (atributos, família, fatos) + fatos relevantes + histórias
     + conversas antigas parecidas, dentro de um orçamento de itens.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

from brain.config import Settings
from brain.llm.embedder import Embedder

from .entities import EntityMentions, detect_entities
from .knowledge import KnowledgeBase
from .models import Document, Entity, Fact, RetrievedDocument, RetrievedEpisode, RetrievedFact
from .store import MemoryStore

RRF_K = 60
LAYER_BONUS = {"self": 0.02, "owner": 0.06, "people": 0.06, "life": 0.04, "world": 0.0}
ENTITY_BONUS = 0.25
RECENCY_HALF_LIFE_DAYS = 45.0


@dataclass
class RecallResult:
    query: str
    query_vec: np.ndarray | None  # None: o embedder não respondeu (a busca seguiu só pelas palavras)
    facts: list[RetrievedFact] = field(default_factory=list)
    documents: list[RetrievedDocument] = field(default_factory=list)
    episodes: list[RetrievedEpisode] = field(default_factory=list)
    mentions: EntityMentions = field(default_factory=EntityMentions)
    speaker: Entity | None = None

    @property
    def top_score(self) -> float:
        return max((f.score for f in self.facts), default=0.0)

    @property
    def top_similarity(self) -> float:
        return max([f.components.get("rel", 0.0) for f in self.facts] + [d.components.get("rel", 0.0) for d in self.documents], default=0.0)

    def by_layer(self) -> dict[str, list[RetrievedFact]]:
        out: dict[str, list[RetrievedFact]] = {}
        for rf in self.facts:
            out.setdefault(rf.fact.layer, []).append(rf)
        return out


def _recency(dt: datetime | None, now: datetime) -> float:
    if dt is None:
        return 0.5
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    days = max(0.0, (now - dt).total_seconds() / 86400.0)
    return math.exp(-math.log(2) * days / RECENCY_HALF_LIFE_DAYS)


def _rrf(rankings: list[list[int]]) -> dict[int, float]:
    """Reciprocal Rank Fusion: soma 1/(k+rank) por lista em que o item aparece."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking):
            scores[item] = scores.get(item, 0.0) + 1.0 / (RRF_K + rank + 1)
    return scores


class Recall:
    def __init__(self, store: MemoryStore, embedder: Embedder, settings: Settings, kb: KnowledgeBase | None = None) -> None:
        self.store = store
        self.embedder = embedder
        self.s = settings
        self.kb = kb or KnowledgeBase(store, embedder, settings)
        self.vector_ok = True  # False: os vetores do banco são de outro embedder (brain/memory/reindex.py) — só busca por palavras

    def recall(self, query: str, *, session_id: str | None = None, now: datetime | None = None, top_k: int | None = None,
               speaker: Entity | None = None) -> RecallResult:
        now = now or datetime.now(timezone.utc)
        top_k = top_k or self.s.recall_top_k
        qv = None
        if self.vector_ok:
            try:
                qv = self.embedder.embed([query], kind="query")[0]
            except Exception:  # noqa: BLE001 - embeddings fora do ar (rede, OpenAI): a conversa segue, só com a busca por palavras
                qv = None
        mentions = detect_entities(query, self.store, speaker=speaker)
        result = RecallResult(query=query, query_vec=qv, mentions=mentions, speaker=speaker)

        # --- fatos ----------------------------------------------------------------
        vec_hits = self.store.search_facts_vector(qv, top_n=top_k * 4) if qv is not None else []
        lex_hits = self.store.search_facts_text(query, top_n=top_k * 2)
        sims = {fid: max(0.0, s) for fid, s in vec_hits}
        lex = dict(lex_hits)
        rankings = [[f for f, _ in vec_hits], [f for f, _ in lex_hits]]
        for eid in mentions.ids:  # fatos das pessoas citadas: entram na disputa
            ent_hits = self.store.search_facts_vector(qv, top_n=top_k, entity_id=eid) if qv is not None else []
            rankings.append([f for f, _ in ent_hits])
            for fid, s in ent_hits:
                sims[fid] = max(sims.get(fid, 0.0), max(0.0, s))
        fused = _rrf(rankings)
        if fused:
            facts = {f.id: f for f in self.store.get_facts(fused.keys()) if f.id is not None}
            entities = {e.id: e for e in self.store.list_entities()}
            scored: list[RetrievedFact] = []
            max_rrf = max(fused.values()) or 1.0
            for fid, rrf in fused.items():
                f = facts.get(fid)
                if f is None:
                    continue
                rel = sims.get(fid, 0.0)
                rec = _recency(f.updated_at or f.created_at, now)
                imp = (f.importance - 1) / 4.0
                score = 0.55 * (rrf / max_rrf) + 0.25 * rel + 0.10 * rec + 0.10 * imp + LAYER_BONUS.get(f.layer, 0.0)
                ent = entities.get(f.entity_id) if f.entity_id else None
                mentioned = f.entity_id in mentions.ids or any(m in mentions.ids for m in f.mentions)
                if mentioned:
                    score += ENTITY_BONUS
                # evidência mínima: a fusão por posição sempre põe alguém no topo; só entra quem tem
                # similaridade real, casamento lexical ou é de uma pessoa citada
                if not (mentioned or rel >= self.s.recall_min_score or lex.get(fid, 0.0) > 0):
                    continue
                scored.append(RetrievedFact(fact=f, score=round(score, 4), components={"rel": rel, "lex": lex.get(fid, 0.0), "rec": rec, "imp": imp, "rrf": rrf}, entity=ent))
            scored.sort(key=lambda r: -r.score)
            result.facts = scored[:top_k]
            self.store.touch_facts([r.fact.id for r in result.facts if r.fact.id is not None])

        # --- histórias ---------------------------------------------------------------
        dvec = self.store.search_documents_vector(qv, top_n=6) if qv is not None else []
        dlex = self.store.search_documents_text(query, top_n=6)
        dfused = _rrf([[d for d, _ in dvec], [d for d, _ in dlex]])
        if dfused:
            docs = {d.id: d for d in self.store.get_documents(dfused.keys()) if d.id is not None}
            dsims = {d: max(0.0, s) for d, s in dvec}
            max_rrf = max(dfused.values()) or 1.0
            rd: list[RetrievedDocument] = []
            for did, rrf in dfused.items():
                d = docs.get(did)
                if d is None:
                    continue
                rel = dsims.get(did, 0.0)
                lexical = did in dict(dlex)
                mentioned = bool(mentions.ids & set(d.entity_ids))
                if not (mentioned or rel >= self.s.recall_min_score or lexical):
                    continue
                score = 0.6 * (rrf / max_rrf) + 0.3 * rel + 0.1 * ((d.importance - 1) / 4.0) + (ENTITY_BONUS if mentioned else 0.0)
                rd.append(RetrievedDocument(document=d, score=round(score, 4), components={"rel": rel, "rrf": rrf}))
            rd.sort(key=lambda r: -r.score)
            result.documents = rd[:3]

        # --- conversas antigas parecidas (fora da sessão atual) ----------------------
        ep_hits = self.store.search_episodes_vector(qv, top_n=3, exclude_session=session_id) if qv is not None else []
        if ep_hits:
            eps = {e.id: e for e in self.store.get_episodes([i for i, _ in ep_hits])}
            result.episodes = [RetrievedEpisode(episode=eps[i], score=s) for i, s in ep_hits if i in eps and s >= 0.5]
        return result

    # ------------------------------------------------------------------ contexto
    def format_context(self, result: RecallResult, owner_name: str, max_facts: int = 12, include_private: bool = True) -> str:
        """Bloco de texto para o system prompt: fichas das pessoas citadas, fatos, histórias, conversas."""
        lines: list[str] = []
        shown_facts: set[int] = set()
        viewer = result.speaker
        people = [e for e in result.mentions.entities if e.id is not None]
        if people:
            lines.append("## Pessoas citadas")
            for e in people[:3]:
                lines.append(self.kb.profile(e, viewer=viewer, max_facts=6, max_stories=2, include_private=include_private))
                shown_facts |= {f.id for f in self.store.list_facts(entity_id=e.id, limit=12) if f.id is not None}
        facts = [rf for rf in result.facts if rf.fact.id not in shown_facts and (include_private or rf.fact.sensitivity != "privada")]
        if facts:
            titles = {"self": "Sobre você mesmo", "owner": f"Sobre {owner_name}", "people": "Sobre pessoas da vida dele",
                      "life": "Sobre a vida e a casa", "world": "Coisas que você aprendeu"}
            lines.append("## Memórias relevantes")
            used = 0
            by_layer: dict[str, list[RetrievedFact]] = {}
            for rf in facts:
                by_layer.setdefault(rf.fact.layer, []).append(rf)
            for layer in ("owner", "people", "life", "self", "world"):
                items = by_layer.get(layer)
                if not items:
                    continue
                lines.append(f"### {titles[layer]}")
                for rf in items:
                    if used >= max_facts:
                        break
                    who = f"{rf.entity.name}: " if rf.entity and not rf.entity.is_owner else ""
                    lines.append(f"- {who}{rf.fact.text}")
                    used += 1
        if result.documents:
            lines.append("## Histórias relacionadas")
            for rd in result.documents:
                d = rd.document
                when = f" ({d.when})" if d.when else ""
                lines.append(f"- {d.title}{when}: {d.text[:300]}")
        if result.episodes:
            lines.append("## Conversas anteriores parecidas")
            for re_ in result.episodes:
                day = re_.episode.ts.strftime("%d/%m/%Y")
                lines.append(f"- ({day}) {owner_name} disse: \"{re_.episode.text[:160]}\"")
        return "\n".join(lines)
