"""O cadeado do agente nunca fica preso durante as chamadas lentas ao modelo: painel, voz e visão continuam vivos."""

import threading
import time

from brain.core.agent import Agent
from brain.llm.client import FakeChatClient
from brain.router.classifier import Router


def _agent(settings, store, embedder, local):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, local, None, router, session_id="conc")


class _ProbeLLM(FakeChatClient):
    """Durante cada chamada, outra thread tenta pegar o cadeado do agente: tem que conseguir na hora."""

    def __init__(self):
        super().__init__(responder=self._reply)
        self.agent = None
        self.lock_free_during_call: list[bool] = []
        self.inflight_seen: list[int] = []

    def _reply(self, messages, thinking, json_mode):
        got = {"ok": False}

        def probe():
            got["ok"] = self.agent.lock.acquire(timeout=0.5)
            if got["ok"]:
                self.agent.lock.release()

        t = threading.Thread(target=probe)
        t.start()
        t.join()
        self.lock_free_during_call.append(got["ok"])
        self.inflight_seen.append(self.agent.inflight)
        if json_mode:
            return '{"fatos": [], "ajustes": [], "propostas": []}'
        if not isinstance(messages[-1].get("content"), str):
            return "[curioso] Vejo um gato."
        return "[feliz] oi!"


def test_lock_is_released_while_the_model_thinks(settings, store, embedder):
    llm = _ProbeLLM()
    agent = _agent(settings, store, embedder, llm)
    llm.agent = agent
    reply = agent.respond("oi Bip")
    assert reply.text == "oi!" and llm.lock_free_during_call == [True] and llm.inflight_seen == [1] and agent.inflight == 0
    agent.look("AAAA", "o que você está vendo?", as_turn=True)
    assert llm.lock_free_during_call[-1] is True
    # o sono (consolidação + reflexão) também solta o cadeado nas chamadas ao modelo
    for i in range(7):
        agent.respond(f"fala {i} do Leo")
    n = len(llm.lock_free_during_call)
    rep = agent.sleep()
    assert len(llm.lock_free_during_call) > n and all(llm.lock_free_during_call[n:]) and not rep.errors
    # mesmo com o cadeado preso por outra thread, a parte lenta do turno não espera por ele
    assert agent.lock.acquire(blocking=False)
    agent.lock.release()


def test_consolidation_runs_in_background_when_async(settings, store, embedder):
    settings.consolidate_every_n_turns = 3
    settings.consolidate_async = True
    llm = _ProbeLLM()
    agent = _agent(settings, store, embedder, llm)
    llm.agent = agent
    done = threading.Event()
    agent.on_sleep.append(lambda rep: done.set())
    for i in range(3):
        reply = agent.respond(f"fala {i}")
    assert reply.consolidation is None  # a resposta não esperou o sono
    assert done.wait(5.0) and agent.last_sleep is not None and agent.inflight == 0
    agent._sleep_thread.join(timeout=5)  # noqa: SLF001 - não deixa thread viva usando o banco depois do teste


def test_sim_worker_does_not_hold_the_lock_during_speech(settings, store, embedder):
    import pytest

    pytest.importorskip("cv2")
    from brain.sim.camera import FakeCamera
    from brain.sim.perception import Perception
    from brain.sim.run import Simulator
    from test_voiceid import StubEngine

    llm = _ProbeLLM()
    agent = _agent(settings, store, embedder, llm)
    llm.agent = agent
    sim = Simulator(agent, Perception(StubEngine()), FakeCamera(), settings, window=None, renderer=None, debug=False)
    sim.running = True
    worker = threading.Thread(target=sim._worker, daemon=True)  # noqa: SLF001
    worker.start()
    sim.jobs.put(("line", "oi Bip"))
    t0 = time.time()
    while not llm.lock_free_during_call and time.time() - t0 < 5:
        time.sleep(0.02)
    assert sim.drain(5.0)
    sim.running = False
    worker.join(timeout=2)
    sim.loop.stop(timeout=1.0)
    assert llm.lock_free_during_call and llm.lock_free_during_call[0] is True


class _TimedSpeech:
    """Fala falsa que dura `dur` segundos (como o `say` de verdade)."""

    def __init__(self, text, dur, log):
        self.proc, self.text, self.t0, self.dur, self.log = object(), text, time.time(), dur, log
        log.append(("início", text, self.t0))
        self._ended = False

    def alive(self):
        alive = time.time() - self.t0 < self.dur
        if not alive and not self._ended:
            self._ended = True
            self.log.append(("fim", self.text, time.time()))
        return alive

    def stop(self):
        self.dur = 0.0
        self.alive()


class _TimedTTS:
    name = "tts-cronometrado"

    def __init__(self, dur=0.25):
        self.dur, self.log, self.spoken = dur, [], []

    def speak(self, text):
        self.spoken.append(text)
        return _TimedSpeech(text, self.dur, self.log)


def test_faster_question_answers_first_and_slow_one_waits_for_the_speech_to_end(settings, store, embedder):
    import pytest

    pytest.importorskip("cv2")
    from brain.router.classifier import RouteDecision
    from brain.sim.camera import FakeCamera
    from brain.sim.perception import Perception
    from brain.sim.run import Simulator
    from test_voiceid import StubEngine

    def slow_cloud(messages, thinking, json_mode):
        time.sleep(0.3)
        return "[curioso] A demorada"

    def fast_local(messages, thinking, json_mode):
        time.sleep(0.03)
        return '{"fatos": []}' if json_mode else "[feliz] B rápida"

    router = Router(settings)
    router.load()
    agent = Agent(settings, store, embedder, FakeChatClient(responder=fast_local), FakeChatClient(responder=slow_cloud, name="nuvem"), router, session_id="ab")
    agent.router.decide = lambda text, *a, **k: RouteDecision(route="cloud" if "nuvem" in text else "local", probs={}, source="forcado", reasons=[])
    tts = _TimedTTS(0.6)  # B fala por 0,6 s; A fica pronta ~0,3 s depois de começar — no meio da fala de B
    sim = Simulator(agent, Perception(StubEngine()), FakeCamera(), settings, window=None, renderer=None, tts=tts, debug=False)
    try:
        a = sim._respond("pergunta A, que vai pra nuvem e demora")
        time.sleep(0.02)
        b = sim._respond("pergunta B")
        assert sim.drain(5.0)
        assert tts.spoken == ["B rápida", "A demorada"]  # B chegou depois, ficou pronta antes, falou antes
        events = {(kind, text): ts for kind, text, ts in tts.log}
        assert a.finished < events[("fim", "B rápida")]  # A terminou no meio da fala de B…
        assert events[("início", "A demorada")] >= events[("fim", "B rápida")]  # …e esperou a vez certa
        assert a.state == b.state == "delivered" and sim.state.mode == "idle"
        eps = [(e.role, e.text) for e in store.recent_episodes("ab", 10)]
        assert ("robot", "B rápida") in eps and ("robot", "A demorada") in eps
    finally:
        sim.loop.stop(timeout=1.0)


def test_model_failure_gives_a_spoken_fallback_not_silence(settings, store, embedder):
    import pytest

    pytest.importorskip("cv2")
    from brain.sim.camera import FakeCamera
    from brain.sim.perception import Perception
    from brain.sim.run import Simulator
    from test_voiceid import StubEngine

    def down(messages, thinking, json_mode):
        raise ConnectionError("connection refused: ollama não está rodando")

    router = Router(settings)
    router.load()
    agent = Agent(settings, store, embedder, FakeChatClient(responder=down), None, router, session_id="down")
    tts = _TimedTTS(0.01)
    sim = Simulator(agent, Perception(StubEngine()), FakeCamera(), settings, window=None, renderer=None, tts=tts, debug=False)
    try:
        t = sim._respond("oi Bip")
        assert sim.drain(5.0)
        assert t.state == "delivered" and tts.spoken and "pode" in tts.spoken[0].lower()  # resposta de reserva, falada
        gated = agent.local.snapshot()
        assert gated["errors"] >= 2  # tentou de novo (erro transitório) antes de desistir
        # mais duas falhas abrem o disjuntor: a próxima resposta sai na hora, sem esperar timeout de rede
        sim._respond("tá aí?")
        assert sim.drain(5.0)
        t0 = time.time()
        sim._respond("e agora?")
        assert sim.drain(5.0) and time.time() - t0 < 1.0 and agent.local.breaker_open
        assert len(tts.spoken) == 3
    finally:
        sim.loop.stop(timeout=1.0)
