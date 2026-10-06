import json
import threading
import time

import numpy as np

from brain.core.agent import Agent
from brain.core.environment import EnvironmentState, period_of
from brain.core.evolution import ContextRule, Proposal, SelfModel, observe, propose_llm, propose_rules
from brain.llm.client import FakeChatClient
from brain.router.classifier import Router


def _agent(settings, store, embedder, local=None, cloud=None):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, local or FakeChatClient(), cloud, router, session_id="evo")


def _turns(agent, n, *, user="oi", reply="Que legal! " + "palavra " * 30, emotion="neutro", route="local", latency=2.0, feedback=None, speaker=None):
    """Simula n turnos já conversados (log + episódios), do jeito que `respond()` grava."""
    ids = []
    for _ in range(n):
        agent.store.add_episode(agent.session_id, "user", user, speaker_id=(speaker or agent.owner).id)
        agent.store.add_episode(agent.session_id, "robot", reply)
        tid = agent.store.log_turn(agent.session_id, user, route, {}, "fake", latency, False, emotion=emotion, reply_text=reply, speaker_id=(speaker or agent.owner).id, source="texto")
        if feedback:
            agent.store.set_feedback(tid, feedback)
        ids.append(tid)
    return ids


# ---------------------------------------------------------------------------- ambiente
def test_environment_snapshot_rules_and_effective_profile(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    env = agent.environment
    now = time.mktime(time.strptime("2026-10-06 23:30:00", "%Y-%m-%d %H:%M:%S"))
    dark = np.full((120, 160, 3), 20, dtype=np.uint8)
    for _ in range(3):
        env.update_frame(dark, now=now)
    env.update_noise(0.001, now=now)  # -60 dBFS: silêncio
    agent.set_presence([agent.owner])
    st = env.snapshot(now=now)
    assert st.dark and st.quiet and st.alone and st.late and st.period == "noite" and period_of(3) == "madrugada"
    assert "escura" in st.describe() and "silenciosa" in st.describe() and "só Leo" in st.describe() and "só" in st.describe(names=False)
    assert {"noite", "escuro", "silêncio", "sozinho", "tarde-da-noite"} <= set(st.tags())
    # regra contextual: à noite, mais calmo e curto
    rule = ContextRule(id="late", when={"late": True}, adjust={"traits.energia": -20, "verbosity": -10}, note="É tarde: fale mais baixo e mais curto")
    assert rule.matches(st) and not rule.matches(EnvironmentState(ts=0, hour=15, weekday="terça", period="tarde", people=1))
    agent.evolver.model.add_rule(rule)
    p0 = agent.profile
    eff = agent.effective_profile(st)
    assert eff.verbosity == p0.verbosity - 10 and eff.traits["energia"] == p0.traits["energia"] - 20 and agent.profile.verbosity == p0.verbosity  # não salva
    block = agent.evolution_block(env=st)
    assert "Ambiente agora: noite" in block and "fale mais baixo" in block
    assert "Leo" not in agent.evolution_block(for_cloud=True, env=st)
    # prompt do turno leva o bloco + regra; dica de voz pelo ambiente
    agent.respond("boa noite Bip")
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "## O que você aprendeu sobre o seu jeito" in sys
    assert "voz mais baixa" in env.voice_hint(st)
    # sem sensores recentes, não inventa luz/ruído
    old = env.snapshot(now=st.ts + 3600)
    assert old.brightness is None and old.noise_db is None
    # rotina por hora é persistida
    assert any(h["n"] for h in env.routine_summary())


# ---------------------------------------------------------------------------- ciclo
def test_cycle_proposes_applies_and_is_idempotent(settings, store, embedder):
    settings.evolution_use_llm = False
    agent = _agent(settings, store, embedder)
    agent.counters["interrupcoes"] = 3
    v0, h0 = agent.profile.verbosity, agent.profile.humanity
    # robô prolixo, sempre neutro, sempre "Que legal!", interrompido 3 vezes
    _turns(agent, 8, user="e aí", reply="Que legal! " + "blá " * 40, emotion="neutro")
    snap = observe(agent, 0)
    assert snap.turns == 8 and snap.reply_ratio > 3 and snap.neutral_ratio == 1.0 and snap.openers[0][0] == "que legal" and snap.interruptions == 3
    rep = agent.evolver.cycle()
    keys = {c["key"] for c in rep.applied}
    assert {"profile.verbosity", "profile.humanity", "principle"} <= keys, rep.to_dict()
    assert agent.profile.verbosity == v0 - 10 and agent.profile.humanity == h0 + 10
    assert any("que legal" in p["text"] for p in agent.evolver.model.principles)
    assert agent.evolver.model.anchors["verbosity"] == v0  # a âncora é do dono, não se move com a evolução
    # idempotente: o mesmo ciclo de novo (mesma janela, nada novo) não aplica nada duas vezes
    rep2 = agent.evolver.cycle(force=True)
    assert not rep2.applied and agent.profile.verbosity == v0 - 10
    assert len(agent.evolver.changes()) == len(rep.applied)
    # o prompt do próximo turno já carrega o princípio
    agent.respond("oi")
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "Não comece as respostas sempre com 'que legal'" in sys
    # persistência: outro motor lê o mesmo modelo de si
    m2 = SelfModel.load(store)
    assert m2.cycles == 2 and len(m2.principles) == 1
    # histórico de ciclos e metas
    cycles = agent.evolver.cycles()
    assert cycles and cycles[0]["applied"] == len(rep.applied) and 0 <= agent.evolver.goals()["humano"]["score"] <= 100


def test_guardrails_locks_corridor_budget_and_pending(settings, store, embedder):
    settings.evolution_use_llm = False
    settings.evolution_cooldown_s = 0.0
    agent = _agent(settings, store, embedder)
    v0 = agent.profile.verbosity
    agent.evolver.set_locks(["humanity"])
    _turns(agent, 8, user="oi", reply="Que legal! " + "blá " * 40, emotion="neutro")
    rep = agent.evolver.cycle()
    assert "profile.humanity" not in {c["key"] for c in rep.applied}
    assert any(r["key"] == "profile.humanity" and "travada" in r["why"] for r in rep.rejected)
    # corredor: janelas novas continuam pedindo "mais curto", mas nunca além de anchor − corredor
    for _ in range(6):
        _turns(agent, 8, user="oi", reply="Que legal! " + "blá " * 40, emotion="neutro")
        agent.evolver.cycle()
    assert agent.profile.verbosity >= v0 - settings.evolution_corridor
    assert any("corredor" in r.get("why", "") for r in agent.evolver.last_report.rejected) or agent.evolver.last_report.skipped_reason
    # limite por dia
    assert agent.evolver._today_count() <= settings.evolution_max_changes_per_day
    # inteligência: dono desligou a nuvem (≤10) → corredor fechado
    agent.set_profile({"intelligence": 5})
    assert agent.evolver.corridor("intelligence") == (5, 5)
    # pouca confiança → pendente, aprovação pelo dono aplica; recusa não aplica
    agent.evolver.set_locks([])
    agent.evolver.reset()
    agent.set_profile({"verbosity": 50, "humanity": 50})
    _turns(agent, 3, user="oi", reply="Que legal! " + "blá " * 40, emotion="neutro")
    rep = agent.evolver.cycle(force=True)  # 3 falas < mínimo: confiança escalada para baixo → pendentes
    assert rep.pending and not rep.applied
    pend = [c for c in rep.pending if c["key"] == "profile.verbosity"][0]
    before = agent.profile.verbosity
    out = agent.evolver.approve(pend["id"])
    assert out["status"] == "aplicada" and agent.profile.verbosity == before - 10
    other = [c for c in rep.pending if c["key"] != "profile.verbosity"][0]
    assert agent.evolver.reject(other["id"])["status"] == "rejeitada"


def test_evaluation_reverts_when_metric_worsens_and_respects_owner(settings, store, embedder):
    settings.evolution_use_llm = False
    settings.evolution_eval_turns = 4
    agent = _agent(settings, store, embedder)
    h0 = agent.profile.humanity
    _turns(agent, 8, user="oi tudo bem", reply="Entendi. Certo.", emotion="neutro")
    rep = agent.evolver.cycle()
    ch = [c for c in rep.applied if c["key"] == "profile.humanity"][0]
    assert agent.profile.humanity == h0 + 10 and ch["metric"] == "neutral_ratio" and ch["baseline"] == 1.0
    # depois da mudança continua 100% neutro (não melhorou) → ainda "aplicada"; após 3 avaliações sem sinal → confirmada
    for _ in range(3):
        _turns(agent, 4, user="oi tudo bem", reply="Entendi. Certo.", emotion="neutro")
        agent.evolver.cycle(force=True)
    assert agent.evolver.get_change(ch["id"])["status"] == "confirmada"
    # outra mudança cuja métrica piora → revertida
    agent.evolver.reset()
    agent.set_profile({"verbosity": 60})
    _turns(agent, 8, user="e aí", reply="Olha só, " + "blá " * 40, emotion="feliz")
    rep = agent.evolver.cycle()
    ch = [c for c in rep.applied if c["key"] == "profile.verbosity"][0]
    assert agent.profile.verbosity == 50
    _turns(agent, 4, user="e aí", reply="Olha só, " + "blá " * 80, emotion="feliz")  # piorou: ainda mais longo
    rep = agent.evolver.cycle(force=True)
    assert any(r["id"] == ch["id"] for r in rep.reverted) and agent.profile.verbosity == 60
    assert "piorou" in agent.evolver.get_change(ch["id"])["effect"]
    # se o dono mexeu no valor depois da mudança, a reversão não sobrescreve ("superada")
    _turns(agent, 8, user="e aí", reply="Olha só, " + "blá " * 40, emotion="feliz")
    rep = agent.evolver.cycle(force=True)
    ch2 = [c for c in rep.applied if c["key"] == "profile.verbosity"]
    if ch2:  # cooldown pode barrar; quando aplica, o dono muda por cima
        agent.set_profile({"verbosity": 80})
        out = agent.evolver.revert(ch2[0]["id"])
        assert out["status"] == "superada" and agent.profile.verbosity == 80
        assert agent.evolver.model.anchors["verbosity"] == 80  # a âncora acompanhou o dono


def test_llm_proposals_are_validated_and_cycle_runs_off_the_lock(settings, store, embedder):
    answer = {"propostas": [
        {"chave": "profile.traits.humor", "mudanca": 40, "motivo": "as pessoas riem muito", "confianca": 0.9, "meta": "humano"},  # delta limitado a 15
        {"chave": "profile.voice", "mudanca": "cedar", "motivo": "não permitido", "confianca": 0.9},  # chave proibida
        {"chave": "principle", "mudanca": "Quando alguém contar uma novidade, reaja antes de perguntar detalhes", "motivo": "ele vai direto para a pergunta", "confianca": 0.8},
        {"chave": "rule", "mudanca": {"when": {"children": True}, "adjust": {"traits.energia": 10}, "note": "Com criança perto, mais brincadeira"}, "motivo": "criança presente", "confianca": 0.7, "meta": "ambiente"},
    ]}
    lock_held_during_llm = {}

    def responder(messages, thinking, json_mode):
        if "auto-evolução" in messages[-1]["content"]:
            lock_held_during_llm["held"] = not agent.lock.acquire(blocking=False)
            if not lock_held_during_llm["held"]:
                agent.lock.release()
            return json.dumps(answer)
        return "[feliz] ok"

    local = FakeChatClient(responder=responder)
    agent = _agent(settings, store, embedder, local)
    _turns(agent, 8, user="kkk que engraçado", reply="Haha, boa!", emotion="feliz")
    props = propose_llm(local, observe(agent, 0), agent.profile, agent.evolver.model, "Bip", [])
    assert [p.key for p in props] == ["profile.traits.humor", "principle", "rule"] and props[0].change == 15 and props[0].source == "llm"
    h0 = agent.profile.traits["humor"]
    rep = agent.evolver.cycle(use_llm=True)
    assert rep.llm_used and lock_held_during_llm["held"] is False  # o modelo pensa fora do cadeado: a conversa não trava
    assert agent.profile.traits["humor"] == h0 + 15
    assert any(p["text"].startswith("Quando alguém contar") for p in agent.evolver.model.principles)
    assert any(r.when == {"children": True} for r in agent.evolver.model.rules)
    # thread em background: trigger não bloqueia e o ciclo acontece
    done = threading.Event()
    agent.evolver.on_cycle.append(lambda r: done.set())
    agent.start_background()
    assert agent.evolver.running
    agent.evolver.trigger(force=True)
    assert done.wait(5.0)
    agent.stop_background()
    assert not agent.evolver.running
    # reset: volta às âncoras do dono e limpa princípios/regras/histórico
    agent.evolver.reset()
    assert agent.profile.traits["humor"] == h0 and not agent.evolver.model.principles and not agent.evolver.model.rules and not agent.evolver.changes()


def test_rules_cover_environment_and_people(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    model = SelfModel()
    snap = observe(agent, 0)
    snap.turns, snap.window = 10, "1-10"
    snap.late_share, snap.env_noisy, snap.env_people, snap.env_children = 0.8, 0.6, 3.0, 0.7
    snap.question_ratio, snap.reply_len, snap.user_len, snap.reply_ratio = 0.9, 10, 10, 1.0
    snap.emotions, snap.neutral_ratio = {"feliz": 10}, 0.0
    snap.people_negative, snap.insults = 0.5, 0
    props = propose_rules(snap, agent.profile, model, cloud_available=False, min_turns=6)
    whens = [p.change["when"] for p in props if p.key == "rule"]
    assert {"late": True} in whens and {"noisy": True} in whens and {"busy": True} in whens and {"children": True} in whens
    assert any(p.key == "profile.traits.curiosidade" and p.change < 0 for p in props)
    assert any(p.key == "profile.traits.carinho" for p in props)
    # a mesma proposta gera o mesmo id para a mesma janela (idempotência) e outro para janela nova
    p = Proposal("profile.verbosity", -10, "x", [], 0.7)
    assert p.change_id("1-10") == p.change_id("1-10") != p.change_id("11-20")
    # sumário legível e dicionário para o painel
    assert any("à noite" in line for line in snap.summary_lines()) and snap.to_dict()["summary"]
