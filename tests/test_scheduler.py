"""Event loop do cérebro: ordem, entrega na hora certa, falhas, preempção e estresse."""

import random
import threading
import time

import pytest

from brain.core.scheduler import BrainLoop, GatedChat, ModelUnavailable, Preempted, Priority, PriorityGate, Task, TaskCancelled
from brain.llm.client import ChatResult


def _wait(pred, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def loop():
    lp = BrainLoop(workers=3)
    lp.start()
    yield lp
    lp.stop(timeout=1.0)


class SlowLLM:
    """Modelo falso: dorme `delay(messages)` em passos curtos; respeita `cancel_event` (como o streaming real)."""

    name = model = "slow"
    supports_cancel = True

    def __init__(self, delay=lambda m: 0.05, fail: Exception | None = None, fail_times: int = 0):
        self.delay = delay
        self.fail = fail
        self.fail_times = fail_times
        self.calls = 0
        self.log: list[tuple[str, float, float]] = []  # (texto, início, fim)
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def chat(self, messages, *, thinking=False, max_tokens=None, temperature=None, json_mode=False, timeout_s=None, cancel_event=None):
        text = messages[-1]["content"]
        with self._lock:
            self.calls += 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            fail_now = self.fail is not None and self.calls <= self.fail_times
        t0 = time.time()
        try:
            if fail_now:
                raise self.fail
            end = t0 + self.delay(messages)
            while time.time() < end:
                if cancel_event is not None and cancel_event.is_set():
                    raise Preempted("interrompida")
                time.sleep(0.005)
            return ChatResult(text=f"ok:{text}", model="slow", latency_s=time.time() - t0)
        finally:
            with self._lock:
                self.active -= 1
                self.log.append((text, t0, time.time()))


def _msg(text):
    return [{"role": "user", "content": text}]


# ============================================================================ fila e ordem
def test_shorter_task_overtakes_a_longer_one_still_queued():
    lp = BrainLoop(workers=1)  # um worker: A e B disputam a vez
    order = []
    block = threading.Event()
    lp.submit(Task(kind="bloqueio", fn=lambda ctx: block.wait(2), est_s=1))
    lp.start()
    assert _wait(lambda: lp.snapshot()["active"])
    a = lp.submit(Task(kind="A", fn=lambda ctx: order.append("A"), est_s=8.0))
    time.sleep(0.02)
    b = lp.submit(Task(kind="B", fn=lambda ctx: order.append("B"), est_s=1.0))
    block.set()
    assert _wait(lambda: a.done_event.is_set() and b.done_event.is_set())
    assert order == ["B", "A"]  # B chegou depois, mas é mais curta
    lp.stop()


def test_priority_beats_cost_and_aging_prevents_starvation():
    lp = BrainLoop(workers=1)
    order = []
    block = threading.Event()
    lp.submit(Task(kind="bloqueio", fn=lambda ctx: block.wait(2)))
    lp.start()
    assert _wait(lambda: lp.snapshot()["active"])
    old_bg = lp.submit(Task(kind="fundo-velho", fn=lambda ctx: order.append("fundo"), priority=Priority.BACKGROUND, est_s=0.1))
    lp.submit(Task(kind="interativa", fn=lambda ctx: order.append("interativa"), priority=Priority.INTERACTIVE, est_s=20.0))
    old_long = lp.submit(Task(kind="longa", fn=lambda ctx: order.append("longa"), priority=Priority.REACTIVE, est_s=10.0))
    old_long.created -= 60  # esperou muito: o envelhecimento a põe na frente da curta que acabou de chegar
    lp.submit(Task(kind="curta", fn=lambda ctx: order.append("curta"), priority=Priority.REACTIVE, est_s=1.0))
    block.set()
    assert _wait(lambda: old_bg.done_event.is_set())
    assert order == ["interativa", "longa", "curta", "fundo"]
    lp.stop()


def test_lane_capacity_limits_parallel_transcriptions(loop):
    running, peak = [0], [0]
    lock = threading.Lock()

    def stt(ctx):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1

    tasks = [loop.submit(Task(kind="ouvir", fn=stt, meta={"lane": "stt"})) for _ in range(4)]
    assert _wait(lambda: all(t.done_event.is_set() for t in tasks))
    assert peak[0] == 1  # uma transcrição por vez (Whisper na CPU)


def test_coalescing_keeps_only_the_latest(loop):
    block = threading.Event()
    blockers = [loop.submit(Task(kind=f"b{i}", fn=lambda ctx: block.wait(2))) for i in range(3)]
    assert _wait(lambda: len(loop.snapshot()["active"]) == 3)
    first = loop.submit(Task(kind="cena", fn=lambda ctx: "velha", coalesce_key="cena", priority=Priority.BACKGROUND))
    second = loop.submit(Task(kind="cena", fn=lambda ctx: "nova", coalesce_key="cena", priority=Priority.BACKGROUND))
    assert first.state == "superseded" and first.done_event.is_set()
    block.set()
    assert _wait(lambda: second.done_event.is_set()) and second.result == "nova"
    assert loop.stats["coalesced"] == 1 and all(_wait(b.done_event.is_set) for b in blockers)


def test_bounded_queue_evicts_least_important():
    lp = BrainLoop(workers=1, max_queue=3)
    block = threading.Event()
    lp.submit(Task(kind="bloqueio", fn=lambda ctx: block.wait(2)))
    lp.start()
    assert _wait(lambda: lp.snapshot()["active"])
    bgs = [lp.submit(Task(kind=f"fundo{i}", fn=lambda ctx: None, priority=Priority.BACKGROUND)) for i in range(3)]
    urgent = lp.submit(Task(kind="pessoa", fn=lambda ctx: "ok"))
    assert urgent.state == "queued" and sum(t.state == "dropped" for t in bgs) == 1  # saiu um de fundo, não a pessoa
    late_bg = lp.submit(Task(kind="mais-fundo", fn=lambda ctx: None, priority=Priority.BACKGROUND))
    assert late_bg.state == "dropped"  # fila cheia de coisa igual ou mais importante: a nova de fundo é que sai
    block.set()
    assert _wait(lambda: urgent.done_event.is_set()) and urgent.result == "ok"
    lp.stop()


# ============================================================================ entrega na hora certa
def test_result_that_finishes_mid_speech_waits_for_the_right_moment(loop):
    delivered: list[str] = []
    a = loop.submit(Task(kind="A", fn=lambda ctx: (time.sleep(0.15), "resposta A")[1], deliver=lambda r, t: delivered.append(r), est_s=5))
    b = loop.submit(Task(kind="B", fn=lambda ctx: "resposta B", deliver=lambda r, t: delivered.append(r), est_s=0.5))
    # B fica pronta primeiro e é entregue; o robô começa a "falar" B
    assert _wait(lambda: b.done_event.is_set())
    assert [t.kind for t in loop.deliver_ready(can_deliver=True)] == ["B"]
    speaking = True
    # A termina no meio da fala de B: fica guardada, não atropela
    assert _wait(lambda: a.done_event.is_set())
    for _ in range(20):
        assert loop.deliver_ready(can_deliver=not speaking) == []
    assert a.state == "done" and loop.has_ready
    speaking = False
    assert [t.kind for t in loop.deliver_ready(can_deliver=not speaking)] == ["A"]
    assert delivered == ["resposta B", "resposta A"] and a.state == "delivered"


def test_ungated_deliveries_and_ordering_and_ttl(loop):
    got = []
    bg = loop.submit(Task(kind="fundo", fn=lambda ctx: "fundo", deliver=lambda r, t: got.append(r), priority=Priority.BACKGROUND))
    inter = loop.submit(Task(kind="pessoa", fn=lambda ctx: "pessoa", deliver=lambda r, t: got.append(r)))
    chain = loop.submit(Task(kind="transcrever", fn=lambda ctx: "texto", deliver=lambda r, t: got.append("encadeia:" + r), gate=False))
    stale = loop.submit(Task(kind="cumprimento", fn=lambda ctx: "oi", deliver=lambda r, t: got.append(r), deliver_ttl_s=0.05, priority=Priority.REACTIVE))
    assert _wait(lambda: all(t.done_event.is_set() for t in (bg, inter, chain, stale)))
    loop.deliver_ready(can_deliver=False, max_items=5)
    assert got == ["encadeia:texto"]  # só a não-gated sai enquanto o robô fala
    time.sleep(0.08)  # o cumprimento perdeu a validade
    loop.deliver_ready(can_deliver=True, max_items=5)
    assert got == ["encadeia:texto", "pessoa", "fundo"] and stale.state == "dropped" and loop.stats["dropped"] == 1


def test_delivery_exception_never_reaches_the_main(loop):
    def boom(r, t):
        raise ValueError("falha na entrega")

    t = loop.submit(Task(kind="x", fn=lambda ctx: 1, deliver=boom))
    assert _wait(t.done_event.is_set)
    out = loop.deliver_ready(True)
    assert out == [t] and t.state == "failed" and "entrega falhou" in t.error


# ============================================================================ falhas
def test_exception_gives_fallback_and_loop_survives(loop):
    def bad(ctx):
        raise KeyError("quebrou")

    t = loop.submit(Task(kind="ruim", fn=bad, deliver=lambda r, t: None, on_error=lambda exc, task: f"reserva ({type(exc).__name__})"))
    t2 = loop.submit(Task(kind="ruim-sem-reserva", fn=bad, deliver=lambda r, t: None))
    assert _wait(lambda: t.done_event.is_set() and t2.done_event.is_set())
    assert t.state == "failed" and t.result == "reserva (KeyError)" and "KeyError" in t.error
    delivered = loop.deliver_ready(True, max_items=5)
    assert delivered == [t]  # a sem reserva não é entregue (nada para dizer)
    ok = loop.submit(Task(kind="depois", fn=lambda ctx: 42))
    assert _wait(ok.done_event.is_set) and ok.result == 42


def test_timeout_delivers_fallback_frees_capacity_and_ignores_late_result():
    lp = BrainLoop(workers=1)
    lp.start()
    late = []
    hang = threading.Event()

    def stuck(ctx):
        hang.wait(1.0)  # simula uma chamada de rede presa
        late.append("terminou")
        return "tarde demais"

    t = lp.submit(Task(kind="presa", fn=stuck, timeout_s=0.1, deliver=lambda r, task: None, on_error=lambda exc, task: "desculpa, me perdi"))
    nxt = lp.submit(Task(kind="seguinte", fn=lambda ctx: "ok"))
    assert _wait(nxt.done_event.is_set, 2.0) and nxt.result == "ok"  # o lugar foi liberado sem esperar a thread presa
    assert t.state == "timed_out" and t.result == "desculpa, me perdi"
    hang.set()
    assert _wait(lambda: late == ["terminou"])
    time.sleep(0.05)
    assert t.result == "desculpa, me perdi" and t.state == "timed_out"  # o resultado tardio foi ignorado
    assert [x.kind for x in lp.deliver_ready(True, max_items=3)] == ["presa"]  # a reserva sai para a main (a "seguinte" não tem entrega)
    lp.stop()


def test_transient_errors_retry_with_backoff(loop):
    calls = []

    def flaky(ctx):
        calls.append(time.time())
        if len(calls) < 3:
            raise ConnectionError("connection reset by peer")
        return "foi"

    t = loop.submit(Task(kind="instavel", fn=flaky, retries=2))
    assert _wait(t.done_event.is_set, 5.0) and t.result == "foi" and t.attempts == 3
    assert calls[1] - calls[0] >= 0.45 and calls[2] - calls[1] >= 0.9  # recuo exponencial
    perm = loop.submit(Task(kind="permanente", fn=lambda ctx: (_ for _ in ()).throw(ValueError("ruim")), retries=3))
    assert _wait(perm.done_event.is_set) and perm.attempts == 1 and perm.state == "failed"  # erro de lógica não insiste


def test_cancellation_queued_running_and_ready(loop):
    block = threading.Event()
    blockers = [loop.submit(Task(kind=f"b{i}", fn=lambda ctx: block.wait(2))) for i in range(3)]
    assert _wait(lambda: len(loop.snapshot()["active"]) == 3)
    queued = loop.submit(Task(kind="na-fila", fn=lambda ctx: "x", deliver=lambda r, t: None))
    assert loop.cancel(queued.id) and queued.state == "cancelled"
    seen = []

    def cooperative(ctx):
        for _ in range(100):
            ctx.checkpoint()
            time.sleep(0.01)
        seen.append("não devia chegar aqui")

    block.set()
    assert all(_wait(b.done_event.is_set) for b in blockers)
    running = loop.submit(Task(kind="rodando", fn=cooperative, deliver=lambda r, t: None))
    assert _wait(lambda: running.state == "running")
    assert loop.cancel(running.id)
    assert _wait(running.done_event.is_set) and running.state == "cancelled" and not seen
    ready = loop.submit(Task(kind="pronta", fn=lambda ctx: 1, deliver=lambda r, t: None))
    assert _wait(ready.done_event.is_set)
    assert loop.cancel_where(lambda t: t.kind == "pronta") == 1 and loop.deliver_ready(True) == []
    with pytest.raises(TaskCancelled):
        c = Task(kind="z", fn=lambda ctx: time.sleep(5))
        loop.submit(c)
        loop.cancel(c.id)
        loop.run(c, timeout=0.5)


def test_loop_thread_heals_itself_and_stop_drains():
    lp = BrainLoop(workers=2)
    lp.start()
    original = lp._thread
    lp._stop.set()  # derruba a thread do laço "por acidente"
    original.join(1.0)
    lp._stop.clear()
    assert not original.is_alive()
    t = lp.submit(Task(kind="depois-da-queda", fn=lambda ctx: "vivo"))
    lp.deliver_ready(True)  # a main percebe e sobe o laço de novo
    assert lp.restarts == 1 and _wait(t.done_event.is_set) and t.result == "vivo"
    slow = lp.submit(Task(kind="lenta", fn=lambda ctx: (time.sleep(0.1), "fim")[1]))
    lp.stop(drain=True, timeout=2.0)
    assert slow.result == "fim"
    after = lp.submit(Task(kind="depois-de-parar", fn=lambda ctx: 1))
    assert after.state == "cancelled" and "parado" in after.error


# ============================================================================ faixa do modelo
def test_gate_orders_by_priority_then_shortest_and_counts_overtakes():
    gate = PriorityGate()
    order = []
    first = gate.acquire(Priority.BACKGROUND, who="segurando")
    threads = []
    for name, prio, est in [("fundo-longo", Priority.BACKGROUND, 9.0), ("pessoa-longa", Priority.INTERACTIVE, 8.0), ("pessoa-curta", Priority.INTERACTIVE, 1.0),
                            ("reacao", Priority.REACTIVE, 1.0)]:
        def run(name=name, prio=prio, est=est):
            tk = gate.acquire(prio, who=name, est_s=est)
            order.append(name)
            time.sleep(0.01)
            gate.release(tk)
        th = threading.Thread(target=run)
        th.start()
        threads.append(th)
        time.sleep(0.02)
    gate.release(first)
    for th in threads:
        th.join(2)
    assert order == ["pessoa-curta", "pessoa-longa", "reacao", "fundo-longo"]
    assert gate.snapshot()["overtakes"] >= 2 and gate.snapshot()["waiting"] == 0
    tk = gate.acquire(Priority.INTERACTIVE)
    with pytest.raises(TimeoutError):
        gate.acquire(Priority.INTERACTIVE, timeout=0.05)
    gate.release(tk)


def test_interactive_preempts_background_generation_which_then_resumes():
    llm = SlowLLM(delay=lambda m: 0.6 if m[-1]["content"] == "descrever cena" else 0.05)
    lp = BrainLoop(workers=2)
    lp.start()
    chat = lp.gated(llm)
    results = {}

    def background():
        with lp.priority(Priority.BACKGROUND, "visão"):
            results["cena"] = chat.chat(_msg("descrever cena")).text

    bg = threading.Thread(target=background)
    bg.start()
    assert _wait(lambda: llm.active == 1)
    time.sleep(0.05)
    t0 = time.time()
    results["pessoa"] = chat.chat(_msg("oi bip")).text  # a pessoa fala no meio da descrição
    waited = time.time() - t0
    bg.join(3)
    assert results == {"pessoa": "ok:oi bip", "cena": "ok:descrever cena"}
    assert waited < 0.4  # não esperou os 0,6 s da descrição
    assert llm.max_active == 1  # nunca duas gerações no modelo ao mesmo tempo
    assert lp.model_gate.snapshot()["preemptions"] == 1 and chat.snapshot()["preempted"] == 1
    texts = [t for t, _, _ in llm.log]
    assert texts == ["descrever cena", "oi bip", "descrever cena"]  # interrompida, a pessoa, e a cena recomeçou
    lp.stop()


def test_background_cannot_be_starved_forever_by_preemption():
    llm = SlowLLM(delay=lambda m: 0.2 if m[-1]["content"] == "fundo" else 0.01)
    lp = BrainLoop(workers=2)
    chat = lp.gated(llm)
    stop = threading.Event()
    done = {}

    def chatter():
        while not stop.is_set():
            chat.chat(_msg("pessoa"))
            time.sleep(0.03)

    def background():
        with lp.priority(Priority.BACKGROUND):
            done["fundo"] = chat.chat(_msg("fundo")).text

    th = threading.Thread(target=chatter)
    th.start()
    bg = threading.Thread(target=background)
    bg.start()
    bg.join(5)
    stop.set()
    th.join(2)
    assert done.get("fundo") == "ok:fundo"  # depois de 3 interrupções ela termina, mesmo com a pessoa falando sem parar
    assert chat.snapshot()["preempted"] <= GatedChat.MAX_PREEMPTIONS


def test_gated_chat_retries_transient_errors_and_breaker_opens_and_recovers():
    llm = SlowLLM(fail=ConnectionError("connection refused"), fail_times=1)
    gate = PriorityGate()
    chat = GatedChat(llm, gate, breaker_failures=2, breaker_reset_s=0.2)
    assert chat.chat(_msg("a")).text == "ok:a" and llm.calls == 2  # 1 falha transitória + 1 nova tentativa, transparente
    down = SlowLLM(fail=ConnectionError("connection refused"), fail_times=99)
    chat = GatedChat(down, gate, breaker_failures=2, breaker_reset_s=0.2)
    with pytest.raises(ConnectionError):
        chat.chat(_msg("b"))  # 2 tentativas = 2 falhas → abre o disjuntor
    assert chat.breaker_open
    t0 = time.time()
    with pytest.raises(ModelUnavailable):
        chat.chat(_msg("c"))
    assert time.time() - t0 < 0.05  # falha rápido, sem esperar timeout de rede
    time.sleep(0.25)
    down.fail_times = 0  # o modelo voltou
    assert chat.chat(_msg("d")).text == "ok:d" and not chat.breaker_open and chat.failures == 0
    bad = SlowLLM(fail=ValueError("json inválido"), fail_times=99)
    chat = GatedChat(bad, gate, breaker_failures=1)
    with pytest.raises(ValueError):
        chat.chat(_msg("e"))
    assert not chat.breaker_open and bad.calls == 1  # erro de conteúdo não é "modelo fora do ar" e não repete


# ============================================================================ estresse
def test_stress_many_threads_many_tasks_everything_terminates():
    rng = random.Random(7)
    llm = SlowLLM(delay=lambda m: rng.uniform(0.0, 0.01))
    lp = BrainLoop(workers=4, max_queue=1000)
    lp.start()
    chat = lp.gated(llm)
    tasks: list[Task] = []
    tlock = threading.Lock()
    delivered = []

    def work(ctx, i=0):
        r = rng.random()
        if r < 0.1:
            raise ValueError("lógica")
        if r < 0.15:
            raise ConnectionError("timeout")
        if r < 0.2:
            for _ in range(20):
                ctx.checkpoint()
                time.sleep(0.005)
        return chat.chat(_msg(f"t{i}")).text

    def producer(seed):
        r = random.Random(seed)
        for i in range(60):
            prio = r.choice(list(Priority))
            t = Task(kind=f"p{seed}", fn=lambda ctx, i=i: work(ctx, i), priority=prio, est_s=r.uniform(0.1, 5), retries=r.choice([0, 1]),
                     timeout_s=r.choice([None, 0.5]), deliver=lambda res, task: delivered.append(task.id), gate=r.random() < 0.8,
                     on_error=(lambda exc, task: "reserva") if r.random() < 0.5 else None, deliver_ttl_s=r.choice([None, 5.0]))
            lp.submit(t)
            with tlock:
                tasks.append(t)
            if r.random() < 0.1:
                lp.cancel(t.id)
            time.sleep(r.uniform(0, 0.002))

    producers = [threading.Thread(target=producer, args=(s,)) for s in range(6)]
    for p in producers:
        p.start()
    speaking = [False]
    deadline = time.time() + 20
    while time.time() < deadline:
        speaking[0] = not speaking[0] if rng.random() < 0.1 else speaking[0]
        lp.deliver_ready(not speaking[0], max_items=3)
        if all(not p.is_alive() for p in producers) and lp.pending == 0 and not lp.has_ready and all(t.done_event.is_set() for t in tasks):
            break
        time.sleep(0.002)
    lp.deliver_ready(True, max_items=1000)
    assert len(tasks) == 360
    terminal = {"done", "failed", "timed_out", "cancelled", "delivered", "dropped", "superseded"}
    assert all(t.state in terminal for t in tasks), {t.state for t in tasks}
    assert lp.pending == 0 and not lp.has_ready and lp.model_gate.snapshot()["active"] == 0
    assert llm.max_active == 1  # a faixa do modelo nunca deixou duas gerações juntas
    assert len(delivered) == len(set(delivered))  # ninguém entregue duas vezes
    st = lp.stats
    assert st["submitted"] == 360 and st["delivered"] == len(delivered)
    lp.stop()
