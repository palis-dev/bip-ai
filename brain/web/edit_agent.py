"""O agente de edição por voz do painel ("Editar por voz" na tela Cérebro e "Adicionar restrição" na Família).

Dois caminhos, as mesmas ferramentas:
  1. OpenAI Realtime no navegador (WebRTC): o servidor cria um client secret efêmero com as instruções e
     as ferramentas abaixo; o navegador conversa por voz e manda cada chamada de ferramenta para
     POST /api/brain/edit-agent/tool, que executa aqui, no cérebro local.
  2. Sem chave da OpenAI (ou offline): o navegador transcreve com a Web Speech API e manda o texto para
     POST /api/brain/edit-agent/text; o LLM local (Qwen) escolhe as ferramentas em JSON. Se nem o LLM
     responder, um interpretador por regras cobre os pedidos mais comuns ("apaga o fato 12",
     "muda para ...", "adiciona a regra ...").

O agente sabe o que está na tela: a busca atual e os itens mostrados entram nas instruções com seus ids.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from brain.core.agent import Agent
from brain.memory.consolidation import extract_json
from brain.memory.models import Fact
from brain.memory.store import fold_text
from brain.profile import PERSONALITIES, VOICES

EDIT_TOOLS: list[dict] = [
    {"type": "function", "name": "buscar",
     "description": "Procura na memória do robô (pessoas, fatos, histórias) e devolve os itens com seus ids. Use quando a pessoa citar algo que não está na tela.",
     "parameters": {"type": "object", "properties": {"consulta": {"type": "string"}}, "required": ["consulta"]}},
    {"type": "function", "name": "ficha",
     "description": "Tudo que o robô sabe sobre uma pessoa (atributos, família, fatos com ids, histórias).",
     "parameters": {"type": "object", "properties": {"pessoa": {"type": "string", "description": "nome ou referência ('minha vó')"}}, "required": ["pessoa"]}},
    {"type": "function", "name": "atualizar_fato",
     "description": "Corrige o texto de um fato existente (ex.: 'minha vó foi pra SP' -> atualizar a cidade). Mantém o histórico.",
     "parameters": {"type": "object", "properties": {
         "id": {"type": "integer"}, "texto": {"type": "string", "description": "texto novo, frase curta na terceira pessoa"},
         "importancia": {"type": "integer", "description": "1 a 5, opcional"}, "privado": {"type": "boolean"}},
         "required": ["id", "texto"]}},
    {"type": "function", "name": "apagar_fato",
     "description": "Apaga um fato errado ou que a pessoa não quer que o robô guarde.",
     "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}},
    {"type": "function", "name": "criar_fato",
     "description": "Guarda um fato novo sobre alguém. Dados fixos (cidade, profissão, aniversário, idade) vão em atributo/valor e substituem o valor antigo automaticamente.",
     "parameters": {"type": "object", "properties": {
         "texto": {"type": "string"}, "sobre": {"type": "string", "description": "nome ou referência; 'eu' = o dono"},
         "atributo": {"type": "string"}, "valor": {"type": "string"}, "privado": {"type": "boolean"}},
         "required": ["texto", "sobre"]}},
    {"type": "function", "name": "atualizar_historia",
     "description": "Edita uma história guardada (título, texto ou quando aconteceu).",
     "parameters": {"type": "object", "properties": {"id": {"type": "integer"}, "titulo": {"type": "string"}, "texto": {"type": "string"}, "quando": {"type": "string"}},
                    "required": ["id"]}},
    {"type": "function", "name": "apagar_historia",
     "description": "Apaga uma história.",
     "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}},
    {"type": "function", "name": "criar_historia",
     "description": "Guarda uma história nova ligada às pessoas envolvidas.",
     "parameters": {"type": "object", "properties": {"titulo": {"type": "string"}, "texto": {"type": "string"},
                                                     "participantes": {"type": "array", "items": {"type": "string"}}, "quando": {"type": "string"}},
                    "required": ["titulo", "texto", "participantes"]}},
    {"type": "function", "name": "atualizar_pessoa",
     "description": "Corrige dados de uma pessoa: nome, gênero, atributos (cidade, profissão, apelido...).",
     "parameters": {"type": "object", "properties": {
         "pessoa": {"type": "string"}, "nome_novo": {"type": "string"}, "genero": {"type": "string", "enum": ["F", "M"]},
         "atributos": {"type": "object", "additionalProperties": {"type": "string"}}},
         "required": ["pessoa"]}},
    {"type": "function", "name": "relacionar",
     "description": "Registra parentesco: 'a Ana é mãe da Larissa'. Sogra, avó, cunhado etc. são deduzidos.",
     "parameters": {"type": "object", "properties": {"a": {"type": "string"}, "relacao": {"type": "string"}, "b": {"type": "string"}}, "required": ["a", "relacao", "b"]}},
    {"type": "function", "name": "definir_idade",
     "description": "Define a idade de alguém. Crianças (até a idade limite) entram no modo criança automaticamente.",
     "parameters": {"type": "object", "properties": {"pessoa": {"type": "string"}, "idade": {"type": "integer"}}, "required": ["pessoa", "idade"]}},
    {"type": "function", "name": "listar_restricoes",
     "description": "Lista as restrições parentais ativas (com ids) e as crianças da casa.",
     "parameters": {"type": "object", "properties": {}}},
    {"type": "function", "name": "adicionar_restricao",
     "description": "Adiciona uma restrição parental dita pelos pais ('não fale de videogame depois das 21h com o Pedro'). O sistema classifica em tema/horário/tempo/linguagem.",
     "parameters": {"type": "object", "properties": {"regra": {"type": "string"}, "crianca": {"type": "string", "description": "nome; vazio = todas as crianças"}}, "required": ["regra"]}},
    {"type": "function", "name": "remover_restricao",
     "description": "Remove (ou desativa) uma restrição parental pelo id.",
     "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}},
    {"type": "function", "name": "ajustar_personalidade",
     "description": "Muda o perfil do robô: personalidade (curioso, carinhoso, brincalhao, sereno, sabio, energetico), humanidade 0-100, inteligência 0-100 (quanto usa a OpenAI), voz (marin, coral, sage, cedar, ash...), velocidade 0.5-1.5, verbosidade 0-100 ou instruções livres.",
     "parameters": {"type": "object", "properties": {
         "personalidade": {"type": "string"}, "humanidade": {"type": "integer"}, "inteligencia": {"type": "integer"}, "voz": {"type": "string"},
         "velocidade": {"type": "number"}, "verbosidade": {"type": "integer"}, "instrucoes": {"type": "string"}}}},
]
TOOL_NAMES = {t["name"] for t in EDIT_TOOLS}
MUTATING = {"atualizar_fato", "apagar_fato", "criar_fato", "atualizar_historia", "apagar_historia", "criar_historia", "atualizar_pessoa",
            "relacionar", "definir_idade", "adicionar_restricao", "remover_restricao", "ajustar_personalidade"}


@dataclass
class Focus:
    """O que está na tela do painel quando a pessoa abre o agente."""

    mode: str = "brain"  # brain | parental
    query: str = ""
    fact_ids: list[int] = field(default_factory=list)
    story_ids: list[int] = field(default_factory=list)
    person_ids: list[int] = field(default_factory=list)
    child_id: int | None = None

    @classmethod
    def parse(cls, raw: dict | None) -> Focus:
        raw = raw or {}

        def ints(v) -> list[int]:
            out = []
            for x in v or []:
                try:
                    out.append(int(x))
                except (TypeError, ValueError):
                    pass
            return out[:40]

        child = raw.get("child_id")
        return cls(mode=str(raw.get("mode") or "brain"), query=str(raw.get("query") or "")[:200], fact_ids=ints(raw.get("fact_ids")),
                   story_ids=ints(raw.get("story_ids")), person_ids=ints(raw.get("person_ids")),
                   child_id=int(child) if isinstance(child, (int, str)) and str(child).isdigit() else None)


def _fact_line(agent: Agent, f: Fact, entities: dict) -> str:
    who = entities[f.entity_id].name if f.entity_id in entities else "a casa"
    attr = f" [{f.predicate}={f.value}]" if f.predicate else ""
    priv = " (privado)" if f.sensitivity == "privada" else ""
    return f"- fato #{f.id} sobre {who}: {f.text}{attr}{priv}"


def focus_block(agent: Agent, focus: Focus) -> str:
    """Descreve o que está na tela, com ids, para o agente saber o que ajustar."""
    store = agent.store
    entities = {e.id: e for e in store.list_entities()}
    lines: list[str] = []
    if focus.query:
        lines.append(f"Busca atual na tela: \"{focus.query}\"")
    facts = store.get_facts(focus.fact_ids) if focus.fact_ids else []
    if facts:
        lines.append("Fatos na tela:")
        lines += [_fact_line(agent, f, entities) for f in facts]
    if focus.story_ids:
        docs = store.get_documents(focus.story_ids)
        if docs:
            lines.append("Histórias na tela:")
            for d in docs:
                names = ", ".join(entities[i].name for i in d.entity_ids if i in entities)
                lines.append(f"- história #{d.id} \"{d.title}\"" + (f" ({d.when})" if d.when else "") + (f" com {names}" if names else "") + f": {d.text[:200]}")
    if focus.person_ids:
        people = [entities[i] for i in focus.person_ids if i in entities]
        if people:
            lines.append("Pessoas na tela: " + ", ".join(f"{p.name} (#{p.id}" + (f", {p.relation}" if p.relation else "") + ")" for p in people))
    if focus.mode == "parental":
        kids = agent.parental.children(enabled_only=False)
        if kids:
            lines.append("Crianças da casa: " + "; ".join(f"{k.name} (#{k.entity_id}, {k.age} anos" + ("" if k.enabled else ", modo desligado") + ")" for k in kids))
        rules = agent.parental.rules(focus.child_id)
        if rules:
            lines.append("Restrições atuais:")
            lines += [f"- restrição #{r.id} ({r.kind}{', para ' + agent.store.get_entity(r.child_id).name if r.child_id and agent.store.get_entity(r.child_id) else ', todas'}): {r.text}" for r in rules]
    return "\n".join(lines)


def edit_instructions(agent: Agent, focus: Focus) -> str:
    s = agent.s
    owner = s.owner_name
    base = [
        f"Você é o assistente de memória do {s.robot_name}, o mini robô da família de {owner}. Está falando com {owner} pelo painel de controle.",
        "Português do Brasil, tom simpático e direto, frases curtas. Você está aqui para AJUSTAR o que o robô sabe, não para bater papo.",
        "Fluxo: entenda o que a pessoa quer mudar, use `buscar`/`ficha` se precisar achar o item, confirme em uma frase o que vai fazer quando houver ambiguidade "
        "e chame a ferramenta certa. Depois diga em uma frase o que ficou. Não invente ids: use os da tela ou os retornados pelas ferramentas.",
        "Exemplos: 'minha vó foi pra São Paulo' -> ache o fato/atributo cidade da avó e use `atualizar_fato` (ou `criar_fato` com atributo cidade=São Paulo se não existir); "
        "'apaga isso da história do Antônio' -> `atualizar_historia`; 'o Pedro tem 9 anos' -> `definir_idade`.",
        "Nunca apague vários itens de uma vez sem confirmar. Dados sensíveis (saúde, dinheiro) são marcados como privados.",
    ]
    if focus.mode == "parental":
        base.append("Nesta tela a pessoa define restrições para as conversas do robô com as crianças: entenda a regra, para qual criança vale (ou todas) e chame "
                    "`adicionar_restricao`; para tirar uma regra, `remover_restricao`. Confirme em uma frase.")
    fb = focus_block(agent, focus)
    if fb:
        base.append("\n## Na tela agora\n" + fb)
    return "\n".join(base)


# --------------------------------------------------------------------------- execução
def _int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def run_edit_tool(agent: Agent, name: str, args: dict) -> dict:
    """Executa uma ferramenta do agente de edição. Retorna {"result": str, "changed": bool, "refresh": [...]}."""
    a, store, kb = agent, agent.store, agent.kb
    speaker = a.owner
    changed = False
    refresh: list[str] = []
    try:
        if name == "buscar":
            q = str(args.get("consulta", "")).strip()
            res = a.recall.recall(q, session_id=a.session_id, top_k=8, speaker=speaker) if q else None
            entities = {e.id: e for e in store.list_entities()}
            lines = []
            if res:
                if res.mentions.entities:
                    lines.append("Pessoas: " + ", ".join(f"{e.name} (#{e.id})" for e in res.mentions.entities))
                lines += [_fact_line(a, rf.fact, entities) for rf in res.facts]
                for rd in res.documents:
                    lines.append(f"- história #{rd.document.id} \"{rd.document.title}\": {rd.document.text[:160]}")
            result = "\n".join(lines) or "Não achei nada na memória sobre isso."
        elif name == "ficha":
            e = kb.resolve_person(str(args.get("pessoa", "")), speaker=speaker, create=False)
            if e is None:
                result = "Não conheço essa pessoa."
            else:
                facts = store.list_facts(entity_id=e.id, limit=20)
                result = kb.profile(e, viewer=speaker) + "\nFatos com id:\n" + "\n".join(f"- #{f.id}: {f.text}" + (f" [{f.predicate}={f.value}]" if f.predicate else "") for f in facts)
        elif name == "atualizar_fato":
            fid = _int(args.get("id"))
            old = store.get_fact(fid) if fid is not None else None
            if old is None:
                result = f"fato #{fid} não existe"
            else:
                text = " ".join(str(args.get("texto", "")).split())
                imp = _int(args.get("importancia")) or old.importance
                sens = "privada" if args.get("privado") else old.sensitivity
                new = update_fact(agent, old, text, importance=imp, sensitivity=sens)
                changed = True
                refresh = ["facts", "people"]
                result = f"fato #{old.id} atualizado -> #{new.id}: {new.text}"
        elif name == "apagar_fato":
            fid = _int(args.get("id"))
            ok = fid is not None and store.delete_fact(fid)
            changed = bool(ok)
            refresh = ["facts", "people"]
            result = f"fato #{fid} apagado" if ok else f"fato #{fid} não existe"
        elif name == "criar_fato":
            text = " ".join(str(args.get("texto", "")).split())
            sobre = str(args.get("sobre") or "eu").strip()
            subject = kb.resolve_person(sobre, speaker=speaker)
            if subject is not None and sobre and fold_text(text).startswith(fold_text(sobre)) and fold_text(sobre) != fold_text(subject.name):
                text = subject.name + text[len(sobre):]  # "minha sogra mora em SP" -> "Ana mora em SP"
            res = kb.add_fact(subject, text, predicate=args.get("atributo") or None, value=str(args["valor"]) if args.get("valor") else None,
                              sensitivity="privada" if args.get("privado") else "normal", importance=4)
            changed = res.action in ("inserido", "atualizado")
            refresh = ["facts", "people"]
            result = f"{res.action}: {text} (sobre {subject.name if subject else 'a casa'})" + (f" -> fato #{res.fact.id}" if res.fact else "")
        elif name == "atualizar_historia":
            did = _int(args.get("id"))
            doc = store.get_document(did) if did is not None else None
            if doc is None:
                result = f"história #{did} não existe"
            else:
                update_story(agent, doc, title=args.get("titulo"), text=args.get("texto"), when=args.get("quando"))
                changed = True
                refresh = ["stories"]
                result = f"história #{doc.id} atualizada"
        elif name == "apagar_historia":
            did = _int(args.get("id"))
            ok = did is not None and store.delete_document(did)
            changed = bool(ok)
            refresh = ["stories"]
            result = f"história #{did} apagada" if ok else f"história #{did} não existe"
        elif name == "criar_historia":
            parts = [kb.resolve_person(str(p), speaker=speaker) for p in (args.get("participantes") or [])]
            doc = kb.add_story(str(args.get("titulo", "")), str(args.get("texto", "")), [p for p in parts if p is not None], when=args.get("quando") or None)
            changed = doc is not None
            refresh = ["stories"]
            result = f"história guardada: #{doc.id} {doc.title}" if doc else "história curta demais"
        elif name == "atualizar_pessoa":
            e = kb.resolve_person(str(args.get("pessoa", "")), speaker=speaker, create=False)
            if e is None:
                result = "não conheço essa pessoa"
            else:
                attrs = args.get("atributos") if isinstance(args.get("atributos"), dict) else None
                e2 = store.update_entity(e.id, name=args.get("nome_novo") or None, gender=args.get("genero") or None, attributes=attrs, placeholder=False if args.get("nome_novo") else None)
                if attrs:
                    for k, v in attrs.items():
                        kb.add_fact(e2, f"{e2.name}: {k} = {v}", predicate=str(k), value=str(v), importance=4)
                changed = True
                refresh = ["people", "facts"]
                result = f"pessoa atualizada: {e2.label}" + (f" · {e2.attributes}" if e2.attributes else "")
        elif name == "relacionar":
            x = kb.resolve_person(str(args.get("a", "")), speaker=speaker)
            y = kb.resolve_person(str(args.get("b", "")), speaker=speaker)
            if x is None or y is None:
                result = "não entendi quem são as pessoas"
            else:
                kb.relate(x, str(args.get("relacao", "")), y)
                kb.normalize()
                changed = True
                refresh = ["people", "family"]
                lab = kb.label_for(a.owner, x) if not x.is_owner else "dono"
                result = f"registrado: {x.name} é {args.get('relacao')} de {y.name}" + (f"; para {a.owner.name}, {x.name} é {lab}" if lab else "")
        elif name == "definir_idade":
            e = kb.resolve_person(str(args.get("pessoa", "")), speaker=speaker)
            age = _int(args.get("idade"))
            if e is None or age is None:
                result = "preciso da pessoa e da idade"
            else:
                child = a.parental.set_age(e, age)
                changed = True
                refresh = ["people", "parental", "facts"]
                result = f"{e.name} tem {age} anos" + (" — modo criança ligado" if child else "")
        elif name == "listar_restricoes":
            kids = a.parental.children(enabled_only=False)
            rules = a.parental.rules()
            lines = ["Crianças: " + (", ".join(f"{k.name} (#{k.entity_id}, {k.age} anos)" for k in kids) or "nenhuma")]
            lines += [f"- restrição #{r.id} ({r.kind}{', ' + store.get_entity(r.child_id).name if r.child_id and store.get_entity(r.child_id) else ', todas'}"
                      f"{'' if r.active else ', inativa'}): {r.text}" for r in rules] or ["nenhuma restrição"]
            result = "\n".join(lines)
        elif name == "adicionar_restricao":
            text = str(args.get("regra", "")).strip()
            child = None
            if args.get("crianca"):
                e = kb.resolve_person(str(args["crianca"]), speaker=speaker, create=False)
                child = a.parental.child_for(e) if e is not None else None
                if e is not None and child is None:
                    return {"result": f"{e.name} não está no modo criança; defina a idade primeiro (`definir_idade`)", "changed": False, "refresh": []}
            if len(text) < 4:
                result = "regra vazia"
            else:
                rule = a.parental.add_rule(text, child_id=child.entity_id if child else None, created_by="voz")
                changed = True
                refresh = ["parental"]
                result = f"restrição #{rule.id} adicionada ({rule.kind}" + (f", para {child.name}" if child else ", para todas as crianças") + f"): {rule.text}"
        elif name == "remover_restricao":
            rid = _int(args.get("id"))
            ok = rid is not None and a.parental.store.delete_rule(rid)
            changed = bool(ok)
            refresh = ["parental"]
            result = f"restrição #{rid} removida" if ok else f"restrição #{rid} não existe"
        elif name == "ajustar_personalidade":
            changes: dict = {}
            if args.get("personalidade"):
                p = fold_text(str(args["personalidade"]))
                match = next((k for k in PERSONALITIES if fold_text(k) == p or fold_text(PERSONALITIES[k]["nome"]) == p), None)
                if match:
                    changes["personality"] = match
            for src, dst in (("humanidade", "humanity"), ("inteligencia", "intelligence"), ("verbosidade", "verbosity")):
                if args.get(src) is not None and _int(args[src]) is not None:
                    changes[dst] = _int(args[src])
            if args.get("voz") and str(args["voz"]).lower() in VOICES:
                changes["voice"] = str(args["voz"]).lower()
            if args.get("velocidade") is not None:
                try:
                    changes["speed"] = float(args["velocidade"])
                except (TypeError, ValueError):
                    pass
            if args.get("instrucoes") is not None:
                changes["custom_instructions"] = str(args["instrucoes"])
            if not changes:
                result = "não entendi o que mudar no perfil"
            else:
                prof = a.set_profile(changes)
                changed = True
                refresh = ["profile"]
                result = "perfil atualizado: " + prof.summary()
        else:
            result = f"ferramenta desconhecida: {name}"
    except Exception as exc:  # noqa: BLE001
        result = f"erro ao executar {name}: {exc}"
    return {"result": result, "changed": changed, "refresh": refresh}


_VALUE_PATTERNS: dict[str, str] = {
    "cidade": r"(?:mora|morando|mudou|foi|vive|vivendo|est[áa])\s+(?:em|pra|para|no|na|nos|nas)\s+(?P<v>.+?)\s*[.!]?$",
    "profissão": r"(?:[ée]|trabalha\s+(?:como|de)|virou|é\s+um[a]?|é\s+o|é\s+a)\s+(?P<v>.+?)\s*[.!]?$",
    "idade": r"(?P<v>\d{1,3})\s*anos",
    "aniversário": r"(?:em|dia|no dia|é)\s+(?P<v>\d{1,2}(?:\s*de\s*\w+|/\d{1,2})(?:\s*de\s*\d{2,4}|/\d{2,4})?)",
    "time": r"(?:torce\s+(?:pro|para o|pelo)|time\s+[ée]\s+o?)\s+(?P<v>.+?)\s*[.!]?$",
}


def _value_from_text(predicate: str, text: str, old_value: str | None) -> str | None:
    """Tenta extrair o valor novo do atributo a partir da frase editada ('Ana mora em São Paulo' -> 'São Paulo')."""
    m = re.search(r"[:=]\s*(?P<v>.+)$", text)
    if m:
        return m.group("v").strip().rstrip(".!")
    pat = _VALUE_PATTERNS.get(predicate)
    if pat:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return m.group("v").strip().rstrip(".!")
    if old_value and old_value.lower() in text.lower():
        return old_value
    return old_value


def update_fact(agent: Agent, old: Fact, text: str, *, importance: int | None = None, sensitivity: str | None = None) -> Fact:
    """Edita um fato: o antigo vira 'superado' (histórico) e o novo entra com embedding, mesmo sujeito e proveniência."""
    store = agent.store
    text = " ".join(text.split()) or old.text
    subject = store.get_entity(old.entity_id) if old.entity_id else None
    predicate, value = old.predicate, old.value
    if predicate and subject is not None:
        value = _value_from_text(predicate, text, value)
        res = agent.kb.add_fact(subject, text, predicate=predicate, value=value, importance=importance or old.importance,
                                sensitivity=sensitivity or old.sensitivity, kind=old.kind, sources=old.source_episode_ids)
        if res.fact is not None and res.fact.id != old.id and old.status == "ativa" and res.action != "repetido":
            store.supersede_fact(old.id)  # type: ignore[arg-type]
        return res.fact or old
    vec = agent.embedder.embed([text], kind="document")[0]
    new = Fact(id=None, layer=old.layer, text=text, kind=old.kind, entity_id=old.entity_id, importance=importance or old.importance,
               confidence=max(old.confidence, 0.9), sensitivity=sensitivity or old.sensitivity, source_episode_ids=old.source_episode_ids,
               predicate=predicate, value=value, mentions=list(old.mentions))
    store.add_fact(new, vec)
    store.supersede_fact(old.id)  # type: ignore[arg-type]
    return new


def update_story(agent: Agent, doc, *, title: str | None = None, text: str | None = None, when: str | None = None):
    store = agent.store
    new_title = (title or doc.title).strip()
    new_text = " ".join((text or doc.text).split())
    new_when = when if when is not None else doc.when
    vec = agent.embedder.embed([f"{new_title}. {new_text}"], kind="document")[0]
    with store.conn:
        store.conn.execute('UPDATE documents SET title=?, text=?, "when"=?, updated_at=?, embedding=? WHERE id=?',
                           (new_title, new_text, new_when, datetime.now(timezone.utc).isoformat(), vec.astype("float32").tobytes(), doc.id))
    if store.vectors is not None:
        store.vectors.upsert("documents", int(doc.id), vec)
    return store.get_document(doc.id)


# ---------------------------------------------------------------------- texto (plano B)
TEXT_SYSTEM = """Você é o assistente de memória de um robô de estimação. O dono pediu, em linguagem natural, um ajuste no que o robô sabe.
Escolha as ferramentas a chamar e responda SOMENTE com JSON:
{"fala": "frase curta confirmando o que fez ou perguntando o que falta", "acoes": [{"ferramenta": "nome", "args": {...}}]}

Ferramentas disponíveis (nome -> argumentos):
{tools}

Regras: use os ids que estão na tela ou que vieram de buscas anteriores; nunca invente ids. Se não houver item compatível na tela e o pedido for
um fato novo, use criar_fato. Para 'fulana foi pra <cidade>' use atributo "cidade". Sem ação possível: "acoes": [] e explique na "fala"."""


def _tools_summary() -> str:
    lines = []
    for t in EDIT_TOOLS:
        props = t["parameters"].get("properties", {})
        lines.append(f"- {t['name']}({', '.join(props)}): {t['description'][:110]}")
    return "\n".join(lines)


@dataclass
class TextTurn:
    reply: str
    actions: list[dict]
    results: list[dict]
    source: str  # llm | regras

    def to_dict(self) -> dict:
        return {"reply": self.reply, "actions": self.actions, "results": self.results, "source": self.source, "changed": any(r.get("changed") for r in self.results)}


def run_text_turn(agent: Agent, text: str, focus: Focus, history: list[dict] | None = None, *, lock=None) -> TextTurn:
    """Plano B sem Realtime: LLM local escolhe as ferramentas; se falhar, interpretador por regras.
    Com `lock` (o cadeado do agente), segura só a leitura da tela e a aplicação das ações — nunca a chamada ao modelo."""
    from contextlib import nullcontext

    guard = lock if lock is not None else nullcontext()
    text = text.strip()
    actions: list[dict] = []
    reply = ""
    source = "llm"
    with guard:
        fb = focus_block(agent, focus)
    try:
        msgs = [{"role": "system", "content": TEXT_SYSTEM.replace("{tools}", _tools_summary())}]
        if fb:
            msgs.append({"role": "system", "content": "Na tela agora:\n" + fb})
        for h in (history or [])[-6:]:
            msgs.append({"role": h.get("role", "user"), "content": str(h.get("content", ""))[:500]})
        msgs.append({"role": "user", "content": text})
        res = agent.models.chat("painel.editar", msgs, json_mode=True, max_tokens=500, temperature=0.1)
        data = extract_json(res.text)
        if isinstance(data, dict) and isinstance(data.get("acoes"), list):
            actions = [x for x in data["acoes"] if isinstance(x, dict) and x.get("ferramenta") in TOOL_NAMES]
            reply = str(data.get("fala") or "")
        else:
            raise ValueError("resposta sem ações")
    except Exception:  # noqa: BLE001
        with guard:
            actions, reply = rule_based_actions(agent, text, focus)
        source = "regras"
    with guard:
        results = [{"name": x["ferramenta"], **run_edit_tool(agent, x["ferramenta"], x.get("args") or {})} for x in actions]
    if not reply:
        reply = humanize(results) if results else "Não entendi o que ajustar. Pode repetir de outro jeito?"
    return TextTurn(reply=reply, actions=actions, results=results, source=source)


def humanize(results: list[dict]) -> str:
    """Frase curta e natural para o plano B (sem LLM) a partir do que as ferramentas fizeram."""
    parts: list[str] = []
    for r in results:
        name, res, ok = r["name"], str(r.get("result", "")), bool(r.get("changed"))
        first = res.splitlines()[0] if res else ""
        if name == "adicionar_restricao" and ok:
            parts.append("Combinado, anotei a regra" + (" para " + first.split("para ", 1)[1].split(")")[0] if "para " in first else "") + ".")
        elif name == "remover_restricao":
            parts.append("Regra removida." if ok else first)
        elif name == "apagar_fato":
            parts.append("Pronto, apaguei esse fato." if ok else first)
        elif name == "apagar_historia":
            parts.append("Pronto, apaguei essa história." if ok else first)
        elif name == "atualizar_fato":
            parts.append("Atualizei: " + first.split(": ", 1)[-1].rstrip(".") + "." if ok else first)
        elif name == "criar_fato":
            parts.append("Guardei: " + first.split(": ", 1)[-1].split(" (sobre")[0].rstrip(".") + "." if ok else first)
        elif name == "definir_idade":
            parts.append(first + ".")
        elif name == "buscar":
            parts.append("Achei isto na memória. Diga o que ajustar — por exemplo “apaga o fato 12” ou “muda o fato 12 para …”." if "Não achei" not in res else "Não achei nada sobre isso na memória.")
        else:
            parts.append(first)
    return " ".join(p for p in parts if p)


_RX_DELETE = re.compile(r"\b(?:apaga|apague|remove|remova|exclui|exclua|tira|tire|deleta|delete)\b.*?\b(?:(?P<kind>fato|historia|restricao|regra)\s*)?#?\s*(?P<id>\d+)\b")
_RX_DELETE_FIRST = re.compile(r"\b(?:apaga|apague|remove|remova|exclui|exclua|tira|tire|deleta|delete)\b.*\b(?:esse|essa|isso|este|esta|o primeiro|a primeira|o fato|a historia)\b")
_RX_UPDATE_ID = re.compile(r"\b(?:muda|mude|troca|troque|corrige|corrija|altera|altere|atualiza|atualize|edita|edite)\b.*?#?\s*(?P<id>\d+)\b.*?\b(?:para|pra|por)\s+(?P<new>.+)$")
_RX_UPDATE_FIRST = re.compile(r"\b(?:muda|mude|troca|troque|corrige|corrija|altera|altere|atualiza|atualize|edita|edite)\b.*?\b(?:para|pra|por)\s+(?P<new>.+)$")
_RX_RULE = re.compile(r"^(?:adiciona|adicione|cria|crie|coloca|coloque|bota|bote|quero|nova)?\s*(?:a\s+|uma\s+)?(?:regra|restricao)\s*[:,]?\s*(?P<rule>.+)$")
_RX_AGE = re.compile(r"^(?:o|a)?\s*(?P<name>[\w\-]+)\s+tem\s+(?P<age>\d{1,2})\s+anos")
_RX_MOVED = re.compile(r"^(?P<who>.+?)\s+(?:foi|mudou|se mudou|esta morando|mora|ta morando)\s+(?:pra|para|em|no|na)\s+(?P<city>.+)$")


def rule_based_actions(agent: Agent, text: str, focus: Focus) -> tuple[list[dict], str]:
    """Interpretador simples para quando não há LLM: cobre apagar/corrigir item da tela, regra, idade e mudança de cidade."""
    f = fold_text(text).strip().rstrip(".!")
    actions: list[dict] = []
    m = _RX_DELETE.search(f)
    if m:
        kind = m.group("kind") or ("historia" if focus.story_ids and not focus.fact_ids else "fato")
        tool = {"fato": "apagar_fato", "historia": "apagar_historia", "restricao": "remover_restricao", "regra": "remover_restricao"}[kind]
        return [{"ferramenta": tool, "args": {"id": int(m.group("id"))}}], ""
    if _RX_DELETE_FIRST.search(f):
        if focus.fact_ids:
            return [{"ferramenta": "apagar_fato", "args": {"id": focus.fact_ids[0]}}], ""
        if focus.story_ids:
            return [{"ferramenta": "apagar_historia", "args": {"id": focus.story_ids[0]}}], ""
    m = _RX_UPDATE_ID.search(f)
    if m:
        new = text[-len(m.group("new")):].strip() if m.group("new") else ""
        fid = int(m.group("id"))
        tool = "atualizar_historia" if (fid in focus.story_ids and fid not in focus.fact_ids) else "atualizar_fato"
        args = {"id": fid, "texto": new}
        return [{"ferramenta": tool, "args": args}], ""
    m = _RX_UPDATE_FIRST.search(f)
    if m and focus.fact_ids:
        new = text[-len(m.group("new")):].strip()
        return [{"ferramenta": "atualizar_fato", "args": {"id": focus.fact_ids[0], "texto": new}}], ""
    m = _RX_RULE.match(f)
    if m and focus.mode == "parental" or (m and "nao fale" in f):
        rule_text = text[-len(m.group("rule")):].strip() if m.group("rule") else text
        child = None
        if focus.child_id:
            e = agent.store.get_entity(focus.child_id)
            child = e.name if e else None
        return [{"ferramenta": "adicionar_restricao", "args": {"regra": rule_text, **({"crianca": child} if child else {})}}], ""
    if focus.mode == "parental" and re.search(r"\b(nao|nunca|proibid|evite|depois das|antes das|no maximo|minutos)\b", f):
        child = None
        if focus.child_id:
            e = agent.store.get_entity(focus.child_id)
            child = e.name if e else None
        return [{"ferramenta": "adicionar_restricao", "args": {"regra": text.strip(), **({"crianca": child} if child else {})}}], ""
    m = _RX_AGE.match(f)
    if m:
        name = text.strip().split()[1] if text.strip().lower().split()[0] in ("o", "a") else text.strip().split()[0]
        return [{"ferramenta": "definir_idade", "args": {"pessoa": name, "idade": int(m.group("age"))}}], ""
    m = _RX_MOVED.match(f)
    if m:
        who_raw = text.strip()[: len(m.group("who"))].strip()
        city = text.strip()[-len(m.group("city")):].strip().rstrip(".!")
        return [{"ferramenta": "criar_fato", "args": {"texto": f"{who_raw} mora em {city}.", "sobre": who_raw, "atributo": "cidade", "valor": city}}], ""
    if focus.query or len(f.split()) >= 3:
        return [{"ferramenta": "buscar", "args": {"consulta": text}}], "Achei isto na memória; me diga o que ajustar (por exemplo: 'apaga o fato 12' ou 'muda o fato 12 para ...')."
    return actions, "Não entendi o que ajustar. Diga, por exemplo: 'muda o fato 12 para ...', 'apaga a história 3' ou 'minha vó foi pra São Paulo'."
