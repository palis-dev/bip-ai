import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from brain.core.agent import Agent  # noqa: E402
from brain.llm.client import FakeChatClient  # noqa: E402
from brain.memory.models import Fact  # noqa: E402
from brain.router.classifier import Router  # noqa: E402
from brain.sim.camera import FakeCamera  # noqa: E402
from brain.sim.perception import Face, Perception, PerceptionEvent  # noqa: E402
from brain.sim.run import KEY_SPACE, Simulator  # noqa: E402
from brain.sim.voice import Speech  # noqa: E402


class FakeRecorder:
    sample_rate = 16000

    def __init__(self, spoke=True):
        self.active = False
        self.level = 0.0
        self.should_stop = False
        self._spoke = spoke
        self.starts = 0

    def start(self):
        self.active = True
        self.starts += 1

    def stop(self):
        self.active = False
        return np.ones(16000, dtype=np.float32) * 0.1

    @property
    def spoke(self):
        return self._spoke


class FakeSTT:
    name = "fake-stt"

    def __init__(self, text="o que meu pai gosta?"):
        self.text = text

    def transcribe(self, audio, sample_rate=16000):
        return self.text


class FakeTTS:
    name = "fake-tts"

    def __init__(self):
        self.spoken = []

    def speak(self, text):
        self.spoken.append(text)
        return Speech(None, text)


class StubEngine:
    recognizes = True

    def detect(self, frame):
        return []


@pytest.fixture(autouse=True)
def _stop_loops():
    sims = []
    yield sims
    for sim in sims:
        sim.loop.stop(timeout=1.0)


def _sim(settings, store, embedder, local, *, recorder=None, stt=None, tts=None, proactive=False, registry=None):
    router = Router(settings)
    router.load()
    agent = Agent(settings, store, embedder, local, None, router, session_id="sim")
    perception = Perception(StubEngine())
    sim = Simulator(agent, perception, FakeCamera(), settings, window=None, recorder=recorder, stt=stt, tts=tts,
                    proactive=proactive, describe_unknown=False, debug=True)
    if registry is not None:
        registry.append(sim)
    return sim


def test_voice_turn_transcribes_responds_and_speaks(settings, store, embedder, _stop_loops):
    pai = store.upsert_entity("Antônio", relation="pai")
    t = "Antônio adora pescar"
    store.add_fact(Fact(id=None, layer="people", entity_id=pai.id, text=t, importance=4), embedder.embed([t])[0])
    local = FakeChatClient(queue=["[carinhoso] Pescar! Ele adora."])
    rec, stt, tts = FakeRecorder(), FakeSTT(), FakeTTS()
    sim = _sim(settings, store, embedder, local, recorder=rec, stt=stt, tts=tts, registry=_stop_loops)

    sim.handle_key(KEY_SPACE)
    assert sim.state.mode == "listening" and rec.starts == 1
    sim.handle_key(KEY_SPACE)  # para de ouvir -> enfileira o áudio
    assert sim.state.mode == "thinking"
    kind, audio = sim.jobs.get_nowait()
    assert kind == "audio" and audio.size == 16000
    sim._handle_audio(audio)  # o que a thread de trabalho faria: vira tarefas do event loop (transcrever → responder)
    assert sim.drain(5.0)  # o que a thread principal faria: entrega na hora certa
    assert tts.spoken == ["Pescar! Ele adora."]
    assert sim.state.caption == "Leo: o que meu pai gosta?"
    sim._drain_output()
    assert sim.state.subtitle == "Pescar! Ele adora." and sim.state.emotion == "carinhoso"
    assert sim.state.mode == "idle"
    assert store.route_stats() == {"local": 1}


def test_space_without_recorder_explains(settings, store, embedder):
    sim = _sim(settings, store, embedder, FakeChatClient())
    sim.handle_key(KEY_SPACE)
    kind, msg = sim.out.get_nowait()
    assert kind == "msg" and "voz desligada" in msg and sim.state.mode == "idle"


def test_listening_with_no_speech_goes_idle(settings, store, embedder):
    rec = FakeRecorder(spoke=False)
    sim = _sim(settings, store, embedder, FakeChatClient(), recorder=rec, stt=FakeSTT(), tts=FakeTTS())
    sim.toggle_listening()
    sim.finish_listening()
    assert sim.state.mode == "idle" and sim.jobs.empty()
    kind, msg = sim.out.get_nowait()
    assert "não ouvi" in msg


def test_keys_toggle_debug_camera_and_quit(settings, store, embedder):
    sim = _sim(settings, store, embedder, FakeChatClient())
    assert sim.state.debug and sim.state.show_camera
    sim.handle_key(ord("d"))
    sim.handle_key(ord("c"))
    assert not sim.state.debug and not sim.state.show_camera
    sim.handle_key(ord("o"))
    assert sim.jobs.get_nowait() == ("line", "/olhar")
    sim.handle_key(27)
    assert sim.running is False


def test_demo_greets_known_person_with_voice(settings, store, embedder, _stop_loops):
    pai = store.upsert_entity("Antônio", relation="pai")
    local = FakeChatClient(queue=["[feliz] Oi, Antônio! Que bom te ver."])
    tts = FakeTTS()
    sim = _sim(settings, store, embedder, local, tts=tts, proactive=True, registry=_stop_loops)
    ev = PerceptionEvent("chegou", f"e{pai.id}", pai.id, "Antônio", 0.0, face=Face(box=(0, 0, 10, 10), score=0.9))
    sim._handle_event(ev)
    assert sim.drain(5.0, include_background=True)
    assert tts.spoken == ["Oi, Antônio! Que bom te ver."]
    assert [e.role for e in store.recent_episodes("sim", 10)] == ["obs", "robot"]
    sim._handle_presence([(pai.id, "Antônio")])
    assert sim.state.present == ["Antônio (pai)"]


def test_text_line_also_speaks(settings, store, embedder, _stop_loops):
    tts = FakeTTS()
    sim = _sim(settings, store, embedder, FakeChatClient(queue=["[feliz] Oi!"]), tts=tts, registry=_stop_loops)
    sim._handle_line("oi")
    assert sim.drain(5.0)
    assert tts.spoken == ["Oi!"]
    sim._handle_line("/falar teste de voz")
    assert tts.spoken[-1] == "teste de voz" and sim.state.subtitle == "teste de voz"


def test_selfcode_announce_waits_for_turn_and_restart_stops_loop(settings, store, embedder, _stop_loops):
    tts = FakeTTS()
    sim = _sim(settings, store, embedder, FakeChatClient(queue=["[feliz] oi"]), tts=tts, registry=_stop_loops)
    assert sim.agent.selfcode is not None and sim.agent.selfcode.announce == sim.announce
    sim.loop.start()
    sim.announce("Preparei uma proposta de mudança no meu código.")
    assert sim.drain(5, include_background=True)
    assert "Preparei uma proposta de mudança no meu código." in tts.spoken
    sim.agent.selfcode.restart_handler("aplicar a proposta #1")
    assert sim.running is False and sim.restart_reason == "aplicar a proposta #1" and sim.state.mode == "thinking"
    sim.agent.selfcode.close()
