"""Consolidação ("sono"): transforma episódios recentes em conhecimento estruturado.

1. Pega episódios ainda não consolidados e monta a transcrição COM quem falou
   ("Leo:", "Larissa (noiva de Leo):") — "minha mãe" depende de quem disse.
2. Pede ao LLM (modo JSON) pessoas, relações, fatos e histórias.
3. Resolve cada referência de pessoa pelo grafo (KnowledgeBase.resolve_person): nomes viram nós,
   "minha sogra" vira o nó certo (ou um placeholder estruturado), relações viram arestas canônicas.
4. Fatos entram com dedup (atributo por pessoa, similaridade, juiz LLM); histórias viram documentos
   ligados aos participantes.
5. normalize(): estrutura relações declaradas e funde placeholders. Marca os episódios.

Roda a cada N turnos, no /dormir, ou num cron noturno no Pi.
"""

from __future__ import annotations

from contextlib import nullcontext

import json
import re
from dataclasses import dataclass, field

from brain.config import Settings
from brain.llm.client import ChatClient
from brain.llm.embedder import Embedder

from .knowledge import KnowledgeBase, PersonRef
from .models import KINDS, LAYERS, Entity, Episode, Fact
from .store import MemoryStore

EXTRACTION_SYSTEM = """Você é o módulo de memória de um robô de estimação chamado {robot}, que mora com {owner}.
Leia a conversa (cada linha diz QUEM falou) e extraia conhecimento duradouro sobre as pessoas.

Responda SOMENTE com JSON válido:
{{
 "pessoas": [ {{"nome": "Ana", "genero": "F", "relacao": "mãe", "de": "Larissa"}} ],
 "relacoes": [ {{"a": "Ana", "tipo": "pai_mae_de", "b": "Larissa"}}, {{"a": "Leo", "tipo": "parceiro_de", "b": "Larissa", "subtipo": "noivado"}} ],
 "fatos": [ {{"sobre": "Ana", "texto": "Ana é professora.", "atributo": "profissão", "valor": "professora", "tipo": "fato", "importancia": 4, "sensibilidade": "normal", "menciona": ["Larissa"]}} ],
 "historias": [ {{"titulo": "Pescaria no rio", "texto": "Quando Leo era criança, Antônio o levava para pescar no rio aos domingos...", "participantes": ["Antônio", "Leo"], "quando": "infância de Leo", "importancia": 3}} ]
}}

Regras:
- "sobre" e "participantes" podem ser um nome OU uma referência {{"relacao": "sogra", "de": "Leo"}} quando o nome não foi dito.
  Resolva pronomes pelo falante: se Larissa diz "minha mãe", é {{"relacao": "mãe", "de": "Larissa"}}; se Leo diz "minha sogra", é {{"relacao": "sogra", "de": "Leo"}}.
- "tipo" de relação só pode ser: pai_mae_de (a é pai/mãe de b), parceiro_de (subtipo: namoro|noivado|casamento), irmao_de, amigo_de, pet_de (a é pet de b), trabalha_com.
  Relações como sogra, cunhado, avó NÃO são tipos: expresse pela estrutura (sogra = pai_mae_de da parceira) ou deixe só em "pessoas" com "relacao".
- "texto" do fato: frase curta na terceira pessoa, com o nome quando souber. Use "atributo"/"valor" para dados fixos (profissão, aniversário, cidade, idade, apelido, comida favorita, time, hobby).
- "importancia" de 1 (trivial) a 5 (nomes, datas, relações, preferências fortes). "sensibilidade" = "privada" para saúde, dinheiro, documentos, conflitos ou segredos.
- "historias": só narrativas (um acontecimento, uma lembrança); 1 a 3 frases, com quem participou e quando.
- Linhas "(observação de {robot})" são coisas vistas pela câmera: podem virar rotina, nunca descrição física de alguém.
- Não invente. Sem nada memorável: {{"pessoas": [], "relacoes": [], "fatos": [], "historias": []}}."""

JUDGE_SYSTEM = """Você compara dois registros de memória de um robô. Responda SOMENTE com JSON: {"acao": "igual"} ou {"acao": "atualiza"} ou {"acao": "nova"}.
- "igual": dizem a mesma coisa.
- "atualiza": o NOVO corrige ou substitui o ANTIGO (mudou a preferência, o dado ficou desatualizado).
- "nova": são informações diferentes e as duas devem ser mantidas."""


@dataclass
class ConsolidationReport:
    episodes: int = 0
    extracted: int = 0
    inserted: int = 0
    updated: int = 0
    duplicates: int = 0
    stories: int = 0
    relations: int = 0
    new_entities: list[str] = field(default_factory=list)
    merges: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        parts = [f"{self.episodes} episódios -> {self.extracted} fatos: {self.inserted} novos, {self.updated} atualizados, {self.duplicates} repetidos"]
        if self.stories:
            parts.append(f"{self.stories} história(s)")
        if self.relations:
            parts.append(f"{self.relations} relação(ões)")
        if self.new_entities:
            parts.append("pessoas novas: " + ", ".join(self.new_entities))
        if self.merges:
            parts.append("fusões: " + "; ".join(self.merges))
        if self.errors:
            parts.append(f"erros: {len(self.errors)}")
        return "; ".join(parts)


def extract_json(text: str) -> dict | list | None:
    """Acha o primeiro objeto/array JSON dentro de um texto (modelos pequenos às vezes enfeitam)."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = text.find(opener), text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    return None


class Consolidator:
    def __init__(self, store: MemoryStore, embedder: Embedder, llm: ChatClient, settings: Settings, kb: KnowledgeBase | None = None) -> None:
        self.store = store
        self.embedder = embedder
        self.llm = llm
        self.s = settings
        self.kb = kb or KnowledgeBase(store, embedder, settings)
        self.kb.judge = self._judge

    # ------------------------------------------------------------ helpers
    def _speaker_label(self, ep: Episode, owner: Entity) -> str:
        if ep.role == "obs":
            return f"(observação de {self.s.robot_name})"
        if ep.role == "robot":
            return self.s.robot_name
        sp = self.store.get_entity(ep.speaker_id) if ep.speaker_id else None
        if sp is None or sp.is_owner:
            return owner.name
        lab = self.kb.kin.label(owner.id, sp.id) if owner.id and sp.id else None  # type: ignore[arg-type]
        return f"{sp.name} ({lab} de {owner.name})" if lab else sp.name

    def _transcript(self, episodes: list[Episode]) -> str:
        owner = self.kb.ensure_owner()
        return "\n".join(f"[{e.ts.strftime('%d/%m %H:%M')}] {self._speaker_label(e, owner)}: {e.text}" for e in episodes)

    def _judge(self, old: Fact, new_text: str) -> str:
        msgs = [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": f"ANTIGO: {old.text}\nNOVO: {new_text}"}]
        try:
            res = self.llm.chat(msgs, json_mode=True, max_tokens=40, temperature=0.0)
            data = extract_json(res.text)
            action = (data or {}).get("acao", "nova") if isinstance(data, dict) else "nova"
            return action if action in {"igual", "atualiza", "nova"} else "nova"
        except Exception:  # noqa: BLE001
            return "nova"

    def _speaker_of(self, episodes: list[Episode]) -> Entity | None:
        """Falante predominante do lote (para resolver 'minha', 'meu' quando o extrator não disser 'de')."""
        ids = [e.speaker_id for e in episodes if e.role == "user" and e.speaker_id]
        if ids:
            return self.store.get_entity(max(set(ids), key=ids.count))
        return self.kb.ensure_owner()

    # --------------------------------------------------------------- main
    def _messages(self, episodes: list[Episode]) -> list[dict]:
        return [
            {"role": "system", "content": EXTRACTION_SYSTEM.format(robot=self.s.robot_name, owner=self.s.owner_name)},
            {"role": "user", "content": self._transcript(episodes)},
        ]

    def extract(self, episodes: list[Episode]) -> dict:
        return self._extract_from(self._messages(episodes))

    def _extract_from(self, msgs: list[dict]) -> dict:
        res = self.llm.chat(msgs, json_mode=True, max_tokens=1400, temperature=0.1)
        data = extract_json(res.text)
        if isinstance(data, list):  # formato antigo: lista de fatos
            data = {"fatos": data}
        if not isinstance(data, dict):
            return {}
        return data

    def _ref(self, raw, speaker: Entity | None, sources: list[int]) -> Entity | None:
        if isinstance(raw, dict) and raw.get("de") is None and raw.get("relacao") and speaker is not None:
            raw = {**raw, "de": speaker.name}
        return self.kb.resolve_person(PersonRef.parse(raw), speaker=speaker, sources=sources)

    def ingest(self, data: dict, sources: list[int], report: ConsolidationReport) -> None:
        speaker = self._speaker_of(self.store.get_episodes(sources)) if sources else self.kb.ensure_owner()
        before = {e.id for e in self.store.list_entities()}

        for p in data.get("pessoas") or []:
            if not isinstance(p, dict):
                continue
            try:
                self._ref(p, speaker, sources)
            except Exception as exc:  # noqa: BLE001
                report.errors.append(f"pessoa {p}: {exc}")

        for r in data.get("relacoes") or []:
            if not isinstance(r, dict):
                continue
            try:
                a = self._ref(r.get("a"), speaker, sources)
                b = self._ref(r.get("b"), speaker, sources)
                typ = str(r.get("tipo", "")).strip()
                if a is None or b is None or not typ:
                    continue
                rels = self.kb.relate(a, typ, b, subtype=r.get("subtipo") or None, sources=sources)
                report.relations += len(rels)
            except Exception as exc:  # noqa: BLE001
                report.errors.append(f"relação {r}: {exc}")

        for item in data.get("fatos") or []:
            if not isinstance(item, dict) or not item.get("texto"):
                continue
            try:
                self._ingest_fact(item, speaker, sources, report)
            except Exception as exc:  # noqa: BLE001
                report.errors.append(f"fato '{str(item.get('texto'))[:40]}': {exc}")

        for h in data.get("historias") or []:
            if not isinstance(h, dict) or not h.get("texto"):
                continue
            try:
                parts = [self._ref(x, speaker, sources) for x in (h.get("participantes") or [])]
                doc = self.kb.add_story(str(h.get("titulo") or ""), str(h["texto"]), [p for p in parts if p is not None],
                                        when=h.get("quando") or None, importance=int(h.get("importancia", 3) or 3), sources=sources)
                if doc is not None:
                    report.stories += 1
            except Exception as exc:  # noqa: BLE001
                report.errors.append(f"história '{str(h.get('titulo'))[:40]}': {exc}")

        after = {e.id: e for e in self.store.list_entities()}
        report.new_entities += [e.label for eid, e in after.items() if eid not in before and not e.placeholder]

    def _ingest_fact(self, item: dict, speaker: Entity | None, sources: list[int], report: ConsolidationReport) -> None:
        report.extracted += 1
        # formato novo: "sobre"; formato antigo: "pessoa"/"relacao"/"camada"
        subject_raw = item.get("sobre")
        if subject_raw is None and (item.get("pessoa") or item.get("relacao")):
            subject_raw = {"nome": item.get("pessoa"), "relacao": item.get("relacao"), "de": "dono"}
        layer = str(item.get("camada", "")).lower() or None
        subject = self._ref(subject_raw, speaker, sources) if subject_raw else None
        if subject is None and layer == "owner":
            subject = self.kb.ensure_owner()
        if subject is None and layer in (None, "people"):
            layer = "life"
        mentions = [self._ref(m, speaker, sources) for m in (item.get("menciona") or [])]
        kind = str(item.get("tipo", "fato")).lower()
        sensitivity = "privada" if str(item.get("sensibilidade", "normal")).lower().startswith("priv") else "normal"
        try:
            importance = int(item.get("importancia", 3))
        except (TypeError, ValueError):
            importance = 3
        res = self.kb.add_fact(subject, str(item["texto"]), kind=kind if kind in KINDS else "fato",
                               predicate=item.get("atributo") or None, value=str(item["valor"]) if item.get("valor") not in (None, "") else None,
                               importance=importance, sensitivity=sensitivity, mentions=[m for m in mentions if m is not None],
                               layer=layer if layer in LAYERS else None, sources=sources)
        if res.action == "inserido":
            report.inserted += 1
        elif res.action == "atualizado":
            report.updated += 1
        elif res.action == "repetido":
            report.duplicates += 1

    def run(self, session_id: str | None = None, max_episodes: int = 60, *, lock=None) -> ConsolidationReport:
        """Consolida os episódios pendentes. Com `lock` (o cadeado do agente), segura-o só nas leituras/escritas da memória —
        a chamada lenta ao modelo roda solta, para a conversa e o painel não travarem durante o "sono"."""
        guard = lock if lock is not None else nullcontext()
        report = ConsolidationReport()
        with guard:
            episodes = self.store.unconsolidated_episodes(limit=max_episodes, session_id=session_id)
            report.episodes = len(episodes)
            if not episodes:
                return report
            ids = [e.id for e in episodes if e.id is not None]
            transcript_msgs = self._messages(episodes)
        try:
            data = self._extract_from(transcript_msgs)
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"extração: {exc}")
            return report
        texts = [str(i.get("texto")) for i in (data.get("fatos") or []) if isinstance(i, dict) and i.get("texto")]
        texts += [str(h.get("texto")) for h in (data.get("historias") or []) if isinstance(h, dict) and h.get("texto")]
        if texts:
            try:  # fora do cadeado: se os embeddings estão fora do ar, nada é gravado e as falas ficam para o próximo sono
                self.embedder.embed(texts[:64], kind="document")
            except Exception as exc:  # noqa: BLE001
                report.errors.append(f"embeddings indisponíveis — as falas ficam para o próximo sono: {exc}")
                return report
        with guard:
            self.kb.log.clear()
            self.ingest(data, ids, report)
            report.merges += [m for m in self.kb.normalize() if m]
            report.merges += [m for m in self.kb.log if "era " in m or "fundido" in m]
            self.store.mark_consolidated(ids)
        return report

    def remember_now(self, text: str, layer: str = "owner", entity: Entity | None = None, kind: str = "fato", importance: int = 4) -> Fact:
        """Atalho para gravar um fato explicitamente (ex.: comando /lembrar na CLI)."""
        subject = entity if entity is not None else (self.kb.ensure_owner() if layer == "owner" else None)
        res = self.kb.add_fact(subject, text, kind=kind, importance=importance, layer=layer if subject is None else None)
        return res.fact  # type: ignore[return-value]
