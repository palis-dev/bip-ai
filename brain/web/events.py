"""Barramento de eventos para o painel (Server-Sent Events).

Qualquer thread publica (`publish`); cada aba do navegador assina uma fila no loop do servidor.
Os últimos eventos ficam em memória para quem chega depois ver o que acabou de acontecer.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from typing import AsyncIterator


class EventBus:
    def __init__(self, history: int = 60) -> None:
        self._lock = threading.Lock()
        self._subs: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []
        self.history: deque[dict] = deque(maxlen=history)
        self._seq = 0

    def publish(self, kind: str, data: dict | None = None, *, keep: bool = True) -> dict:
        """`keep=False` para telemetria frequente (pose do corpo): vai aos assinantes, mas não ocupa o histórico de replay."""
        with self._lock:
            if keep:
                self._seq += 1
            # telemetria (keep=False) reaproveita o último id: o replay por Last-Event-ID segue só o histórico
            event = {"id": self._seq, "kind": kind, "ts": time.time(), "data": data or {}}
            if keep:
                self.history.append(event)
            subs = list(self._subs)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(_offer, q, event)
            except RuntimeError:  # loop fechado
                with self._lock:
                    if (loop, q) in self._subs:
                        self._subs.remove((loop, q))
        return event

    def subscribe(self) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self._lock:
            self._subs.append((loop, q))
        return loop, q

    def unsubscribe(self, sub: tuple[asyncio.AbstractEventLoop, asyncio.Queue]) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)

    @property
    def subscribers(self) -> int:
        with self._lock:
            return len(self._subs)

    async def stream(self, since: int = 0, keepalive_s: float = 15.0) -> AsyncIterator[str]:
        """Gerador de linhas SSE: replay do histórico (id > since), depois eventos ao vivo e pings."""
        sub = self.subscribe()
        try:
            for ev in list(self.history):
                if ev["id"] > since:
                    yield _format(ev)
            while True:
                try:
                    ev = await asyncio.wait_for(sub[1].get(), timeout=keepalive_s)
                    yield _format(ev)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            self.unsubscribe(sub)


def _offer(q: asyncio.Queue, event: dict) -> None:
    """Aparelho lento (celular na rede fraca): descarta o evento mais velho em vez de estourar a fila."""
    if q.full():
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            pass
    q.put_nowait(event)


def _format(ev: dict) -> str:
    return f"id: {ev['id']}\nevent: {ev['kind']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
