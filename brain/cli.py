"""Chat de texto com o robô (fase 1). Voz entra depois como adaptador em volta de Agent.respond().

    robo                       # usa Ollama local (ver .env)
    robo --fake                # sem modelos: LLM e embeddings falsos, só para ver o fluxo
    robo --session casa        # continua uma sessão com histórico
"""

from __future__ import annotations

import argparse
import re
import sys

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from brain.config import Settings, load_settings
from brain.core.agent import Agent, build_agent
from brain.core.evolution import LOCKABLE
from brain.core.persona import EMOJI
from brain.llm.client import FakeChatClient, message_text
from brain.llm.embedder import HashEmbedder
from brain.memory.store import MemoryStore
from brain.router.classifier import ROUTES, Router

console = Console()

HELP = """\
/memorias [busca]        lista (ou busca) fatos guardados
/pessoas                 lista pessoas conhecidas
/pessoa Nome             ficha da pessoa (atributos, família, fatos, histórias)
/pessoa Nome relação     cadastra uma pessoa em relação a você (ex.: /pessoa Larissa noiva)
/relacao A relação B     registra parentesco (ex.: /relacao Ana mãe Larissa) — sogra, cunhado etc. são deduzidos
/familia                 árvore de pessoas a partir de você
/historias [Nome]        histórias guardadas
/lembrar texto           grava um fato agora (camada owner)
/esquecer id             apaga um fato
/perfil [campo valor]    perfil do robô (voz, humanidade, personalidade, inteligência, verbosidade) — ex.: /perfil inteligencia 80
/criancas                crianças da casa (modo parental), regras e última avaliação
/sentimento              estado emocional percebido (voz + palavras + câmera) e o que o robô sente
/evoluir                 roda um ciclo da auto-evolução agora (olha para si, propõe e aplica mudanças com limites)
/evolucao                o que ele aprendeu sobre o próprio jeito: princípios, regras de ambiente, mudanças e metas
/travar chave            trava algo para a evolução não mexer · /destravar chave (humanity, verbosity, intelligence, traits, principles, rules, people)
/desfazer id             desfaz uma mudança da evolução
/codigo texto            pede uma mudança no PRÓPRIO código (ex.: /codigo corrigir: a visão trava com o gato) — o modelo de código propõe
/propostas               intenções e propostas de código (status, risco, testes, custo)
/proposta id             detalhe de uma proposta (diff, testes, riscos)
/aprovar id [forcar]     aplica a proposta e reinicia o Bip (forcar = mesmo com testes falhando/bloqueados)
/rejeitar id [motivo]    recusa · /regenerar id pedido — pede outra versão · /reverter id — desfaz uma aplicada
/dormir                  consolida as conversas em memórias
/rota                    mostra a decisão do roteador e as memórias usadas na última resposta
/feedback bom|ruim [rota] avalia a última resposta (e opcionalmente rotula a rota certa)
/stats                   contadores
/sair                    tchau"""


# ----------------------------------------------------------------------------- modo fake
def _fake_responder(messages, thinking, json_mode) -> str:
    """Imita o cérebro sem modelo nenhum: útil para testar o fluxo e a memória."""
    system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
    user = message_text(messages[-1])
    if not isinstance(messages[-1].get("content"), str):  # veio imagem junto (modo visão)
        return "[curioso] (visão falsa) Vejo a câmera, mas sem um modelo multimodal eu só enxergo pixels."
    if json_mode and "ANTIGO:" in user:
        return '{"acao": "nova"}'
    if json_mode:
        facts = []
        for line in user.splitlines():
            m = re.search(r"\]\s*([^:]+):\s*(.*)", line)
            if not m:
                continue
            who, said = m.group(1).strip(), m.group(2).strip()
            if who.lower().startswith("bip") or who.lower() in {"robô", "robo"}:
                continue
            mm = re.search(r"\bmeu pai se chama (\w+)", said, re.IGNORECASE)
            if mm:
                facts.append({"camada": "people", "pessoa": mm.group(1), "relacao": "pai", "tipo": "relacao",
                              "texto": f"O pai de {who} se chama {mm.group(1)}.", "importancia": 5, "sensibilidade": "normal"})
            mm = re.search(r"\bminha m[ãa]e se chama (\w+)", said, re.IGNORECASE)
            if mm:
                facts.append({"camada": "people", "pessoa": mm.group(1), "relacao": "mãe", "tipo": "relacao",
                              "texto": f"A mãe de {who} se chama {mm.group(1)}.", "importancia": 5, "sensibilidade": "normal"})
            mm = re.search(r"\b(?:eu )?(n[ãa]o )?gosto (?:de|do|da) (.+)", said, re.IGNORECASE)
            if mm:
                neg = "não " if mm.group(1) else ""
                facts.append({"camada": "owner", "pessoa": None, "relacao": None, "tipo": "preferencia",
                              "texto": f"{who} {neg}gosta de {mm.group(2).rstrip('.!')}.", "importancia": 3, "sensibilidade": "normal"})
        import json

        return json.dumps({"fatos": facts}, ensure_ascii=False)
    memory_hint = ""
    if "## Memórias" in system:
        bullets = [l[2:] for l in system.split("## Memórias", 1)[1].splitlines() if l.startswith("- ")]
        if bullets:
            memory_hint = f" (lembro que {bullets[0].rstrip('.')})"
    emo = "pensativo" if thinking else "curioso"
    return f"[{emo}] Entendi, você disse: \"{user[:80]}\"{memory_hint}"


def build_fake_agent(s: Settings, session_id: str | None) -> Agent:
    store = MemoryStore(s.db_path, vector_backend=s.vector_backend)
    embedder = HashEmbedder(s.embed_dimensions or 256)
    local = FakeChatClient(responder=_fake_responder, name="fake-local")
    cloud = FakeChatClient(responder=lambda m, t, j: "[feliz] (nuvem falsa) " + message_text(m[-1])[:60], name="fake-cloud")
    router = Router(s, embed_name=embedder.name)
    router.load()
    return Agent(s, store, embedder, local, cloud, router, session_id=session_id)


# ----------------------------------------------------------------------------- comandos
def evolution_command(agent: Agent, cmd: str, arg: str) -> str:
    """Comandos da auto-evolução, compartilhados pelo chat de texto e pelo simulador. Devolve texto para imprimir."""
    ev = agent.evolver
    if cmd == "/evoluir":
        rep = ev.cycle(force=True)
        lines = [rep.summary()]
        for c in rep.applied:
            lines.append(f"  ✓ {c.get('label') or c['key']}: {c.get('effect', '')} — {c.get('reason', '')}")
        for c in rep.pending:
            lines.append(f"  ? pendente [{c['id']}] {c.get('label') or c['key']} (confiança {c['confidence']:.0%}) — {c.get('reason', '')}")
        for c in rep.reverted:
            lines.append(f"  ↩ revertida {c.get('label') or c['key']}: {c.get('effect', '')}")
        for c in rep.rejected[:6]:
            lines.append(f"  · descartada {c.get('label') or c['key']}: {c.get('why', '')}")
        return "\n".join(lines)
    if cmd in ("/evolucao", "/evolução"):
        d = ev.to_dict()
        m = d["self_model"]
        g = d["goals"]
        lines = [f"metas: parecer humano {g['humano']['score']}/100 · adaptação ao ambiente {g['ambiente']['score']}/100 · desempenho {g['desempenho']['score']}/100",
                 f"ciclos: {m['cycles']} · mudanças hoje: {d['today_count']}/{d['settings']['max_per_day']} · travas: {', '.join(m['locks']) or 'nenhuma'}",
                 f"perfil agora: {d['profile']} (âncoras do dono: {m['anchors']})"]
        if d.get("environment"):
            lines.append(f"ambiente: {d['environment']['now']['description']}")
        lines.append("princípios aprendidos:" if m["principles"] else "princípios aprendidos: nenhum ainda")
        lines += [f"  - {p['text']}  ({p.get('source', 'regra')}; {p.get('reason', '')})" for p in m["principles"]]
        lines.append("regras de ambiente:" if m["rules"] else "regras de ambiente: nenhuma ainda")
        lines += [f"  - quando {r['when_text']} → {r['adjust_text'] or r['note']} ({r['hits']} vezes)" for r in m["rules"]]
        changes = d["changes"][:12]
        lines.append("últimas mudanças:" if changes else "últimas mudanças: nenhuma")
        for c in changes:
            lines.append(f"  [{c['id']}] {c['ts'][:16]} {c['status']:<10} {c.get('label') or c['key']}: {c.get('before')} → {c.get('after')} — {c.get('reason', '')}"
                         + (f" ({c['effect']})" if c.get("effect") else ""))
        return "\n".join(lines)
    if cmd == "/travar":
        if not arg:
            return "uso: /travar chave — chaves: " + ", ".join(LOCKABLE)
        if arg not in LOCKABLE:
            return f"chave desconhecida: {arg}. Chaves: {', '.join(LOCKABLE)}"
        ev.set_locks(sorted({*ev.model.locks, arg}))
        return f"travado: {LOCKABLE[arg]} (a evolução não mexe mais nisso). Travas: {', '.join(ev.model.locks)}"
    if cmd == "/destravar":
        ev.set_locks([k for k in ev.model.locks if k != arg])
        return f"travas: {', '.join(ev.model.locks) or 'nenhuma'}"
    if cmd == "/desfazer":
        if not arg:
            return "uso: /desfazer id (ids no /evolucao)"
        out = ev.revert(arg)
        if out is None:
            return f"não achei a mudança {arg}"
        return f"{out.get('label') or out['key']}: {out['status']} — {out.get('effect', '')}"
    return "?"


_CODE_PREFIX = re.compile(r"(?i)^\s*(corrigir|corrige|bug|erro|fix|feature|criar|cria|nova|melhoria|melhorar|melhora)\s*[:\-]\s*")
_STATUS_ICON = {"pronta": "✓", "com_falhas": "!", "bloqueada": "⛔", "gerando": "…", "validando": "…", "aplicada": "⇪", "confirmada": "★",
                "rejeitada": "✗", "revertida": "↩", "desatualizada": "≠", "erro": "✗", "sem_mudanca": "=", "cancelada": "·"}


def selfcode_command(agent: Agent, cmd: str, arg: str) -> str:
    """Comandos do pipeline de código (chat de texto e simulador). Devolve texto para imprimir."""
    sc = agent.selfcode
    if sc is None:
        return "pipeline de código desligado" + (f" ({agent.selfcode_error})" if agent.selfcode_error else " (ROBO_SELFCODE_ENABLED=true)")
    from brain.selfcode.service import SelfCodeError, detect_request

    def num(text: str) -> int:
        try:
            return int(text.split()[0].lstrip("#"))
        except (ValueError, IndexError) as exc:
            raise SelfCodeError("informe o número da proposta (veja /propostas)") from exc

    try:
        if cmd == "/codigo" and arg:
            m = _CODE_PREFIX.match(arg)
            if m:
                k = m.group(1).lower()
                kind = "corrigir" if k in ("corrigir", "corrige", "bug", "erro", "fix") else ("melhoria" if k.startswith("melhor") else "feature")
                title = arg[m.end():].strip()
            else:
                req = detect_request(arg)
                kind = req["kind"] if req else ("corrigir" if re.search(r"(?i)\b(bug|erro|trava|quebr|falh|conserta|corrig)", arg) else "feature")
                title = req["title"] if req else arg.strip()
            intent = sc.raise_intent(kind, title, arg, source="dono")
            if intent.get("duplicate"):
                return f"já existe a intenção #{intent['id']} ({intent['status']}): {intent['title']}"
            if intent.get("error"):
                return f"intenção #{intent['id']} registrada, mas: {intent['error']}"
            return f"intenção #{intent['id']} ({kind}) na fila: {intent['title']} — o {sc.model.name} vai analisar o código; acompanhe com /propostas"
        if cmd in ("/codigo", "/propostas"):
            d = sc.to_dict(limit=12)
            lines = [f"pipeline de código: {d['model']} (esforço {d['effort']}) · {'pronto' if d['available'] else 'sem OPENAI_API_KEY'} · "
                     f"{d['runs_today']}/{d['max_runs_per_day']} análises hoje · gasto total ~US$ {d['total_cost_usd']:.2f} · "
                     + ("supervisionado (rollback automático)" if d["supervised"] else "sem supervisor (use scripts/robo-sim para rollback automático)")]
            if d["current"]:
                c = d["current"]
                lines.append(f"  ▶ analisando #{c['intent_id']} ({c['stage']}, {c['elapsed_s']:.0f}s): {c.get('message', '')}")
            for p in d["proposals"]:
                v = p.get("validation") or {}
                lines.append(f"  {_STATUS_ICON.get(p['status'], '?')} proposta #{p['id']} [{p['status']}] risco {p.get('risk') or '?'} · "
                             f"{len(p['files'])} arquivo(s) · {v.get('summary') or p.get('error') or ''} · US$ {p.get('cost_usd') or 0:.3f}\n      {p.get('summary') or ''}")
            pending = [i for i in d["intents"] if i["status"] in ("nova", "na_fila", "analisando")]
            for i in pending:
                lines.append(f"  · intenção #{i['id']} [{i['status']}] ({i['source']}) {i['title']}" + (f" — {i['error']}" if i.get("error") else ""))
            if len(lines) == 1:
                lines.append("  nenhuma proposta ainda — /codigo descreva o que mudar")
            return "\n".join(lines)
        if cmd == "/proposta":
            p = sc.proposal_detail(num(arg))
            v = p.get("validation") or {}
            lines = [f"proposta #{p['id']} [{p['status']}] — intenção #{p['intent_id']}: {p['intent']['title']}",
                     f"resumo: {p.get('summary')}", f"motivo: {p.get('rationale') or '—'}",
                     f"risco: {p.get('risk')} · testes: {v.get('summary') or '—'} · rodadas: {p.get('rounds')} · modelo {p.get('model')}"]
            for w in (p.get("warnings") or [])[:8]:
                lines.append(f"  ⚠ {w['file']}" + (f":{w['line']}" if w.get("line") else "") + f" {w['label']} {w.get('text', '')}")
            if p.get("notes"):
                lines.append(f"notas: {p['notes']}")
            diff = (p.get("diff") or "").splitlines()
            lines += diff[:120] + ([f"… (+{len(diff) - 120} linhas no painel)"] if len(diff) > 120 else [])
            return "\n".join(lines)
        if cmd == "/aprovar":
            pid = num(arg)
            force = any(w in arg.lower() for w in ("forcar", "forçar", "force"))
            out = sc.approve(pid, force=force)
            return (f"proposta #{pid} aplicada ({len(out['files'])} arquivo(s)); " +
                    ("reiniciando o Bip…" if sc.restart_handler else "reinicie o Bip para valer"))
        if cmd == "/rejeitar":
            pid = num(arg)
            sc.reject(pid, arg.partition(" ")[2])
            return f"proposta #{pid} recusada"
        if cmd == "/regenerar":
            pid = num(arg)
            i = sc.regenerate(pid, arg.partition(" ")[2])
            return f"pedindo outra versão (intenção #{i['id']}, {i['status']})"
        if cmd == "/reverter":
            pid = num(arg)
            sc.revert(pid, force="forcar" in arg.lower())
            return f"proposta #{pid} desfeita; " + ("reiniciando o Bip…" if sc.restart_handler else "reinicie o Bip para valer")
        if cmd == "/cancelar-codigo":
            return "análise cancelada" if sc.cancel() else "nenhuma análise rodando"
    except SelfCodeError as exc:
        return f"não deu: {exc}"
    return "?"


SELFCODE_COMMANDS = ("/codigo", "/código", "/propostas", "/proposta", "/aprovar", "/rejeitar", "/regenerar", "/reverter", "/cancelar-codigo")


def show_memories(agent: Agent, query: str) -> None:
    table = Table(title="Memórias", show_lines=False)
    for col in ("id", "camada", "pessoa", "tipo", "imp", "texto"):
        table.add_column(col)
    entities = {e.id: e for e in agent.store.list_entities()}
    if query:
        res = agent.recall.recall(query, session_id=agent.session_id, top_k=15)
        rows = [(rf.fact, f"{rf.score:.2f}") for rf in res.facts]
    else:
        rows = [(f, "") for f in agent.store.list_facts(limit=60)]
    for f, score in rows:
        who = entities[f.entity_id].label if f.entity_id in entities else ""
        table.add_row(str(f.id), f.layer, who, f.kind, str(f.importance), f.text + (f"  [{score}]" if score else ""))
    console.print(table)


def show_people(agent: Agent) -> None:
    table = Table(title="Pessoas")
    for col in ("id", "nome", "relação", "apelidos", "fatos", "atributos"):
        table.add_column(col)
    for e in agent.store.list_entities():
        n = len(agent.store.list_facts(entity_id=e.id))
        name = e.name + (" (?)" if e.placeholder else "")
        attrs = " · ".join(f"{k}: {v}" for k, v in list(e.attributes.items())[:3])
        table.add_row(str(e.id), name, e.relation or "", ", ".join(e.aliases), str(n), attrs)
    console.print(table)


def show_route(agent: Agent) -> None:
    r = agent.last_reply
    if not r:
        console.print("ainda não respondi nada")
        return
    console.print(Panel(r.decision.describe() + (" | escalou pra nuvem" if r.escalated else ""), title=f"rota: {r.route} ({r.model}, {r.latency_s:.1f}s)"))
    if r.recalled:
        for rf in r.recalled:
            who = f"{rf.entity.label}: " if rf.entity else ""
            console.print(f"  {rf.score:.2f}  [{rf.fact.layer}] {who}{rf.fact.text}")
    if r.cloud_context:
        console.print(f"  enviado à nuvem: {len(r.cloud_context.memory_lines)} memórias, {r.cloud_context.dropped_private} privadas retidas, mapa={r.cloud_context.name_map}")


def handle_command(agent: Agent, line: str) -> bool:
    cmd, _, arg = line.partition(" ")
    arg = arg.strip()
    if cmd in {"/sair", "/quit", "/exit"}:
        return False
    if cmd == "/ajuda":
        console.print(HELP, markup=False)
    elif cmd == "/memorias":
        show_memories(agent, arg)
    elif cmd == "/pessoas":
        show_people(agent)
    elif cmd == "/pessoa":
        parts = arg.split()
        if not parts:
            console.print("uso: /pessoa Nome [relação]")
        elif len(parts) == 1:
            e = agent.kb.resolve_person(parts[0], speaker=agent.speaker, create=False)
            console.print(agent.kb.profile(e, viewer=agent.speaker) if e else "não conheço essa pessoa", markup=False)
        else:
            e = agent.kb.person(parts[0], relation_to_owner=" ".join(parts[1:]))
            console.print(f"ok: {e.label}")
    elif cmd == "/relacao":
        parts = arg.split()
        if len(parts) < 3:
            console.print("uso: /relacao A relação B   (ex.: /relacao Ana mãe Larissa)")
        else:
            x = agent.kb.resolve_person(parts[0], speaker=agent.speaker)
            y = agent.kb.resolve_person(parts[-1], speaker=agent.speaker)
            rels = agent.kb.relate(x, " ".join(parts[1:-1]), y)
            agent.kb.normalize()
            console.print(f"ok: {x.name} é {' '.join(parts[1:-1])} de {y.name}" + (f" (para você: {agent.kb.label_for(agent.owner, x)})" if rels and not x.is_owner else ""))
    elif cmd == "/familia":
        console.print(agent.kb.family_tree(), markup=False)
    elif cmd == "/historias":
        e = agent.kb.resolve_person(arg, create=False) if arg else None
        docs = agent.store.list_documents(entity_id=e.id if e else None, kind="historia", limit=20)
        for d in docs:
            console.print(f"#{d.id} {d.title}" + (f" ({d.when})" if d.when else "") + f": {d.text}", markup=False)
        if not docs:
            console.print("nenhuma história guardada ainda")
    elif cmd == "/lembrar":
        if arg:
            f = agent.consolidator.remember_now(arg)
            console.print(f"guardado (#{f.id})")
    elif cmd == "/esquecer":
        ok = arg.isdigit() and agent.store.delete_fact(int(arg))
        console.print("apagado" if ok else "não achei")
    elif cmd == "/perfil":
        fields = {"voz": "voice", "velocidade": "speed", "humanidade": "humanity", "personalidade": "personality", "inteligencia": "intelligence",
                  "inteligência": "intelligence", "verbosidade": "verbosity", "instrucoes": "custom_instructions", "instruções": "custom_instructions"}
        parts = arg.split(maxsplit=1)
        if len(parts) == 2 and parts[0].lower() in fields:
            key = fields[parts[0].lower()]
            value: object = parts[1]
            if key in ("humanity", "intelligence", "verbosity"):
                value = int(parts[1]) if parts[1].isdigit() else parts[1]
            elif key == "speed":
                value = float(parts[1].replace(",", "."))
            prof = agent.set_profile({key: value})
            console.print(f"ok: {prof.summary()}")
        elif arg:
            console.print("uso: /perfil voz|velocidade|humanidade|personalidade|inteligencia|verbosidade|instrucoes valor")
        else:
            console.print(agent.profile.summary())
            if agent.profile.custom_instructions:
                console.print(f"instruções: {agent.profile.custom_instructions}")
    elif cmd == "/criancas":
        kids = agent.parental.children(enabled_only=False)
        if not kids:
            console.print("nenhuma criança cadastrada (diga 'esse é meu filho Pedro, tem 9 anos' ou use o painel)")
        for k in kids:
            rep = agent.parental.report(k)
            latest = rep["latest"]
            scores = " · ".join(f"{rep['areas'][a]['nome']} {latest['areas'][a]['score']}" for a in latest["areas"]) if latest else "sem avaliação ainda"
            console.print(f"{k.name} ({k.age} anos{'' if k.enabled else ', modo desligado'}) · {rep['turns']} falas · {scores}", markup=False)
            for r in rep["rules"]:
                console.print(f"  regra #{r['id']} [{r['kind']}]: {r['text']}", markup=False)
            for p in rep["attention"]:
                if not p["resolved"]:
                    console.print(f"  atenção ({p['severity']}): {p['text']}", markup=False)
    elif cmd == "/sentimento":
        sp = agent.speaker
        st = agent.affect.state(speaker=sp.name)
        console.print(f"{st.label} · confiança {st.confidence:.0%} · valência {st.valence:+.2f} · ativação {st.arousal:.2f}")
        console.print(agent.affect.describe(st, sp.name, sp.gender) or "nada digno de nota agora", markup=False)
        if agent.s.robot_emotions_enabled:
            console.print(f"\ncomo o {agent.s.robot_name} se sente:\n{agent.feelings_block()}", markup=False)
    elif cmd in ("/evoluir", "/evolucao", "/evolução", "/travar", "/destravar", "/desfazer"):
        console.print(evolution_command(agent, cmd, arg), markup=False)
    elif cmd in SELFCODE_COMMANDS:
        console.print(selfcode_command(agent, "/codigo" if cmd == "/código" else cmd, arg), markup=False)
    elif cmd == "/dormir":
        with console.status("zzz... consolidando"):
            rep = agent.sleep()
        console.print(rep.summary())
        for err in rep.errors:
            console.print(f"[red]{err}")
    elif cmd == "/rota":
        show_route(agent)
    elif cmd == "/feedback":
        parts = arg.split()
        if not parts or parts[0] not in {"bom", "ruim"}:
            console.print("uso: /feedback bom|ruim [local|local_think|cloud]")
        else:
            label = parts[1] if len(parts) > 1 and parts[1] in ROUTES else None
            agent.feedback(parts[0] == "bom", label)
            console.print("anotado")
    elif cmd == "/stats":
        console.print(f"fatos: {agent.store.count_facts()} | histórias: {agent.store.count_documents()} | pessoas: {len(agent.store.list_entities())} | episódios: {agent.store.count_episodes()} | rotas: {agent.store.route_stats()} | roteador: {'modelo treinado' if agent.router.loaded else 'heurística'} | {agent.store.vector_info}")
    else:
        console.print("comando desconhecido; /ajuda")
    return True


# ----------------------------------------------------------------------------- loop
def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="robo")
    ap.add_argument("--fake", action="store_true", help="sem modelos reais")
    ap.add_argument("--session", default=None, help="id da sessão (para continuar o histórico)")
    ap.add_argument("--db", default=None, help="caminho do banco (padrão: ROBO_DB_PATH)")
    args = ap.parse_args(argv)

    overrides = {"db_path": args.db} if args.db else {}
    s = load_settings(**overrides)
    agent = build_fake_agent(s, args.session) if args.fake else build_agent(s, session_id=args.session)

    mode = "fake" if args.fake else f"{s.local_backend}:{s.local_model} + {s.embed_model}"
    cloud = "nuvem: falsa" if args.fake else (f"nuvem: {s.cloud_model}" if agent.cloud_available else "nuvem: desligada (defina OPENAI_API_KEY)")
    router = "roteador treinado" if agent.router.loaded else "roteador heurístico (treine com python -m brain.router.train)"
    console.print(Panel(f"{s.robot_name} acordou. {mode} | {cloud} | {router}\n/ajuda para comandos, /sair para encerrar", title="robo"))
    if agent.router.warning:
        console.print(f"[yellow]{agent.router.warning}")
    from brain.core.scheduler import BrainLoop

    agent.attach_loop(BrainLoop(workers=2)).start()  # faixa do modelo com prioridade: a conversa passa na frente do sono/evolução
    restart: dict = {}
    if agent.selfcode is not None:  # pipeline de código: avisos no terminal; aprovar uma proposta reinicia o chat
        import os
        import signal

        agent.selfcode.announce = lambda text: console.print(f"\n[bold magenta]{s.robot_name}>[/] 🤖 {text}")

        def _restart(reason: str) -> None:
            restart["reason"] = reason
            console.print(f"\n[yellow]reiniciando para aplicar: {reason}[/]")
            os.kill(os.getpid(), signal.SIGINT)  # tira o input() do bloqueio; o laço fecha tudo e volta com o código novo

        agent.selfcode.restart_handler = _restart
    agent.start_background()  # auto-evolução em background (ciclo periódico e após o sono) + confirma mudança de código recém-aplicada

    while True:
        try:
            line = console.input(f"[bold cyan]{s.owner_name}>[/] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break
        if not line:
            continue
        if line.startswith("/"):
            if line.startswith(("/dormir", "/evoluir")):  # lentos e lock-aware: sem cadeado por fora
                ok = handle_command(agent, line)
            else:
                with agent.lock:  # as threads de fundo (sono, evolução) também usam a memória
                    ok = handle_command(agent, line)
            if not ok:
                break
            continue
        try:
            with console.status("..."):
                reply = agent.respond(line)
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]erro: {exc}")
            continue
        emoji = EMOJI.get(reply.emotion, "🙂")
        console.print(f"[bold magenta]{s.robot_name}>[/] {emoji} {reply.text}")
        console.print(f"[dim]   {reply.route}{' (escalou)' if reply.escalated else ''} · {reply.latency_s:.1f}s · {len(reply.recalled)} memórias[/]")
        if reply.consolidation:
            console.print(f"[dim]   zzz {reply.consolidation.summary()}[/]")
        if agent.last_sleep is not None:  # o sono automático roda em segundo plano: mostra quando termina
            console.print(f"[dim]   zzz {agent.last_sleep.summary()}[/]")
            agent.last_sleep = None
    agent.stop_background()
    if agent.loop is not None:
        agent.loop.stop(drain=True, timeout=3.0)  # deixa o sono em andamento terminar de gravar
    if restart:
        from brain.selfcode.service import exit_for_restart

        console.print(f"{s.robot_name}: já volto com o código novo… 🔧")
        exit_for_restart("brain.cli")
    console.print(f"{s.robot_name}: até mais! 😴")


if __name__ == "__main__":
    main(sys.argv[1:])
