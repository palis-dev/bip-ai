"""A voz em tempo real nunca para de ouvir: o "sono", o cadeado ocupado, ferramentas lentas e quedas da conexão
não seguram a leitura dos eventos (o que derrubava a sessão com "1011 keepalive ping timeout" e deixava o Bip surdo)."""

from __future__ import annotations

import asyncio
import base64
import queue
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from brain.core.agent import Agent  # noqa: E402
from brain.llm.client import FakeChatClient  # noqa: E402
from brain.router.classifier import Router  # noqa: E402
from brain.sim import realtime as rtmod  # noqa: E402
from brain.sim.face_window import FaceState  # noqa: E402
from brain.sim.perception import Perception  # noqa: E402
from brain.sim.realtime import RealtimeVoice  # noqa: E402


class StubEngine:
    recognizes = True

    def detect(self, frame):
        return []


class LiveConn:
    """Conexão falsa com eventos chegando por uma fila (como o SDK) e registro do que foi enviado."""

    DROP = object()

    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        self.events: asyncio.Queue | None = None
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

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.events is None:
            self.events = asyncio.Queue()
        item = await self.events.get()
        if item is LiveConn.DROP:
            raise ConnectionError("sent 1011 (internal error) keepalive ping timeout; no close frame received")
        return item


class FakeClient:
    def __init__(self, conns):
        self.conns = list(conns)
        self.calls: list[dict] = []
        self.realtime = SimpleNamespace(connect=self._connect)

    def _connect(self, **kw):
        self.calls.append(kw)
        conn = self.conns.pop(0)

        class CM:
            async def __aenter__(self_inner):
                return conn

            async def __aexit__(self_inner, *a):
                return False

        return CM()


class FakeMic:
    def __init__(self, loop, q):
        self.started = False

    def start(self):
        self.started = True

    def stop(self):
        self.started = False


def ev(type_, **kw):
    return SimpleNamespace(type=type_, **kw)


def _voice(settings, store, embedder, **over):
    s = settings.model_copy(update={"ptt": True, **over})
    router = Router(s)
    router.load()
    agent = Agent(s, store, embedder, FakeChatClient(), None, router, session_id="rt")
    perception = Perception(StubEngine())
    perception.update_frame(np.zeros((480, 640, 3), dtype=np.uint8))
    v = RealtimeVoice(agent, perception, s, FaceState(), queue.Queue(), queue.Queue(), command_handler=lambda line: True)
    v.player.start = lambda: None  # sem alto-falante nos testes
    return v, agent


def _close(v) -> None:
    """Espera as threads da voz terminarem antes de o banco fechar (o teardown do `store`)."""
    for ex in (v.executor, v.tool_executor):
        ex.shutdown(wait=True)


def _hold_lock(agent, seconds: float) -> threading.Thread:
    got = threading.Event()

    def hold():
        with agent.lock:
            got.set()
            time.sleep(seconds)

    th = threading.Thread(target=hold, daemon=True)
    th.start()
    got.wait(2)
    return th


def _messages(v) -> list[str]:
    out = []
    while True:
        try:
            out.append(str(v.out.get_nowait()[1]))
        except queue.Empty:
            return out


async def _timed(coro) -> float:
    t0 = time.perf_counter()
    await coro
    return time.perf_counter() - t0


def test_sleep_on_response_done_never_blocks_the_voice(settings, store, embedder):
    v, agent = _voice(settings, store, embedder, consolidate_every_n_turns=1)
    slept = threading.Event()

    def slow_sleep():  # o "sono" de verdade chama o modelo local várias vezes: dezenas de segundos
        time.sleep(1.5)
        slept.set()
        from brain.memory.consolidation import ConsolidationReport

        return ConsolidationReport()

    agent.sleep = slow_sleep
    conn = LiveConn()

    async def flow():
        v._work = asyncio.Queue()
        worker = asyncio.create_task(v._work_loop())
        dt = await _timed(v.handle_event(conn, ev("response.done")))
        assert dt < 0.2  # antes: segurava a leitura dos eventos (e o cadeado) durante o sono inteiro
        dt2 = await _timed(v.handle_event(conn, ev("input_audio_buffer.speech_started", audio_start_ms=0, item_id="u1")))
        assert dt2 < 0.2 and v.state.mode == "listening" and v._speech_seen
        worker.cancel()

    asyncio.run(flow())
    assert slept.wait(5)
    deadline = time.time() + 3
    while not v._instructions_dirty and time.time() < deadline:
        time.sleep(0.02)
    assert v._instructions_dirty  # quando o sono termina, a voz recebe as memórias novas
    _close(v)


def test_busy_brain_lock_does_not_stall_event_reading(settings, store, embedder):
    v, agent = _voice(settings, store, embedder)
    conn = LiveConn()
    pcm = base64.b64encode(np.zeros(2400, dtype=np.int16).tobytes()).decode()

    async def flow():
        v._work = asyncio.Queue()
        worker = asyncio.create_task(v._work_loop())
        holder = _hold_lock(agent, 1.5)  # painel/sono/evolução com o cadeado
        durations = [
            await _timed(v.handle_event(conn, ev("input_audio_buffer.speech_stopped"))),
            await _timed(v.handle_event(conn, ev("conversation.item.input_audio_transcription.completed", transcript="oi Bip, tudo bem?"))),
            await _timed(v.handle_event(conn, ev("response.created"))),
            await _timed(v.handle_event(conn, ev("response.output_audio.delta", item_id="a1", delta=pcm))),
            await _timed(v.handle_event(conn, ev("response.output_audio_transcript.done", transcript="Tudo ótimo!"))),
            await _timed(v.handle_event(conn, ev("response.done"))),
        ]
        assert max(durations) < 0.2, durations
        assert v.state.mode == "speaking" and v.state.caption.endswith("oi Bip, tudo bem?")
        await asyncio.get_running_loop().run_in_executor(None, holder.join)
        deadline = time.time() + 5
        while len(store.recent_episodes("rt", 10)) < 2 and time.time() < deadline:
            await asyncio.sleep(0.05)
        worker.cancel()

    asyncio.run(flow())
    assert [e.role for e in store.recent_episodes("rt", 10)] == ["user", "robot"]  # gravou tudo, em ordem, depois
    _close(v)


def test_agent_call_times_out_instead_of_hanging(settings, store, embedder):
    v, agent = _voice(settings, store, embedder)
    holder = _hold_lock(agent, 3.0)

    async def flow():
        t0 = time.perf_counter()
        with pytest.raises(TimeoutError):
            await v._agent(lambda: 1, timeout=0.3)
        return time.perf_counter() - t0

    assert asyncio.run(flow()) < 1.5
    holder.join()
    assert v.stats.timeouts == 1  # contado (o painel mostra quantas vezes a voz seguiu sem esperar o cérebro)
    _close(v)


def test_slow_tool_and_slow_command_run_aside(settings, store, embedder, monkeypatch):
    v, agent = _voice(settings, store, embedder)
    conn = LiveConn()
    monkeypatch.setitem(rtmod.TOOL_TIMEOUT_S, "olhar", 0.4)

    def slow_tool(*a, **k):
        time.sleep(1.0)
        return "vi um gato"

    monkeypatch.setattr(rtmod, "run_tool", slow_tool)
    calls = []
    v.command_handler = lambda line: (time.sleep(0.8), calls.append(line))[1] or True

    async def flow():
        v._work = asyncio.Queue()
        worker = asyncio.create_task(v._work_loop())
        dt = await _timed(v.handle_event(conn, ev("response.function_call_arguments.done", call_id="c9", name="olhar", arguments="{}")))
        dt2 = await _timed(v._handle_line(conn, "/dormir"))
        assert dt < 0.1 and dt2 < 0.1
        await asyncio.sleep(1.3)
        worker.cancel()

    asyncio.run(flow())
    out = [kw["item"]["output"] for n, kw in conn.sent if n == "conversation.item.create"]
    assert out and "não deu tempo" in out[0]  # passou do prazo: o modelo de voz segue sem a ferramenta
    assert "response.create" in conn.names() and calls == ["/dormir"]
    _close(v)


def test_stall_watchdog_returns_to_listening(settings, store, embedder):
    v, _ = _voice(settings, store, embedder)
    conn = LiveConn()
    v.state.mode = "thinking"
    v._last_event_at = time.time() - 120
    asyncio.run(v._check_stall(conn))
    assert v.state.mode == "idle" and v.stats.stalls == 1 and any("pode falar de novo" in m for m in _messages(v))
    v._response_active = True
    v.state.mode = "thinking"
    v._last_event_at = time.time() - 120
    asyncio.run(v._check_stall(conn))
    assert not v._response_active and "response.cancel" in conn.names() and v.stats.stalls == 2


def test_reconnects_after_keepalive_timeout_even_with_busy_brain(settings, store, embedder, monkeypatch):
    v, agent = _voice(settings, store, embedder)
    first, second = LiveConn(), LiveConn()
    client = FakeClient([first, second])
    monkeypatch.setattr(rtmod.asyncio, "sleep", _fast_sleep(asyncio.sleep))
    monkeypatch.setattr(rtmod, "INSTRUCTIONS_TIMEOUT_S", 0.3)
    results: dict = {}

    async def scenario():
        main = asyncio.create_task(v._main(client=client, mic_factory=FakeMic))
        await _until(lambda: v.connected)
        assert v._instructions and "session.update" in first.names()
        v._arm()  # a pessoa apertou espaço…
        first.events.put_nowait(ev("input_audio_buffer.speech_started", audio_start_ms=0, item_id="u1"))
        await asyncio.sleep(0.05)
        holder = _hold_lock(agent, 4.0)  # …e o cérebro está ocupado quando a conexão cai
        first.events.put_nowait(LiveConn.DROP)
        await _until(lambda: v._attempt == 1 or v.stats.reconnects == 1)
        results["reset"] = (v.state.mode, v.armed, v._response_active)
        await _until(lambda: v.connected and v._attempt == 0, timeout=8)
        results["second_update"] = "session.update" in second.names()
        v.running = False
        await asyncio.wait_for(main, 5)
        holder.join()

    asyncio.run(scenario())
    assert results["reset"] == ("idle", False, False)  # nada preso entre uma sessão e outra
    assert results["second_update"] and len(client.calls) == 2
    opts = client.calls[0]["websocket_connection_options"]
    assert opts["ping_timeout"] >= 30 and opts["max_queue"] >= 1024
    assert v.stats.reconnects == 1 and any("de volta" in m for m in _messages(v))
    _close(v)


def _fast_sleep(real_sleep):
    async def fast(delay, *a, **k):
        return await real_sleep(min(delay, 0.05), *a, **k)

    return fast


async def _until(cond, timeout: float = 5.0) -> None:
    end = time.time() + timeout
    while not cond():
        if time.time() > end:
            raise AssertionError("condição não aconteceu a tempo")
        await asyncio.sleep(0.02)
