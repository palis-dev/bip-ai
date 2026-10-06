"""O cérebro manda na personalidade da voz: autoridade, resposta liberada pelo cérebro (gate) e auditoria de desvio."""

from __future__ import annotations

import asyncio
import time

import pytest

from brain.core.voice_governor import DriftTracker, audit_reply, authority_block, drift_for, max_sentences, note_robot_reply, turn_brief
from brain.memory.models import Fact

cv2 = pytest.importorskip("cv2")

from test_realtime_resilience import LiveConn, _close, _voice, ev  # noqa: E402

from brain.sim.realtime import session_config, voice_instructions  # noqa: E402


# ------------------------------------------------------------------ auditoria
@pytest.mark.parametrize("text,issue", [
    ("Claro! Como posso ajudar você hoje?", "tom_de_assistente"),
    ("Sou uma inteligência artificial e não tenho sentimentos.", "tom_de_assistente"),
    ("Aqui vão as opções:\n- primeira\n- segunda", "lista_ou_markdown"),
    ("1. acordar\n2. tomar café", "lista_ou_markdown"),
    ("I think that you can do this with the help of your friends and it will be fine", "ingles"),
    ("Um. Dois. Três. Quatro. Cinco. Seis. Sete.", "longa_demais"),
])
def test_audit_detecta_desvios(text, issue):
    assert issue in audit_reply(text, verbosity=50)


@pytest.mark.parametrize("text", [
    "[feliz] Nossa, que legal! O Antônio adora pescar, né?",
    "Hmm, não lembro direito... foi na terça?",
    "Oi, Lari! Que bom te ver de novo.",
])
def test_audit_deixa_passar_fala_normal(text):
    assert audit_reply(text, verbosity=50) == []


def test_o_teto_de_frases_acompanha_o_perfil():
    assert max_sentences(10) < max_sentences(50) < max_sentences(70) < max_sentences(95)
    sete = "Um. Dois. Três. Quatro. Cinco. Seis. Sete."
    assert "longa_demais" in audit_reply(sete, verbosity=10)
    assert "longa_demais" not in audit_reply(sete, verbosity=95)  # perfil "detalhado" pode falar mais


def test_drift_vira_correcao_e_some_quando_a_voz_acerta():
    d = DriftTracker()
    assert d.correction() == ""
    d.note(["tom_de_assistente", "lista_ou_markdown"], now=100.0)
    fix = d.correction(now=110.0)
    assert "assistente" in fix and "lista" in fix
    assert d.correction(now=100.0 + 700.0) == ""  # passou da janela
    d.note([], now=120.0)  # acertou
    assert d.correction(now=121.0) == "" and d.turns == 2 and d.flagged == 1 and d.rate == 0.5


# ------------------------------------------------------------------ instruções e resumo da fala
def test_instrucoes_tem_autoridade_do_cerebro_no_topo(settings, store, embedder):
    v, agent = _voice(settings, store, embedder)
    try:
        text = voice_instructions(agent, agent.s)
        assert text.startswith("## Quem manda em você")
        assert "VOZ de Bip" in text and "Nunca aja como um assistente genérico" in text
        assert "\n## Para esta fala" not in text  # sem fala nem desvio, sem resumo
    finally:
        _close(v)


def test_resumo_da_fala_traz_memoria_relevante_e_esconde_privada(settings, store, embedder):
    v, agent = _voice(settings, store, embedder)
    try:
        lari = store.upsert_entity("Larissa", relation="noiva")
        for text, sens in (("Larissa adora chocolate meio amargo", "normal"), ("Larissa toma remédio para a tireoide", "privada")):
            store.add_fact(Fact(id=None, layer="people", entity_id=lari.id, text=text, importance=4, sensitivity=sens), embedder.embed([text])[0])
        brief = turn_brief(agent, "o que a Larissa gosta de comer? e o remédio da Larissa?")
        assert brief.startswith("\n## Para esta fala") and "chocolate" in brief
        assert "tireoide" not in brief  # nada privado vai para a nuvem
        full = voice_instructions(agent, agent.s, brief_for="o que a Larissa gosta de comer?")
        assert "## Para esta fala" in full and "chocolate" in full
    finally:
        _close(v)


def test_desvio_da_voz_entra_nas_instrucoes_do_proximo_turno(settings, store, embedder):
    v, agent = _voice(settings, store, embedder)
    try:
        assert note_robot_reply(agent, "Claro! Como posso ajudar você hoje?") == ["tom_de_assistente"]
        assert agent.counters["voz_fora_do_perfil"] == 1
        assert "você falou como assistente" in voice_instructions(agent, agent.s)  # vale mesmo sem o gate
        note_robot_reply(agent, "Oi! Que saudade de você.")
        assert "você falou como assistente" not in voice_instructions(agent, agent.s)
        assert drift_for(agent).turns == 2
    finally:
        _close(v)


def test_resumo_nunca_levanta_se_a_memoria_falhar(settings, store, embedder, monkeypatch):
    v, agent = _voice(settings, store, embedder)
    try:
        monkeypatch.setattr(agent.recall, "recall", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("embedder fora do ar")))
        assert turn_brief(agent, "oi") == ""
    finally:
        _close(v)


def test_authority_block_nomeia_robo_e_dono():
    txt = authority_block("Bip", "Leo")
    assert "VOZ de Bip" in txt and "nem com Leo" in txt


# ------------------------------------------------------------------ o gate (resposta liberada pelo cérebro)
def test_sessao_nao_responde_sozinha_quando_o_cerebro_governa(settings):
    gov = settings.model_copy(update={"voice_governance": "brain"})
    fast = settings.model_copy(update={"voice_governance": "fast"})
    assert session_config(gov, "x")["audio"]["input"]["turn_detection"]["create_response"] is False
    assert session_config(fast, "x")["audio"]["input"]["turn_detection"]["create_response"] is True
    gov_server = gov.model_copy(update={"realtime_vad": "server"})
    assert session_config(gov_server, "x")["audio"]["input"]["turn_detection"]["create_response"] is False


def _flow(v, conn, *events, wait: float = 0.0):
    async def go():
        for e in events:
            await v.handle_event(conn, e)
        if wait:
            await asyncio.sleep(wait)
    asyncio.run(go())


def test_resposta_so_sai_depois_do_cerebro_processar_a_fala(settings, store, embedder):
    v, agent = _voice(settings, store, embedder, voice_governance="brain", voice_gate_budget_s=2.0)
    try:
        lari = store.upsert_entity("Larissa", relation="noiva")
        t = "Larissa adora chocolate meio amargo"
        store.add_fact(Fact(id=None, layer="people", entity_id=lari.id, text=t, importance=4), embedder.embed([t])[0])
        conn = LiveConn()

        async def go():
            v._work = None  # sem fila: tarefas rodam na hora
            await v.handle_event(conn, ev("input_audio_buffer.speech_started", audio_start_ms=0, item_id="u1"))
            await v.handle_event(conn, ev("input_audio_buffer.speech_stopped", audio_end_ms=900, item_id="u1"))
            assert "response.create" not in conn.names()  # retida: o cérebro ainda não processou a fala
            await v.handle_event(conn, ev("conversation.item.input_audio_transcription.completed", transcript="o que a Larissa gosta de comer?", item_id="u1"))

        asyncio.run(go())
        names = conn.names()
        assert names.count("response.create") == 1
        assert names.index("session.update") < names.index("response.create")  # instruções do turno chegam ANTES da resposta
        upd = [kw for n, kw in conn.sent if n == "session.update"][-1]["session"]["instructions"]
        assert "## Para esta fala" in upd and "chocolate" in upd
        assert v.stats.gate_held == 1 and v.stats.gate_timeouts == 0
    finally:
        _close(v)


def test_se_o_cerebro_demorar_a_voz_responde_no_prazo(settings, store, embedder):
    v, agent = _voice(settings, store, embedder, voice_governance="brain", voice_gate_budget_s=0.3)
    try:
        conn = LiveConn()
        t0 = time.time()
        _flow(v, conn, ev("input_audio_buffer.speech_started", audio_start_ms=0, item_id="u1"),
              ev("input_audio_buffer.speech_stopped", audio_end_ms=900, item_id="u1"), wait=0.7)
        assert conn.names().count("response.create") == 1  # nunca fica mudo: sem transcrição, responde no prazo
        assert v.stats.gate_timeouts == 1 and time.time() - t0 < 3
    finally:
        _close(v)


def test_pessoa_que_continua_falando_cancela_a_liberacao(settings, store, embedder):
    v, agent = _voice(settings, store, embedder, voice_governance="brain", voice_gate_budget_s=0.3)
    try:
        conn = LiveConn()
        _flow(v, conn, ev("input_audio_buffer.speech_started", audio_start_ms=0, item_id="u1"),
              ev("input_audio_buffer.speech_stopped", audio_end_ms=500, item_id="u1"),
              ev("input_audio_buffer.speech_started", audio_start_ms=700, item_id="u2"), wait=0.6)
        assert "response.create" not in conn.names()  # ela só fez uma pausa; o turno ainda não acabou
    finally:
        _close(v)


def test_transcricao_antes_do_fim_do_turno_libera_na_hora(settings, store, embedder):
    v, agent = _voice(settings, store, embedder, voice_governance="brain", voice_gate_budget_s=2.0)
    try:
        conn = LiveConn()
        _flow(v, conn, ev("input_audio_buffer.speech_started", audio_start_ms=0, item_id="u1"),
              ev("conversation.item.input_audio_transcription.completed", transcript="oi Bip", item_id="u1"))
        assert "response.create" not in conn.names()  # ainda falando
        _flow(v, conn, ev("input_audio_buffer.speech_stopped", audio_end_ms=900, item_id="u1"))
        assert conn.names().count("response.create") == 1 and v.stats.gate_timeouts == 0
    finally:
        _close(v)


def test_modo_fast_nao_segura_a_resposta(settings, store, embedder):
    v, agent = _voice(settings, store, embedder, voice_governance="fast")
    try:
        conn = LiveConn()
        _flow(v, conn, ev("input_audio_buffer.speech_started", audio_start_ms=0, item_id="u1"),
              ev("input_audio_buffer.speech_stopped", audio_end_ms=900, item_id="u1"), wait=0.2)
        assert "response.create" not in conn.names()  # no fast é o servidor da OpenAI que responde; o gate não se mete
        assert v.stats.gate_held == 0
    finally:
        _close(v)


def test_fala_do_robo_fora_do_perfil_marca_para_corrigir(settings, store, embedder):
    v, agent = _voice(settings, store, embedder, voice_governance="brain")
    try:
        conn = LiveConn()
        _flow(v, conn, ev("response.output_audio_transcript.done", transcript="Claro! Como posso ajudar você hoje?"))
        assert agent.counters.get("voz_fora_do_perfil") == 1 and v._instructions_dirty
    finally:
        _close(v)
