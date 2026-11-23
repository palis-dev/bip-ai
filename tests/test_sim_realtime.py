import asyncio
import base64
import json
import queue
from types import SimpleNamespace

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from brain.core.agent import Agent  # noqa: E402
from brain.core.persona import guess_emotion  # noqa: E402
from brain.llm.client import FakeChatClient  # noqa: E402
from brain.memory.models import Fact  # noqa: E402
from brain.router.classifier import Router  # noqa: E402
from brain.sim.face_window import FaceState  # noqa: E402
from brain.sim.perception import Face, Perception, PerceptionEvent, _Track  # noqa: E402
from brain.sim import realtime as rtmod  # noqa: E402
from brain.sim.realtime import (  # noqa: E402
    TOOLS,
    EchoGate,
    RealtimeVoice,
    resample_linear,
    run_tool,
    session_config,
    voice_instructions,
)


class _Recorder:
    def __init__(self, log):
        self.log = log


class FakeConn:
    """Imita a conexão do SDK: registra os eventos enviados."""

    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        log = self.sent

        async def rec(name, **kw):
            log.append((name, kw))

        self.session = SimpleNamespace(update=lambda **kw: rec("session.update", **kw))
        self.input_audio_buffer = SimpleNamespace(append=lambda **kw: rec("input_audio_buffer.append", **kw),
                                                  commit=lambda **kw: rec("input_audio_buffer.commit", **kw))
        item = SimpleNamespace(create=lambda **kw: rec("conversation.item.create", **kw),
                               truncate=lambda **kw: rec("conversation.item.truncate", **kw))
        self.conversation = SimpleNamespace(item=item)
        self.response = SimpleNamespace(create=lambda **kw: rec("response.create", **kw), cancel=lambda **kw: rec("response.cancel", **kw))

    def names(self):
        return [n for n, _ in self.sent]


class StubEngine:
    recognizes = True

    def detect(self, frame):
        return []


def _agent(settings, store, embedder, local=None):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, local or FakeChatClient(), None, router, session_id="rt")


def _voice(settings, store, embedder, local=None, proactive=False):
    agent = _agent(settings, store, embedder, local)
    perception = Perception(StubEngine())
    perception.update_frame(np.zeros((480, 640, 3), dtype=np.uint8))
    quits = []
    v = RealtimeVoice(agent, perception, settings, FaceState(), queue.Queue(), queue.Queue(),
                      command_handler=lambda line: True, on_quit=lambda: quits.append(1), proactive=proactive)
    return v, agent, quits


def ev(type_, **kw):
    return SimpleNamespace(type=type_, **kw)


def test_session_config_shape(settings):
    cfg = session_config(settings, "instr")
    assert cfg["type"] == "realtime" and cfg["instructions"] == "instr" and cfg["output_modalities"] == ["audio"]
    assert cfg["audio"]["input"]["format"] == {"type": "audio/pcm", "rate": 24000}
    td = cfg["audio"]["input"]["turn_detection"]
    assert td["type"] == "semantic_vad" and td["interrupt_response"] is True
    assert td["create_response"] is False  # padrão voice_governance=brain: o cérebro libera a resposta (ver test_voice_governor)
    assert cfg["audio"]["output"]["voice"] == "marin"
    assert [t["name"] for t in cfg["tools"]] == ["recordar", "lembrar", "relacionar", "ficha", "historia", "quem_esta_aqui", "olhar", "apresentar", "gesto", "mudar_meu_codigo", "propostas_de_codigo", "regra_parental",
                                              "painel_buscar", "painel", "desfazer", "mostrar", "fechar_visual"]
    settings.realtime_vad = "server"
    assert session_config(settings, "x")["audio"]["input"]["turn_detection"]["type"] == "server_vad"


def test_voice_instructions_include_memories_and_now(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    pai = store.upsert_entity("Antônio", relation="pai")
    store.add_fact(Fact(id=None, layer="people", entity_id=pai.id, text="Antônio adora pescar", importance=5), embedder.embed(["x"])[0])
    store.add_fact(Fact(id=None, layer="owner", text="Leo gosta de café sem açúcar", importance=4), embedder.embed(["y"])[0])
    agent.set_presence([pai])
    text = voice_instructions(agent, settings)
    assert "Você é Bip" in text and "português do Brasil" in text
    assert "Antônio (pai)" in text and "Antônio adora pescar" in text and "café sem açúcar" in text
    assert "## Agora" in text and "Na sua frente agora: Antônio (pai)" in text


def test_run_tools(settings, store, embedder):
    local = FakeChatClient(queue=["[curioso] Vejo o Leo com uma caneca."])
    agent = _agent(settings, store, embedder, local)
    perception = Perception(StubEngine())
    perception.update_frame(np.zeros((480, 640, 3), dtype=np.uint8))

    out = run_tool(agent, perception, "relacionar", {"a": "Larissa", "relacao": "noiva", "b": "eu"})
    assert out.startswith("registrado") and "noiva" in out
    out = run_tool(agent, perception, "lembrar", {"fato": "A sogra do Leo adora jardinagem", "sobre": "minha sogra"})
    assert out.startswith("inserido") and "Sogra de Leo" in out  # placeholder estruturado: mãe da Larissa
    out = run_tool(agent, perception, "relacionar", {"a": "Ana", "relacao": "mãe", "b": "Larissa"})
    ana = store.find_entity("Ana")
    assert ana and not ana.placeholder and agent.kb.label_for(agent.owner, ana) == "sogra"
    assert [f.text for f in store.list_facts(entity_id=ana.id)] == ["A sogra do Leo adora jardinagem"]  # o placeholder virou a Ana

    out = run_tool(agent, perception, "lembrar", {"fato": "Ana é professora", "sobre": "Ana", "atributo": "profissão", "valor": "professora"})
    assert store.get_entity(ana.id).attributes == {"profissão": "professora"}
    out = run_tool(agent, perception, "lembrar", {"fato": "Leo tem pressão alta", "sobre": "eu", "privado": True})
    priv = [f for f in store.list_facts(entity_id=agent.owner.id) if f.sensitivity == "privada"]
    assert len(priv) == 1

    out = run_tool(agent, perception, "ficha", {"pessoa": "minha sogra"})
    assert out.startswith("### Ana") and "sogra de Leo" in out and "jardinagem" in out and "professora" in out
    out = run_tool(agent, perception, "recordar", {"pergunta": "o que a mãe da Larissa gosta?"})
    assert "jardinagem" in out
    out = run_tool(agent, perception, "historia", {"titulo": "Jardim da Ana", "texto": "Ana plantou um jardim inteiro de rosas no quintal quando a Larissa era pequena, e as duas regavam juntas todo domingo.", "participantes": ["Ana", "Larissa"], "quando": "infância da Larissa"})
    assert out.startswith("história guardada") and store.count_documents() == 1
    assert run_tool(agent, perception, "quem_esta_aqui", {}).startswith("Não vejo")
    agent.set_presence([ana])
    assert "Ana (sogra)" in run_tool(agent, perception, "quem_esta_aqui", {})
    assert run_tool(agent, perception, "olhar", {"pergunta": "o que vê?"}) == "Vejo o Leo com uma caneca."
    assert run_tool(agent, perception, "xyz", {}).startswith("ferramenta desconhecida")


def test_event_flow_and_tool_roundtrip(settings, store, embedder):
    v, agent, _ = _voice(settings, store, embedder)
    conn = FakeConn()
    pcm = base64.b64encode(np.zeros(2400, dtype=np.int16).tobytes()).decode()

    async def flow():
        await v.handle_event(conn, ev("input_audio_buffer.speech_started", audio_start_ms=0, item_id="u1"))
        assert v.state.mode == "listening"
        await v.handle_event(conn, ev("input_audio_buffer.speech_stopped"))
        assert v.state.mode == "thinking"
        await v.handle_event(conn, ev("conversation.item.input_audio_transcription.completed", transcript="o que meu pai gosta?"))
        assert v.state.caption == "Leo: o que meu pai gosta?"
        await v.handle_event(conn, ev("response.created"))
        await v.handle_event(conn, ev("response.function_call_arguments.done", call_id="c1", name="recordar", arguments=json.dumps({"pergunta": "pai"})))
        await v.handle_event(conn, ev("response.output_audio.delta", item_id="a1", delta=pcm))
        assert v.state.mode == "speaking" and v.player.playing
        await v.handle_event(conn, ev("response.output_audio_transcript.delta", delta="Pescar! "))
        await v.handle_event(conn, ev("response.output_audio_transcript.done", transcript="Pescar! Ele adora, que legal."))
        await v.handle_event(conn, ev("response.done"))

    asyncio.run(flow())
    assert v.state.subtitle == "Pescar! Ele adora, que legal." and v.state.emotion == "feliz"
    names = conn.names()
    assert "conversation.item.create" in names and "response.create" in names
    fc = [kw for n, kw in conn.sent if n == "conversation.item.create"][0]["item"]
    assert fc["type"] == "function_call_output" and fc["call_id"] == "c1"
    assert [e.role for e in store.recent_episodes("rt", 10)] == ["user", "robot"]
    assert store.route_stats() == {"realtime": 1}
    assert v.stats.responses == 1 and v.stats.tool_calls == 1


def test_barge_in_flushes_and_truncates(settings, store, embedder):
    v, _, _ = _voice(settings, store, embedder)
    conn = FakeConn()
    pcm = base64.b64encode(np.zeros(24000, dtype=np.int16).tobytes()).decode()

    async def flow():
        await v.handle_event(conn, ev("response.created"))
        await v.handle_event(conn, ev("response.output_audio.delta", item_id="a7", delta=pcm))
        assert v.player.playing
        await v.handle_event(conn, ev("input_audio_buffer.speech_started", audio_start_ms=100, item_id="u2"))

    asyncio.run(flow())
    assert not v.player.playing and v.state.mode == "listening" and v.stats.interruptions == 1
    names = conn.names()
    assert "response.cancel" in names and "conversation.item.truncate" in names
    tr = [kw for n, kw in conn.sent if n == "conversation.item.truncate"][0]
    assert tr["item_id"] == "a7" and tr["content_index"] == 0


def test_text_line_and_olhar_and_quit(settings, store, embedder):
    local = FakeChatClient(queue=["[curioso] Vejo uma pessoa de óculos."])
    v, agent, quits = _voice(settings, store, embedder, local)
    conn = FakeConn()

    async def flow():
        await v._handle_line(conn, "oi Bip")
        await v._handle_line(conn, "/olhar")
        v.command_handler = lambda line: False
        await v._handle_line(conn, "/sair")

    asyncio.run(flow())
    items = [kw["item"] for n, kw in conn.sent if n == "conversation.item.create"]
    assert items[0]["role"] == "user" and items[0]["content"][0]["text"] == "oi Bip"
    assert items[1]["role"] == "system" and "óculos" in items[1]["content"][0]["text"]
    assert conn.names().count("response.create") == 2
    assert v.running is False and quits == [1]
    assert [e.role for e in store.recent_episodes("rt", 10)] == ["user", "obs"]


def test_proactive_greeting_and_presence_refresh(settings, store, embedder):
    pai = store.upsert_entity("Antônio", relation="pai")
    v, agent, _ = _voice(settings, store, embedder, proactive=True)
    conn = FakeConn()

    async def flow():
        await v._handle_presence(conn, [(pai.id, "Antônio")])
        await v._handle_event(conn, PerceptionEvent("chegou", f"e{pai.id}", pai.id, "Antônio", 0.0))

    asyncio.run(flow())
    assert v.state.present == ["Antônio (pai)"]
    upd = [kw for n, kw in conn.sent if n == "session.update"][0]["session"]
    assert upd["type"] == "realtime" and "Antônio (pai)" in upd["instructions"]
    nudge = [kw["item"] for n, kw in conn.sent if n == "conversation.item.create"][0]
    assert nudge["role"] == "system" and "Antônio" in nudge["content"][0]["text"]
    assert conn.names()[-1] == "response.create"


def test_echo_gate_and_resample():
    g = EchoGate()
    for _ in range(20):
        g.observe_idle(0.004)
    # eco: microfone a ~metade do nível tocado -> não interrompe, e aprende a razão
    for _ in range(10):
        assert not g.is_user_speaking(0.25, 0.5)
    assert 0.3 < g.ratio < 0.7
    # alguém fala por cima (bem acima do eco) por 2 blocos -> interrompe
    assert not g.is_user_speaking(0.9, 0.5)
    assert g.is_user_speaking(0.9, 0.5)
    x = np.linspace(-1, 1, 4800, dtype=np.float32)
    assert resample_linear(x, 48000, 24000).size == 2400
    assert resample_linear(x, 24000, 48000).size == 9600
    assert resample_linear(x, 24000, 24000) is x


def test_profile_child_mode_and_affect_in_voice_instructions(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    agent.set_profile({"personality": "brincalhao", "humanity": 95, "voice": "cedar", "speed": 1.2})
    text = voice_instructions(agent, settings)
    assert "Personalidade brincalhão" in text and "muito natural e expressiva" in text and "piada leve" in text
    cfg = session_config(settings, text, agent.profile)
    assert cfg["audio"]["output"]["voice"] == "cedar" and cfg["audio"]["output"]["speed"] == 1.2
    # criança falando: modo criança + restrições entram nas instruções da voz
    pedro = agent.kb.person("Pedro", relation_to_owner="filho", gender="M")
    agent.parental.set_age(pedro, 9)
    agent.parental.add_rule("não fale de videogame depois das 21h", child_id=pedro.id)
    agent.set_presence([pedro])
    text = voice_instructions(agent, settings)
    assert "## Modo criança" in text and "AMIGO de Pedro" in text and "## Restrições da família" in text and "videogame" in text
    # estado emocional notável vira dica de voz + bloco Agora
    agent.affect.update_text("QUE RAIVA, ODEIO ISSO!!!", speaker="Pedro")
    text = voice_instructions(agent, settings)
    assert "Adapte a sua voz" in text and "Estado emocional percebido" in text


def test_profile_change_reconnects_voice_and_prosody_runs_on_turn_end(settings, store, embedder):
    v, agent, _ = _voice(settings, store, embedder)
    conn = FakeConn()
    v._conn = conn
    v.connected = True
    # mudança só de velocidade/personalidade: aplica ao vivo (sem reconectar)
    agent.set_profile({"speed": 1.3})
    assert v._profile_dirty and not v._reconnect
    asyncio.run(v.apply_profile(conn))
    upd = [kw for n, kw in conn.sent if n == "session.update"][-1]["session"]
    assert upd["audio"]["output"]["speed"] == 1.3 and "instructions" in upd and not v._profile_dirty
    # troca de voz: pede reconexão (a Realtime API não troca a voz com áudio já emitido)
    agent.set_profile({"voice": "coral"})
    assert v._reconnect is True
    # prosódia: o áudio mandado ao servidor é acumulado e analisado no fim do turno
    v._reconnect = False
    sr = 24000
    t = np.arange(int(sr * 1.5)) / sr
    env = 0.5 * (1 + np.sin(2 * np.pi * 4 * t)) ** 2
    loud = (0.6 * env * sum(np.sin(2 * np.pi * 230 * k * t) / k for k in range(1, 6))).astype(np.float32)
    pcm = np.clip(loud * 32767, -32768, 32767).astype(np.int16).tobytes()

    async def flow():
        v._arm()
        for i in range(0, len(pcm), 4800):
            v._prosody.feed(np.frombuffer(pcm[i:i + 4800], dtype=np.int16).astype(np.float32) / 32768.0)
        await v.handle_event(conn, ev("input_audio_buffer.speech_stopped"))

    asyncio.run(flow())
    assert agent.affect.last_features is not None and agent.affect.last_features.loudness_db > -15
    assert v._prosody.seconds == 0.0


def test_guess_emotion():
    assert guess_emotion("Que legal, Leo!") == "feliz"
    assert guess_emotion("Sinto muito por isso.") == "triste"
    assert guess_emotion("Me conta mais, como assim?") == "curioso"
    assert guess_emotion("Te amo também, viu?") == "carinhoso"
    assert guess_emotion("Boa noite, vou dormir.") == "sono"
    assert guess_emotion("Ok.") == "neutro"


def test_ptt_arms_sends_and_disarms_on_server_turn_end(settings, store, embedder):
    settings.ptt = True
    v, agent, _ = _voice(settings, store, embedder)
    conn = FakeConn()
    v._conn = conn
    pcm = np.zeros(2400, dtype=np.int16).tobytes()

    async def flow():
        mic_q: asyncio.Queue = asyncio.Queue()
        send = asyncio.create_task(v._send_audio(conn, mic_q))
        # desarmado: áudio é descartado
        await mic_q.put((pcm, 0.01))
        await asyncio.sleep(0.05)
        assert conn.names().count("input_audio_buffer.append") == 0 and not v.armed
        # espaço: arma e passa a mandar
        await v._ptt_pressed()
        assert v.armed and v.state.mode == "listening"
        await mic_q.put((pcm, 0.05))
        await asyncio.sleep(0.05)
        assert conn.names().count("input_audio_buffer.append") == 1
        # servidor fecha o turno: desarma sozinho
        await v.handle_event(conn, ev("input_audio_buffer.speech_started", audio_start_ms=0, item_id="u1"))
        await v.handle_event(conn, ev("input_audio_buffer.speech_stopped"))
        assert not v.armed and v.state.mode == "thinking"
        await mic_q.put((pcm, 0.05))
        await asyncio.sleep(0.05)
        assert conn.names().count("input_audio_buffer.append") == 1
        send.cancel()

    asyncio.run(flow())


def test_ptt_manual_stop_sends_silence_and_space_interrupts(settings, store, embedder):
    settings.ptt = True
    v, agent, _ = _voice(settings, store, embedder)
    conn = FakeConn()
    v._conn = conn
    v.connected = True
    pcm = base64.b64encode(np.zeros(24000, dtype=np.int16).tobytes()).decode()

    async def flow():
        await v._ptt_pressed()  # arma
        v._speech_seen = True
        await v._ptt_pressed()  # parada manual depois de falar -> 1 s de silêncio e modo pensando
        assert not v.armed and v.state.mode == "thinking"
        assert conn.names().count("input_audio_buffer.append") == 10
        # robô começa a falar; espaço no meio = interrompe e volta a ouvir
        await v.handle_event(conn, ev("response.created"))
        await v.handle_event(conn, ev("response.output_audio.delta", item_id="a1", delta=pcm))
        assert v.player.playing
        await v._ptt_pressed()
        assert not v.player.playing and v.armed and v.state.mode == "listening"
        assert "response.cancel" in conn.names() and "conversation.item.truncate" in conn.names()
        # força o turno se o servidor não fechar sozinho
        v._manual_stop_at = 1.0
        v._response_active = False
        await v._force_turn(conn)
        assert "input_audio_buffer.commit" in conn.names()

    asyncio.run(flow())


def test_ptt_timeout_without_speech(settings, store, embedder):
    settings.ptt = True
    settings.ptt_timeout_s = 0.01
    v, agent, _ = _voice(settings, store, embedder)
    conn = FakeConn()
    v._conn = conn

    async def flow():
        mic_q: asyncio.Queue = asyncio.Queue()
        send = asyncio.create_task(v._send_audio(conn, mic_q))
        await v._ptt_pressed()
        await asyncio.sleep(0.02)
        await mic_q.put((np.zeros(2400, dtype=np.int16).tobytes(), 0.001))
        await asyncio.sleep(0.05)
        assert not v.armed and v.state.mode == "idle"
        send.cancel()

    asyncio.run(flow())


def test_introduction_links_face_to_person(settings, store, embedder):
    v, agent, _ = _voice(settings, store, embedder)
    conn = FakeConn()
    # um rosto desconhecido na câmera
    emb = np.random.RandomState(3).randn(128).astype(np.float32)
    emb /= np.linalg.norm(emb)
    face = Face(box=(0, 0, 100, 100), score=0.9, embedding=emb)
    v.perception._last_faces = [face]
    v.perception.tracks["desconhecido"] = _Track(key="desconhecido", entity_id=None, name=None, present=True)
    agent.set_presence([None])

    async def flow():
        await v.handle_event(conn, ev("conversation.item.input_audio_transcription.completed", transcript="Oi Bip, sou o Leo!"))

    asyncio.run(flow())
    leo = store.find_entity("Leo")
    assert leo is not None and leo.relation == "dono" and store.count_faces(leo.id) == 1
    assert v.state.present == ["Leo (dono)"] and agent.presence[0].entity.id == leo.id
    assert v.perception.present() == [(leo.id, "Leo")]  # o rastro 'desconhecido' virou Leo, sem novo evento
    upd = [kw for n, kw in conn.sent if n == "session.update"][-1]["session"]
    assert "Leo (dono)" in upd["instructions"]
    # a ferramenta `apresentar` com a mesma pessoa logo depois não duplica a amostra
    out = run_tool(agent, v.perception, "apresentar", {"nome": "Leo"}, v.linker)
    assert "Já tinha" in out and store.count_faces(leo.id) == 1
    # a noiva chega, se apresenta -> nova pessoa com relação, reconhecível depois
    emb2 = np.random.RandomState(9).randn(128).astype(np.float32)
    emb2 /= np.linalg.norm(emb2)
    v.perception._last_faces = [Face(box=(0, 0, 90, 90), score=0.9, embedding=emb2), face]
    out = run_tool(agent, v.perception, "apresentar", {"nome": "Larissa", "relacao": "noiva", "a_propria_pessoa": True}, v.linker)
    lari = store.find_entity("Larissa")
    assert lari and lari.relation == "noiva" and store.count_faces(lari.id) == 1 and "Larissa (noiva)" in out
    assert v.perception.identify(emb2)[:2] == (lari.id, "Larissa")
    assert sorted(p.label for p in agent.presence) == ["Larissa (noiva)", "Leo (dono)"]


def test_busca_opcional_na_sessao_e_memoria_privada_fora_das_instrucoes(settings, store, embedder):
    v, agent, _ = _voice(settings, store, embedder)
    assert "buscar_internet" not in [t["name"] for t in session_config(settings, "x")["tools"]]
    settings.search_enabled = True
    assert "buscar_internet" in [t["name"] for t in session_config(settings, "x")["tools"]]
    store.add_fact(Fact(id=None, layer="owner", text="segredo de saúde", sensitivity="privada"), embedder.embed(["x"])[0])
    assert "segredo de saúde" not in voice_instructions(agent, settings)
    assert "buscar_internet" in voice_instructions(agent, settings)


def test_busca_nao_interrompe_escuta_nem_segura_cadeado(settings, store, embedder, monkeypatch):
    settings.search_enabled = True
    v, agent, _ = _voice(settings, store, embedder)
    conn = FakeConn()
    started, release = asyncio.Event(), asyncio.Event()
    queries = []

    async def fake_search(query, *, timeout_s, max_results):
        queries.append(query)
        started.set()
        await release.wait()
        return 'Resultados públicos: [{"trecho": "Eclipse", "fonte": "https://exemplo.org/eclipse"}]'

    monkeypatch.setattr(rtmod, "search_web", fake_search)

    async def flow():
        v._work = asyncio.Queue()
        await v.handle_event(conn, ev("response.function_call_arguments.done", call_id="c1", name="buscar_internet",
                                      arguments=json.dumps({"consulta": "eclipse solar 2026"})))
        await asyncio.wait_for(started.wait(), 2)
        assert agent.lock.acquire(blocking=False)
        agent.lock.release()
        await asyncio.wait_for(v.handle_event(conn, ev("input_audio_buffer.speech_started")), 0.2)
        assert v.state.mode == "listening"
        release.set()
        await asyncio.gather(*v._bg)
        assert "response.create" in conn.names()
        out = [kw["item"]["output"] for name, kw in conn.sent if name == "conversation.item.create"]
        assert "https://exemplo.org/eclipse" in out[0]
        await v._handle_tool(conn, "c2", "buscar_internet", json.dumps({"consulta": "telefone do Leo"}))
        assert queries == ["eclipse solar 2026"]
        assert "recusada" in [kw["item"]["output"] for name, kw in conn.sent if name == "conversation.item.create"][-1]
        v._work = None

    asyncio.run(flow())
    v.executor.shutdown(wait=True)
    v.tool_executor.shutdown(wait=True)


def test_board_speech_is_heard_and_the_reply_goes_back_to_the_board(settings, store, embedder):
    from brain.mesh.bridge import BOARD_NOTE

    v, agent, _ = _voice(settings, store, embedder)
    conn = FakeConn()
    got = []
    v.on_board_reply = lambda text, origin: got.append((text, origin))
    v.jobs.put(("heard", ("/sair que horas são?", "placa")))  # transcrição nunca vira comando

    async def flow():
        task = asyncio.ensure_future(v._poll_jobs(conn))
        for _ in range(100):
            await asyncio.sleep(0.01)
            if "response.create" in conn.names():
                break
        v.running = False
        await task
        await v.handle_event(conn, ev("response.output_audio_transcript.done", transcript="São dez horas."))
        await v.handle_event(conn, ev("response.output_audio_transcript.done", transcript="Outra resposta, do notebook."))

    asyncio.run(flow())
    items = [kw["item"] for n, kw in conn.sent if n == "conversation.item.create"]
    assert items[0]["role"] == "system" and BOARD_NOTE in items[0]["content"][0]["text"]
    assert items[1]["role"] == "user" and items[1]["content"][0]["text"] == "sair que horas são?"
    assert got == [("São dez horas.", "placa")]  # só a primeira resposta depois da fala da placa


def test_board_reply_window_expires(settings, store, embedder, monkeypatch):
    v, agent, _ = _voice(settings, store, embedder)
    got = []
    v.on_board_reply = lambda text, origin: got.append(text)
    v._board_origin = ("placa", rtmod.time.time() - rtmod.BOARD_REPLY_WINDOW_S - 1)
    v._board_reply("tarde demais")
    assert got == [] and v._board_origin is None
