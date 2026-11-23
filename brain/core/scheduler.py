"""O "event loop" do cérebro: uma fila de atividades assíncronas com prioridade, uma faixa exclusiva para o
modelo local e entrega dos resultados à "main" (janela/voz) só quando ela pode receber.

Problema que resolve: o robô faz várias coisas ao mesmo tempo — responder, olhar a câmera, consolidar
memória, evoluir, descrever a cena — e todas disputam um modelo local que atende um pedido por vez.
Antes, quem chegava primeiro segurava tudo e os resultados saíam na hora em que ficavam prontos, mesmo
com o robô no meio de outra fala.

Como funciona:

- `Task` = uma atividade com `kind`, `priority` (INTERACTIVE > REACTIVE > BACKGROUND), `est_s` (custo
  estimado), `fn(ctx)` que produz um resultado, e `deliver(result, task)` que a main executa na hora
  certa. Opcionais: `timeout_s`, `retries`, `deliver_ttl_s`, `coalesce_key` (só a última da chave fica
  na fila), `gate` (False = entrega imediata, sem esperar o robô terminar de falar).
- `BrainLoop` = a thread do laço + um pool de workers. Escolhe a próxima tarefa por (prioridade, custo
  estimado com envelhecimento): se A (lenta) está na fila e chega B (rápida), B passa na frente; se A já
  está rodando, B roda em paralelo e, quando precisar do modelo, entra na frente de qualquer trabalho de
  fundo pela `PriorityGate`. Resultados prontos ficam em `ready`; a main pede `next_delivery(can_deliver)`
  a cada quadro e só recebe algo quando não está falando/ouvindo — se A termina no meio da entrega de B,
  A espera a vez. Entregas atrasadas demais (`deliver_ttl_s`) são descartadas (um cumprimento 2 min
  depois não faz sentido).
- `PriorityGate` = a faixa do modelo local: um por vez, quem espera é ordenado por (prioridade, chegada).
  `GatedChat` embrulha o cliente do modelo: toda chamada passa pela faixa com a prioridade da thread
  (interativa por padrão; `with loop.priority(BACKGROUND)` nas threads de visão/evolução/sono), com
  timeout por prioridade e um disjuntor (N falhas seguidas → abre por T s → falha rápido com fallback).
- Resiliência: exceção numa tarefa nunca derruba o laço; timeout marca a tarefa e libera o lugar (a
  thread perdida termina sozinha e o resultado é ignorado); erros transitórios tentam de novo com
  recuo; `on_error` produz um resultado de reserva para a main não ficar muda; parada graciosa
  (`stop(drain=True)`); métricas e eventos para o painel.
"""

from __future__ import annotations

import enum
import itertools
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from brain.llm.client import Preempted

__all__ = ["Priority", "Task", "TaskContext", "TaskCancelled", "BrainLoop", "PriorityGate", "GatedChat", "ModelUnavailable", "Preempted",
           "current_priority", "current_estimate"]


class Priority(enum.IntEnum):
    INTERACTIVE = 0  # a pessoa está esperando (responder, olhar, comando)
    REACTIVE = 1  # o robô reage a algo (cumprimentar quem chegou, comentar)
    BACKGROUND = 2  # ninguém está esperando (visão contínua, sono, evolução)


class TaskCancelled(Exception):
    pass


class ModelUnavailable(RuntimeError):
    """O disjuntor do modelo está aberto: falha rápido em vez de esperar minutos."""


_thread_state = threading.local()


def current_priority() -> Priority:
    return getattr(_thread_state, "priority", Priority.INTERACTIVE)


def current_estimate() -> float:
    """Custo estimado (s) da atividade desta thread — a faixa do modelo atende a mais curta primeiro dentro da mesma prioridade."""
    return float(getattr(_thread_state, "est", 3.0))


_seq = itertools.count(1)
_TRANSIENT = ("connection", "timeout", "timed out", "temporarily", "503", "502", "reset by peer", "unavailable", "overloaded")


def is_transient(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return any(k in name or k in msg for k in _TRANSIENT)


@dataclass
class Task:
    kind: str
    fn: Callable[["TaskContext"], Any]
    priority: Priority = Priority.INTERACTIVE
    est_s: float = 3.0
    deliver: Callable[[Any, "Task"], None] | None = None
    on_error: Callable[[BaseException, "Task"], Any] | None = None  # resultado de reserva (ou levanta para descartar)
    timeout_s: float | None = None
    retries: int = 0
    deliver_ttl_s: float | None = None
    coalesce_key: str | None = None
    gate: bool = True  # False: entrega sem esperar a main ficar livre
    label: str = ""
    meta: dict = field(default_factory=dict)
    # ---- estado (preenchido pelo laço)
    id: int = field(default_factory=lambda: next(_seq))
    state: str = "queued"  # queued | running | done | failed | timed_out | cancelled | delivering | delivered | dropped | superseded
    created: float = field(default_factory=time.time)
    not_before: float = 0.0
    started: float = 0.0
    finished: float = 0.0
    delivered_at: float = 0.0
    attempts: int = 0
    result: Any = None
    error: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)

    # ---- leituras
    @property
    def waited_s(self) -> float:
        return (self.started or time.time()) - self.created

    @property
    def ran_s(self) -> float:
        if not self.started:
            return 0.0
        return (self.finished or time.time()) - self.started

    def effective_cost(self, now: float) -> float:
        """Custo para ordenar: menor primeiro, mas quem espera muito vai subindo (sem fome)."""
        waited = now - self.created
        return self.est_s - 0.4 * waited

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label or self.kind, "priority": self.priority.name.lower(), "state": self.state,
                "est_s": self.est_s, "waited_s": round(self.waited_s, 2), "ran_s": round(self.ran_s, 2), "attempts": self.attempts,
                "error": self.error, "created": self.created, "finished": self.finished or None, "gate": self.gate, "coalesce_key": self.coalesce_key,
                "cancelling": self.cancel_event.is_set() and not self.finished}  # `finished` é 0.0 até a tarefa fechar


@dataclass
class TaskContext:
    task: Task
    loop: "BrainLoop"

    def cancelled(self) -> bool:
        return self.task.cancel_event.is_set()

    def checkpoint(self) -> None:
        """Chame entre etapas longas: levanta `TaskCancelled` se a tarefa foi cancelada/expirou."""
        if self.task.cancel_event.is_set():
            raise TaskCancelled(self.task.kind)


# ============================================================================ faixa do modelo
class PriorityGate:
    """Um recurso por vez (o modelo local). Quem espera é atendido por (prioridade, ordem de chegada)."""

    AGING = 0.5  # s de custo "descontados" por segundo de espera: o trabalho longo nunca morre de fome

    def __init__(self, name: str = "model", capacity: int = 1) -> None:
        self.name = name
        self.capacity = capacity
        self._cv = threading.Condition()
        self._active = 0
        self._waiters: dict[int, tuple[int, float, float]] = {}  # ticket -> (prioridade, custo estimado, chegada)
        self._tickets = itertools.count(1)
        self.stats = {"acquired": 0, "waited_total_s": 0.0, "max_wait_s": 0.0, "timeouts": 0, "overtakes": 0, "preemptions": 0}
        self.holders: dict[int, tuple[str, float]] = {}  # ticket -> (quem, desde)
        self._holder_prio: dict[int, int] = {}
        self._preempt: dict[int, threading.Event] = {}  # ticket -> evento que interrompe a geração do dono atual (só fundo)

    def _head(self, now: float) -> int | None:
        """Quem é atendido agora: maior prioridade; dentro dela, o menor custo estimado (descontando a espera); depois a chegada."""
        if not self._waiters:
            return None
        return min(self._waiters, key=lambda tk: (self._waiters[tk][0], self._waiters[tk][1] - self.AGING * (now - self._waiters[tk][2]), tk))

    def _maybe_preempt(self, priority: int) -> None:
        """Um pedido interativo chegou e o modelo está com trabalho de fundo: pede para o fundo parar (ele volta depois)."""
        if priority != int(Priority.INTERACTIVE):
            return
        for tk, prio in self._holder_prio.items():
            ev = self._preempt.get(tk)
            if prio >= int(Priority.BACKGROUND) and ev is not None and not ev.is_set():
                ev.set()
                self.stats["preemptions"] += 1

    def acquire(self, priority: Priority | int = Priority.INTERACTIVE, *, timeout: float | None = None, who: str = "", est_s: float | None = None,
                preempt_event: threading.Event | None = None) -> int:
        """Entra na faixa. `preempt_event` (só trabalho de fundo): é disparado se um pedido interativo chegar enquanto este segura a faixa."""
        t0 = time.time()
        with self._cv:
            ticket = next(self._tickets)
            self._waiters[ticket] = (int(priority), float(est_s if est_s is not None else 3.0), t0)
            deadline = None if timeout is None else t0 + timeout
            try:
                while self._active >= self.capacity or self._head(time.time()) != ticket:
                    if self._active >= self.capacity:
                        self._maybe_preempt(int(priority))
                    remaining = None if deadline is None else deadline - time.time()
                    if remaining is not None and remaining <= 0:
                        self.stats["timeouts"] += 1
                        raise TimeoutError(f"faixa '{self.name}' ocupada por mais de {timeout:.0f}s")
                    self._cv.wait(timeout=0.25 if remaining is None else min(0.25, remaining))  # reavalia o envelhecimento
            finally:
                self._waiters.pop(ticket, None)
            if any(tk < ticket for tk in self._waiters):
                self.stats["overtakes"] += 1  # passou na frente de alguém que chegou antes (mais urgente ou mais curto)
            self._active += 1
            self.holders[ticket] = (who, time.time())
            self._holder_prio[ticket] = int(priority)
            if preempt_event is not None:
                self._preempt[ticket] = preempt_event
                if any(p == int(Priority.INTERACTIVE) for p, _, _ in self._waiters.values()):
                    self._maybe_preempt(int(Priority.INTERACTIVE))  # alguém urgente já está esperando
            waited = time.time() - t0
            self.stats["acquired"] += 1
            self.stats["waited_total_s"] += waited
            self.stats["max_wait_s"] = max(self.stats["max_wait_s"], waited)
            self._cv.notify_all()
            return ticket

    def release(self, ticket: int) -> None:
        with self._cv:
            self._active = max(0, self._active - 1)
            self.holders.pop(ticket, None)
            self._holder_prio.pop(ticket, None)
            self._preempt.pop(ticket, None)
            self._cv.notify_all()

    def __call__(self, priority: Priority | int = Priority.INTERACTIVE, *, timeout: float | None = None, who: str = "", est_s: float | None = None,
                 preempt_event: threading.Event | None = None):
        gate = self

        class _Ctx:
            def __enter__(self_inner):
                self_inner.ticket = gate.acquire(priority, timeout=timeout, who=who, est_s=est_s, preempt_event=preempt_event)
                return self_inner

            def __exit__(self_inner, *exc):
                gate.release(self_inner.ticket)
                return False

        return _Ctx()

    def snapshot(self) -> dict:
        with self._cv:
            return {"name": self.name, "active": self._active, "capacity": self.capacity, "waiting": len(self._waiters),
                    "waiting_priorities": [Priority(p).name.lower() for p, _, _ in self._waiters.values()],
                    "holders": [{"who": w, "for_s": round(time.time() - since, 1)} for w, since in self.holders.values()],
                    **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in self.stats.items()}}


class GatedChat:
    """Embrulha um ChatClient: cada chamada passa pela faixa do modelo com a prioridade da thread, timeout por prioridade
    e um disjuntor. A interface é a mesma (`chat`, `name`, `model`), então o resto do cérebro não muda."""

    TIMEOUTS = {Priority.INTERACTIVE: 90.0, Priority.REACTIVE: 45.0, Priority.BACKGROUND: 35.0}
    RETRIES = {Priority.INTERACTIVE: 1, Priority.REACTIVE: 1, Priority.BACKGROUND: 0}  # só erros transitórios; a chamada é idempotente
    MAX_PREEMPTIONS = 3  # uma chamada de fundo pode ser interrompida até 3 vezes; depois termina (garante progresso)

    def __init__(self, inner, gate: PriorityGate, *, breaker_failures: int = 3, breaker_reset_s: float = 20.0, on_event: Callable[[str, dict], None] | None = None) -> None:
        self.inner = inner
        self.gate = gate
        self.breaker_failures = breaker_failures
        self.breaker_reset_s = breaker_reset_s
        self.on_event = on_event
        self._lock = threading.Lock()
        self.failures = 0
        self.open_until = 0.0
        self.half_open = False
        self.stats = {"calls": 0, "errors": 0, "fast_fails": 0, "wait_s": 0.0, "exec_s": 0.0, "by_priority": {p.name.lower(): 0 for p in Priority}}

    # compat com ChatClient
    @property
    def name(self) -> str:
        return getattr(self.inner, "name", "model")

    @property
    def model(self) -> str:
        return getattr(self.inner, "model", self.name)

    def __getattr__(self, item):  # calls, queue, responder… do cliente falso nos testes
        if item == "inner":
            raise AttributeError(item)
        return getattr(self.inner, item)

    @property
    def breaker_open(self) -> bool:
        return time.time() < self.open_until

    def _check_breaker(self) -> None:
        with self._lock:
            if time.time() < self.open_until:
                self.stats["fast_fails"] += 1
                raise ModelUnavailable(f"modelo indisponível (disjuntor aberto por mais {self.open_until - time.time():.0f}s)")
            if self.open_until and not self.half_open:
                self.half_open = True  # passou o tempo: deixa UMA chamada testar

    def _record(self, ok: bool, exc: BaseException | None = None) -> None:
        with self._lock:
            if ok:
                if self.failures or self.open_until:
                    self._emit("modelo_recuperado", {})
                self.failures, self.open_until, self.half_open = 0, 0.0, False
                return
            self.stats["errors"] += 1
            if exc is not None and not is_transient(exc) and not isinstance(exc, TimeoutError):
                return  # erro de conteúdo/validação não é "modelo fora do ar"
            self.failures += 1
            if self.failures >= self.breaker_failures or self.half_open:
                self.open_until = time.time() + self.breaker_reset_s
                self.half_open = False
                self._emit("disjuntor_aberto", {"reset_s": self.breaker_reset_s, "failures": self.failures, "error": str(exc)[:160] if exc else ""})

    def _emit(self, kind: str, data: dict) -> None:
        if self.on_event:
            try:
                self.on_event(kind, data)
            except Exception:  # noqa: BLE001
                pass

    @property
    def supports_tools(self) -> bool:
        return bool(getattr(self.inner, "supports_tools", False))

    def chat(self, messages, *, thinking: bool = False, max_tokens=None, temperature=None, json_mode: bool = False, timeout_s: float | None = None,
             tools=None):
        prio = current_priority()
        timeout = timeout_s or self.TIMEOUTS[prio]
        who = getattr(_thread_state, "who", prio.name.lower())
        attempts = self.RETRIES[prio] + 1
        preemptible = prio >= Priority.BACKGROUND and getattr(self.inner, "supports_cancel", False)
        preemptions = 0
        waited = exec_s = 0.0
        attempt = 0
        while True:
            self._check_breaker()
            ev = threading.Event() if (preemptible and preemptions < self.MAX_PREEMPTIONS) else None
            t0 = time.time()
            with self.gate(prio, timeout=max(5.0, timeout), who=who, est_s=current_estimate(), preempt_event=ev):
                waited += time.time() - t0
                t1 = time.time()
                try:
                    kw = {"cancel_event": ev} if ev is not None else {}
                    if tools:
                        kw["tools"] = tools
                    res = self.inner.chat(messages, thinking=thinking, max_tokens=max_tokens, temperature=temperature, json_mode=json_mode,
                                          timeout_s=timeout, **kw)
                except Preempted:
                    exec_s += time.time() - t1
                    preemptions += 1
                    with self._lock:
                        self.stats["preempted"] = self.stats.get("preempted", 0) + 1
                    self._emit("fundo_interrompido", {"who": who, "preemptions": preemptions})
                    continue  # solta a faixa (o interativo entra) e volta para a fila da faixa; recomeça depois
                except Exception as exc:
                    exec_s += time.time() - t1
                    self._record(False, exc)
                    attempt += 1
                    if attempt < attempts and is_transient(exc) and not self.breaker_open:
                        self._emit("modelo_retentando", {"error": str(exc)[:160], "attempt": attempt})
                        time.sleep(0.4 * attempt)  # fora da faixa: outra chamada pode passar enquanto isso
                        continue
                    raise
                exec_s += time.time() - t1
            break
        self._record(True)
        with self._lock:
            self.stats["calls"] += 1
            self.stats["wait_s"] += waited
            self.stats["exec_s"] += exec_s
            self.stats["by_priority"][prio.name.lower()] += 1
        return res

    def snapshot(self) -> dict:
        with self._lock:
            return {"breaker_open": self.breaker_open, "open_for_s": round(max(0.0, self.open_until - time.time()), 1), "failures": self.failures,
                    **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in self.stats.items()}}


# ============================================================================ o laço
class BrainLoop:
    """Fila com prioridade + workers + entrega gated. Thread-safe; nunca deixa uma exceção de tarefa escapar."""

    def __init__(self, *, workers: int = 3, lanes: dict[str, int] | None = None, on_event: Callable[[str, dict], None] | None = None,
                 history: int = 120, max_queue: int = 64, autostart: bool = True) -> None:
        self.workers = workers
        self.max_queue = max_queue
        self.autostart = autostart
        self._stopped = False
        self.restarts = 0
        self.lane_capacity = {"default": workers, **(lanes or {"stt": 1, "cpu": 2})}
        self.on_event = on_event
        self.model_gate = PriorityGate("model", 1)
        self._cv = threading.Condition()
        self._queue: list[Task] = []
        self._running: dict[int, Task] = {}
        self._ready: list[Task] = []
        self._lane_active: dict[str, int] = {}
        self._pool: ThreadPoolExecutor | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._accepting = False
        self.history: deque[Task] = deque(maxlen=history)
        self.events: deque[dict] = deque(maxlen=history)
        self.stats = {"submitted": 0, "done": 0, "failed": 0, "timed_out": 0, "cancelled": 0, "coalesced": 0, "delivered": 0, "dropped": 0, "retries": 0,
                      "wait_total_s": 0.0, "exec_total_s": 0.0}
        self.running = False

    # ------------------------------------------------------------- ciclo de vida
    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._accepting = True
        # folga no pool: uma tarefa que estourou o tempo pode continuar presa numa chamada de rede até o timeout dela;
        # o laço já liberou o lugar lógico, e a próxima tarefa não pode ficar sem thread por causa disso
        self._pool = ThreadPoolExecutor(max_workers=self.workers * 2 + 2, thread_name_prefix="cerebro")
        self._thread = threading.Thread(target=self._loop, name="event-loop", daemon=True)
        self.running = True
        self._thread.start()

    def stop(self, *, drain: bool = False, timeout: float = 5.0) -> None:
        """Para de aceitar tarefas; com `drain`, espera as que já estão rodando/na fila (até `timeout`); senão cancela a fila."""
        self._accepting = False
        self._stopped = True
        deadline = time.time() + timeout
        if drain:
            with self._cv:
                while (self._queue or self._running) and time.time() < deadline:
                    self._cv.wait(timeout=0.1)
        with self._cv:
            for t in self._queue:
                t.state = "cancelled"
                t.cancel_event.set()
                t.done_event.set()
                self.stats["cancelled"] += 1
            self._queue.clear()
            for t in self._running.values():
                t.cancel_event.set()
            self._stop.set()
            self._cv.notify_all()
        self.running = False
        if self._thread is not None:
            self._thread.join(timeout=max(0.5, deadline - time.time()))
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)

    # ---------------------------------------------------------------- prioridade
    class _PriorityCtx:
        _FIELDS = ("priority", "who", "est")

        def __init__(self, prio: Priority, who: str, est: float | None) -> None:
            self.values = {"priority": prio, "who": who, "est": est if est is not None else 3.0}

        def __enter__(self):
            self.prev = {f: getattr(_thread_state, f, None) for f in self._FIELDS}
            for f, v in self.values.items():
                setattr(_thread_state, f, v)
            return self

        def __exit__(self, *exc):
            for f, v in self.prev.items():
                if v is None:
                    if hasattr(_thread_state, f):
                        delattr(_thread_state, f)
                else:
                    setattr(_thread_state, f, v)
            return False

    def priority(self, prio: Priority, who: str = "", est_s: float | None = None) -> "_PriorityCtx":
        """`with loop.priority(Priority.BACKGROUND, "visão"):` — toda chamada ao modelo nesta thread entra na faixa com essa prioridade."""
        return BrainLoop._PriorityCtx(prio, who or prio.name.lower(), est_s)

    def gated(self, chat_client, **kw) -> GatedChat:
        """Embrulha um cliente do modelo na faixa deste laço."""
        return GatedChat(chat_client, self.model_gate, on_event=self._emit, **kw)

    # ------------------------------------------------------------------ submeter
    def submit(self, task: Task) -> Task:
        if not self._accepting and self.autostart and not self._stopped:
            self.start()
        if not self._accepting:
            task.state = "cancelled"
            task.error = "laço parado"
            task.done_event.set()
            return task
        evicted: Task | None = None
        with self._cv:
            if len(self._queue) >= self.max_queue:  # fila cheia: sai a menos importante (menor prioridade; empate: a mais nova)
                worst = max(self._queue, key=lambda t: (int(t.priority), t.created))
                if (int(worst.priority), worst.created) > (int(task.priority), task.created) and int(worst.priority) > int(task.priority):
                    self._queue.remove(worst)
                    worst.state, worst.error = "dropped", "fila cheia"
                    worst.done_event.set()
                    self.stats["dropped"] += 1
                    evicted = worst
                else:
                    task.state, task.error = "dropped", "fila cheia"
                    task.done_event.set()
                    self.stats["dropped"] += 1
                    self._emit("tarefa_descartada", {"id": task.id, "kind": task.kind, "why": "fila cheia"})
                    return task
            if task.coalesce_key:
                for old in [t for t in self._queue if t.coalesce_key == task.coalesce_key]:
                    self._queue.remove(old)
                    old.state = "superseded"
                    old.error = "substituída por uma mais nova"
                    old.done_event.set()
                    self.stats["coalesced"] += 1
                    self._emit("tarefa_substituida", {"id": old.id, "kind": old.kind})
            task.created = task.created or time.time()
            self._queue.append(task)
            self.stats["submitted"] += 1
            self._cv.notify_all()
        if evicted is not None:
            self._emit("tarefa_descartada", {"id": evicted.id, "kind": evicted.kind, "why": "fila cheia"})
        self._emit("tarefa_enfileirada", {"id": task.id, "kind": task.kind, "priority": task.priority.name.lower(), "est_s": task.est_s})
        return task

    def run(self, task: Task, *, timeout: float | None = None) -> Any:
        """Submete e espera o resultado (para threads de fundo que precisam dele). Levanta a exceção da tarefa."""
        self.submit(task)
        if not task.done_event.wait(timeout):
            self.cancel(task.id)
            raise TimeoutError(f"tarefa {task.kind} não terminou em {timeout}s")
        if task.state in ("failed", "timed_out") and task.result is None:
            raise RuntimeError(task.error or f"tarefa {task.kind} falhou")
        if task.state in ("cancelled", "superseded"):
            raise TaskCancelled(task.error or task.kind)
        return task.result

    def cancel(self, task_id: int) -> bool:
        with self._cv:
            for t in self._queue:
                if t.id == task_id:
                    self._queue.remove(t)
                    t.state = "cancelled"
                    t.cancel_event.set()
                    t.done_event.set()
                    self.stats["cancelled"] += 1
                    self._emit("tarefa_cancelada", {"id": t.id, "kind": t.kind})
                    return True
            t = self._running.get(task_id)
            if t is not None:
                t.cancel_event.set()  # cooperativo: a tarefa vê em ctx.checkpoint(); o resultado será ignorado
                return True
            for t in list(self._ready):
                if t.id == task_id:
                    self._ready.remove(t)
                    t.state = "cancelled"
                    self.stats["cancelled"] += 1
                    return True
        return False

    def cancel_where(self, predicate: Callable[[Task], bool]) -> int:
        """Cancela todas as tarefas (fila, rodando, prontas) que satisfazem `predicate` — ex.: a pessoa interrompeu o robô."""
        with self._cv:
            ids = [t.id for t in [*self._queue, *self._running.values(), *self._ready] if predicate(t)]
        return sum(1 for i in ids if self.cancel(i))

    # ---------------------------------------------------------------- escolha
    def _lane_of(self, task: Task) -> str:
        return str(task.meta.get("lane", "default"))

    def _pick(self, now: float) -> Task | None:
        """A melhor tarefa pronta para rodar: menor prioridade (interativa primeiro), depois menor custo com envelhecimento;
        respeitando a capacidade da faixa (stt/cpu) e `not_before` (recuo de uma nova tentativa)."""
        best: Task | None = None
        best_key: tuple | None = None
        for t in self._queue:
            if t.not_before > now:
                continue
            lane = self._lane_of(t)
            cap = self.lane_capacity.get(lane, self.workers)
            if self._lane_active.get(lane, 0) >= cap:
                continue
            key = (int(t.priority), t.effective_cost(now), t.id)
            if best_key is None or key < best_key:
                best, best_key = t, key
        return best

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001 - o laço nunca morre por um erro interno
                self._emit("laco_erro", {"error": f"{type(exc).__name__}: {exc}"[:200]})
                time.sleep(0.05)
        self.running = False

    def ensure_alive(self) -> bool:
        """Chamado pela main de tempos em tempos: se a thread do laço morreu, sobe de novo (as tarefas na fila continuam)."""
        if self._stopped or not self._accepting:
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self.restarts += 1
        self._emit("laco_reiniciado", {"restarts": self.restarts})
        self._thread = threading.Thread(target=self._loop, name="event-loop", daemon=True)
        self.running = True
        self._thread.start()
        return True

    def _tick(self) -> None:
        """Um passo do laço: expira o que estourou o tempo e despacha a melhor tarefa pronta (ou dorme até ter uma)."""
        with self._cv:
            now = time.time()
            self._expire_running(now)
            task = self._pick(now) if len(self._running) < self.workers else None
            if task is None:
                # acorda cedo se houver uma tarefa adiada (recuo) ou um timeout a vencer
                wake = 0.25
                for t in self._queue:
                    if t.not_before > now:
                        wake = min(wake, max(0.01, t.not_before - now))
                self._cv.wait(timeout=wake)
                return
            self._queue.remove(task)
            task.state = "running"
            task.started = time.time()
            task.attempts += 1
            self._running[task.id] = task
            lane = self._lane_of(task)
            self._lane_active[lane] = self._lane_active.get(lane, 0) + 1
        self.stats["wait_total_s"] += task.started - task.created
        self._emit("tarefa_iniciada", {"id": task.id, "kind": task.kind, "waited_s": round(task.started - task.created, 2), "attempt": task.attempts})
        assert self._pool is not None
        try:
            self._pool.submit(self._execute, task)
        except RuntimeError as exc:  # pool desligado (parando): fecha a tarefa em vez de deixá-la "rodando" para sempre
            self._finish(task, "cancelled", None)
            raise exc

    def _expire_running(self, now: float) -> None:
        for t in list(self._running.values()):
            if t.timeout_s and now - t.started > t.timeout_s and not t.cancel_event.is_set():
                t.cancel_event.set()  # a thread perdida termina sozinha; o resultado dela será ignorado
                self._finish(t, "timed_out", TimeoutError(f"{t.kind} passou de {t.timeout_s:.0f}s"), locked=True)

    def _execute(self, task: Task) -> None:
        ctx = TaskContext(task, self)
        try:
            with self.priority(task.priority, task.label or task.kind, task.est_s):
                result = task.fn(ctx)
        except TaskCancelled:
            self._finish(task, "cancelled", None)
            return
        except BaseException as exc:  # noqa: BLE001 - isolamento total
            if task.cancel_event.is_set():
                self._finish(task, "cancelled", None)  # já expirou (no-op) ou foi cancelada: fecha sem entregar
                return
            if task.attempts <= task.retries and is_transient(exc):
                self.stats["retries"] += 1
                with self._cv:
                    self._release(task)
                    task.state = "queued"
                    task.not_before = time.time() + min(8.0, 0.5 * (2 ** (task.attempts - 1)))
                    self._queue.append(task)
                    self._cv.notify_all()
                self._emit("tarefa_retentada", {"id": task.id, "kind": task.kind, "attempt": task.attempts, "error": str(exc)[:160]})
                return
            self._finish(task, "failed", exc)
            return
        if task.cancel_event.is_set():
            self._finish(task, "cancelled", None)  # expirou (o laço já entregou o fallback: no-op) ou foi cancelada
            return
        self._finish(task, "done", None, result=result)

    def _release(self, task: Task) -> None:
        self._running.pop(task.id, None)
        lane = self._lane_of(task)
        self._lane_active[lane] = max(0, self._lane_active.get(lane, 0) - 1)

    def _finish(self, task: Task, state: str, exc: BaseException | None, *, result: Any = None, locked: bool = False) -> None:
        cv = self._cv
        if not locked:
            cv.acquire()
        try:
            if task.state in ("done", "failed", "timed_out", "cancelled", "delivered", "dropped", "superseded", "delivering"):
                return  # já fechada (ex.: expirou e depois a thread terminou)
            self._release(task)
            task.finished = time.time()
            task.state = state
            if exc is not None:
                task.error = f"{type(exc).__name__}: {exc}"[:300]
                if task.on_error is not None:
                    try:
                        task.result = task.on_error(exc, task)
                    except Exception as exc2:  # noqa: BLE001
                        task.result = None
                        task.error += f" | fallback falhou: {exc2}"[:120]
            else:
                task.result = result
            self.stats[state if state in self.stats else "failed"] += 1
            self.stats["exec_total_s"] += task.finished - task.started
            self.history.append(task)
            if state in ("done",) or (task.result is not None and state in ("failed", "timed_out")):
                if task.deliver is not None:
                    self._ready.append(task)
            task.done_event.set()
            cv.notify_all()
        finally:
            if not locked:
                cv.release()
        data = {"id": task.id, "kind": task.kind, "state": state, "ran_s": round(task.ran_s, 2), "error": task.error}
        if exc is not None and state == "failed" and not is_transient(exc):
            data["trace"] = "".join(traceback.format_exception_only(type(exc), exc))[-300:]
            # traceback completo: o vigia do pipeline de código usa os arquivos/funções do Bip para propor a correção
            data["traceback"] = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-12000:]
        self._emit("tarefa_terminada", data)

    # ---------------------------------------------------------------- entrega
    def next_delivery(self, can_deliver: bool = True, now: float | None = None) -> Task | None:
        """A main pergunta a cada quadro. Devolve UMA tarefa para entregar (estado `delivering`) ou None.
        Interativas primeiro, depois por ordem de conclusão; as atrasadas demais são descartadas; com `can_deliver=False`
        (robô falando/ouvindo) só saem as que não respeitam a porta (`gate=False`)."""
        now = now or time.time()
        with self._cv:
            if not self._ready:
                return None
            keep: list[Task] = []
            for t in self._ready:
                if t.deliver_ttl_s is not None and now - t.finished > t.deliver_ttl_s:
                    t.state = "dropped"
                    t.error = (t.error + " | " if t.error else "") + f"entrega atrasada {now - t.finished:.0f}s (limite {t.deliver_ttl_s:.0f}s)"
                    self.stats["dropped"] += 1
                    self._emit("entrega_descartada", {"id": t.id, "kind": t.kind, "late_s": round(now - t.finished, 1)})
                else:
                    keep.append(t)
            self._ready = keep
            candidates = [t for t in self._ready if can_deliver or not t.gate]
            if not candidates:
                return None
            candidates.sort(key=lambda t: (int(t.priority), t.finished))
            t = candidates[0]
            self._ready.remove(t)
            t.state = "delivering"
            return t

    def mark_delivered(self, task: Task, error: BaseException | None = None) -> None:
        task.delivered_at = time.time()
        task.state = "delivered" if error is None else "failed"
        if error is not None:
            task.error = (task.error + " | " if task.error else "") + f"entrega falhou: {error}"[:200]
        self.stats["delivered"] += 1
        self._emit("tarefa_entregue", {"id": task.id, "kind": task.kind, "late_s": round(task.delivered_at - task.finished, 2)})

    def deliver_ready(self, can_deliver: bool = True, *, max_items: int = 1) -> list[Task]:
        """Conveniência para a main: pega até `max_items` entregas e executa `task.deliver(result, task)`."""
        out: list[Task] = []
        if self._accepting and (self._thread is None or not self._thread.is_alive()):
            self.ensure_alive()
        for _ in range(max_items):
            t = self.next_delivery(can_deliver)
            if t is None:
                break
            try:
                if t.deliver is not None:
                    t.deliver(t.result, t)
                self.mark_delivered(t)
            except Exception as exc:  # noqa: BLE001 - a entrega nunca derruba a main
                self.mark_delivered(t, exc)
            out.append(t)
        return out

    # ---------------------------------------------------------------- leituras
    def _emit(self, kind: str, data: dict) -> None:
        ev = {"ts": time.time(), "kind": kind, **data}
        self.events.append(ev)
        if self.on_event:
            try:
                self.on_event(kind, data)
            except Exception:  # noqa: BLE001
                pass

    @property
    def pending(self) -> int:
        with self._cv:
            return len(self._queue) + len(self._running)

    @property
    def pending_interactive(self) -> int:
        with self._cv:
            return sum(1 for t in [*self._queue, *self._running.values()] if t.priority == Priority.INTERACTIVE)

    @property
    def has_ready(self) -> bool:
        with self._cv:
            return bool(self._ready)

    def summary(self) -> dict:
        with self._cv:
            return {"queued": len(self._queue), "active": [t.kind for t in self._running.values()], "ready": len(self._ready),
                    "gate_waiting": self.model_gate.snapshot()["waiting"], "delivered": self.stats["delivered"], "failed": self.stats["failed"]}

    def snapshot(self) -> dict:
        with self._cv:
            queued = [t.to_dict() for t in sorted(self._queue, key=lambda t: (int(t.priority), t.effective_cost(time.time())))]
            running = [t.to_dict() for t in self._running.values()]
            ready = [t.to_dict() for t in self._ready]
        return {"running": self.running, "workers": self.workers, "queued": queued, "active": running, "ready": ready,
                "history": [t.to_dict() for t in list(self.history)[-20:]], "stats": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in self.stats.items()},
                "model_gate": self.model_gate.snapshot(), "events": list(self.events)[-30:]}
