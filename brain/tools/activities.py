"""Atividades: o que o Bip faz por um tempo, sozinho, enquanto a conversa segue — "gira a câmera até achar a caixa de areia".

Uma ferramenta comum roda dentro de uma resposta: dura segundos, e a voz espera por ela. Uma atividade não: a ferramenta só a
COMEÇA e volta na hora ("comecei a procurar, aviso quando achar"); o trabalho roda em segundo plano, passo a passo, e a pessoa
pode falar, interromper o Bip ou mudar de assunto sem cortar nada. Quando termina, o resultado sai como um aviso
(`ToolRegistry.announce`, tipo `atividade`): o notebook fala, e no app o próprio Bip conta na voz dele, quando não está falando.

Por baixo é a fila de atividades do cérebro (`brain/core/scheduler.py`, o `BrainLoop` em `agent.loop`): cada atividade é uma
`Task` de prioridade REACTIVE — a conversa passa na frente dela no modelo local — numa faixa própria (`atividade`, uma por vez;
a segunda espera na fila), para nunca ocupar os lugares das tarefas curtas. Aparece no `/fila` e no painel como qualquer outra tarefa, tem prazo, e a
entrega respeita a porta da main (o Bip não atropela a própria fala). Sem o laço (testes, CLI), roda numa thread.

Parar é cooperativo: `stop()` levanta a bandeira e a atividade para no próximo passo (`act.check()`), sem deixar nada pela
metade (a câmera sempre recebe o Stop). Uma atividade nova com a mesma chave (`key`, ex.: a mesma câmera) substitui a anterior.

    act = reg.activities.start("procurar", "procurar a caixa de areia (câmera sala)", fn, ctx=ctx, key="camera:ab12")
    def fn(act):            # roda em segundo plano
        act.check()         # levanta ActivityStopped se pediram para parar (ou o prazo acabou)
        act.note("posição 3: só o sofá")
        return {"text": "Achei a caixa de areia…", "card": {...}}   # o que o Bip avisa no fim
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .registry import Tool, ToolContext, ToolResult

LANE = "atividade"
LANE_CAPACITY = 1  # uma atividade longa por vez (o laço tem 3 lugares ao todo; as outras esperam na fila)
STATES = {"na fila": "na fila", "rodando": "em andamento", "concluida": "terminou", "parada": "parada", "falhou": "não deu certo"}


class ActivityStopped(Exception):
    """Pediram para parar (ou o prazo acabou): a atividade sai no próximo passo."""


@dataclass
class Activity:
    id: str
    kind: str
    label: str
    key: str = ""
    who: str = ""
    device_id: str | None = None
    state: str = "na fila"
    progress: str = ""
    steps: int = 0
    started: float = field(default_factory=time.time)
    finished: float | None = None
    result: str = ""
    task: Any = None  # a Task do laço (None quando roda numa thread)
    _stop: threading.Event = field(default_factory=threading.Event)

    @property
    def active(self) -> bool:
        return self.state in ("na fila", "rodando")

    def stopped(self) -> bool:
        return self._stop.is_set() or bool(self.task is not None and self.task.cancel_event.is_set())

    def check(self) -> None:
        """Entre um passo e outro: levanta `ActivityStopped` se é para parar."""
        if self.stopped():
            raise ActivityStopped(self.label)

    def note(self, text: str) -> None:
        """Um passo dado: o que a pessoa ouve se perguntar como está indo."""
        self.steps += 1
        self.progress = " ".join(str(text).split())[:200]

    def public(self) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label, "state": self.state, "state_label": STATES.get(self.state, self.state),
                "progress": self.progress, "steps": self.steps, "started": self.started, "finished": self.finished, "result": self.result,
                "who": self.who}


class Activities:
    """As atividades em andamento e as últimas terminadas. `inline=True` (testes) roda cada uma na hora, na própria chamada."""

    def __init__(self, registry, agent=None, *, inline: bool = False) -> None:
        self.reg = registry
        self.agent = agent
        self.inline = inline
        self.items: deque[Activity] = deque(maxlen=30)
        self._lock = threading.Lock()

    # ------------------------------------------------------------ leituras
    def active(self) -> list[Activity]:
        with self._lock:
            return [a for a in self.items if a.active]

    def recent(self, n: int = 5) -> list[Activity]:
        with self._lock:
            return list(self.items)[-n:][::-1]

    def find(self, ref: str = "") -> list[Activity]:
        """As atividades em andamento que `ref` aponta (id, chave ou parte do nome); vazio/'todas' = todas."""
        ref = " ".join(str(ref or "").lower().split())
        acts = self.active()
        if not ref or ref in ("todas", "tudo", "todos"):
            return acts
        return [a for a in acts if ref in (a.id, a.key) or ref in a.label.lower() or ref == a.kind]

    # ------------------------------------------------------------ começar e parar
    def start(self, kind: str, label: str, fn: Callable[[Activity], dict | None], *, ctx: ToolContext | None = None, key: str = "",
              timeout_s: float = 600.0, est_s: float = 60.0) -> Activity:
        act = Activity(id=secrets.token_hex(3), kind=kind, label=label, key=key, who=ctx.who if ctx is not None else "",
                       device_id=getattr(getattr(ctx, "device", None), "id", None))
        with self._lock:
            old = [a for a in self.items if a.active and key and a.key == key]
            self.items.append(act)
        for a in old:  # a mesma câmera não faz duas buscas: a nova substitui
            self.stop(a, quiet=True)

        def run(_tctx=None) -> dict | None:
            if act.stopped():
                return self._close(act, "parada")
            act.state = "rodando"
            self._publish(act)
            try:
                out = fn(act)
            except ActivityStopped:
                return self._close(act, "parada")
            except Exception as exc:  # noqa: BLE001 - a atividade nunca derruba quem a roda: vira o aviso do fim
                self._close(act, "falhou", str(exc))
                return {"text": f"Parei de {label}: {exc}."}
            if act.stopped():  # o prazo acabou no último passo: o laço já avisou
                return self._close(act, "parada")
            self._close(act, "concluida", (out or {}).get("text", ""))
            return out

        def deliver(result, _task=None) -> None:
            if isinstance(result, dict) and result.get("text"):
                self._announce(act, result)

        def on_error(exc: BaseException, _task) -> dict:  # prazo estourado (ou erro fora do `run`): o Bip avisa em vez de sumir
            act._stop.set()
            why = "o tempo acabou" if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower() or "tempo" in str(exc).lower() else str(exc)
            self._close(act, "falhou", why)
            return {"text": f"Parei de {label}: {why}." + (f" Até onde fui: {act.progress}" if act.progress else "")}

        loop = getattr(self.agent, "loop", None)
        if self.inline:
            deliver(run())
        elif loop is not None and getattr(loop, "running", False):
            from brain.core.scheduler import Priority, Task

            loop.lane_capacity.setdefault(LANE, LANE_CAPACITY)
            act.task = loop.submit(Task(kind="atividade", label=label[:60], fn=run, priority=Priority.REACTIVE, est_s=est_s, timeout_s=timeout_s,
                                        deliver=deliver, on_error=on_error, deliver_ttl_s=1800.0, meta={"lane": LANE, "activity": act.id}))
            if act.task.state in ("dropped", "cancelled"):  # fila cheia ou laço parando
                self._close(act, "falhou", act.task.error or "a fila de atividades está cheia")
        else:
            threading.Thread(target=lambda: deliver(run()), name=f"atividade-{act.id}", daemon=True).start()
        return act

    def stop(self, act: Activity, *, quiet: bool = False) -> bool:
        """Pede para a atividade parar (ela sai no próximo passo). Na fila, sai na hora."""
        if not act.active:
            return False
        act._stop.set()
        loop = getattr(self.agent, "loop", None)
        if act.task is not None and loop is not None:
            loop.cancel(act.task.id)
        if act.state == "na fila":
            self._close(act, "parada")
        if not quiet:
            self._publish(act)
        return True

    # ------------------------------------------------------------ fim e avisos
    def _close(self, act: Activity, state: str, result: str = "") -> None:
        if act.finished is None:
            act.state, act.finished, act.result = state, time.time(), " ".join(str(result).split())[:400]
            self._publish(act)
        return None

    def _publish(self, act: Activity) -> None:
        try:
            self.reg.publish("atividade", act.public())
        except Exception:  # noqa: BLE001 - o painel nunca derruba a atividade
            pass

    def _announce(self, act: Activity, result: dict) -> None:
        if result.get("card"):
            self.reg.announce({"kind": "mostrar", "device_id": act.device_id, "who": act.who, "card": result["card"]})
        self.reg.announce({"kind": "atividade", "text": result["text"], "speak": True, "device_id": act.device_id, "activity": act.public()})


# =============================================================================== a ferramenta
def atividades(ctx: ToolContext, args: dict) -> ToolResult:
    acts: Activities = ctx.agent.tools.activities
    acao = str(args.get("acao") or "ver").lower()
    if acao == "parar":
        hits = acts.find(str(args.get("qual") or ""))
        if not hits:
            return ToolResult("não há nenhuma atividade em andamento para parar", ok=False, summary="nada rodando")
        for a in hits:
            acts.stop(a)
        return ToolResult("Parei: " + "; ".join(a.label for a in hits) + ".", summary=f"parou {len(hits)}")
    running = acts.active()
    lines = [f"- {a.label}: {STATES[a.state]} há {int(time.time() - a.started)} s" + (f", {a.steps} passo(s); último: {a.progress}" if a.steps else "") + f" [id {a.id}]"
             for a in running]
    done = [a for a in acts.recent(4) if not a.active]
    lines += [f"- {a.label}: {STATES.get(a.state, a.state)}" + (f" — {a.result}" if a.result else "") for a in done]
    if not lines:
        return ToolResult("nenhuma atividade em andamento nem recente", summary="nenhuma")
    head = f"{len(running)} em andamento" if running else "nada em andamento agora"
    return ToolResult(f"Atividades ({head}):\n" + "\n".join(lines), data={"activities": [a.public() for a in [*running, *done]]}, summary=head)


def register(reg) -> None:
    reg.register(Tool("atividades", "Atividades em andamento", "O que você está fazendo em segundo plano (ex.: procurando algo com uma câmera): "
                      "acao=ver conta como está indo; acao=parar interrompe (uma, por `qual`, ou todas). Use quando perguntarem 'achou?', "
                      "'ainda está procurando?', ou pedirem para parar.",
                      {"type": "object", "properties": {"acao": {"type": "string", "enum": ["ver", "parar"]},
                                                        "qual": {"type": "string", "description": "id ou parte do nome da atividade; vazio = todas"}},
                       "required": ["acao"]}, atividades, level="livre", category="casa", icon="⏳", timeout_s=6.0))
