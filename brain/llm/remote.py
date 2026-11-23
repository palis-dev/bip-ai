"""O cérebro remoto com o local de reserva.

O Qwen grande roda no vLLM do Modal (deploy/modal_qwen.py) e a GPU dorme quando ninguém fala. Com ela dormindo o Modal
responde 503 na hora (não enfileira), então a conversa nunca espera o boot: a fala vai para o modelo local e, em
paralelo, uma thread acorda o remoto (1-3 min). Daí em diante as falas vão para ele, até a GPU voltar a dormir.

Estados: "frio" (não sabemos ou dormiu) → tenta o remoto; "acordando" → nem tenta, vai direto para o local;
"acordado" → remoto; "erro" (401/403: token errado) → só o local, sem ficar acordando a GPU à toa.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence

from .client import ChatResult

_COLD_STATUS = {502, 503, 504}  # GPU dormindo, subindo ou trocando de contêiner


def _status(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    return code if isinstance(code, int) else None


def is_cold(exc: BaseException) -> bool:
    """O remoto não está de pé (vale acordar): 5xx de proxy, sem conexão ou estourou o tempo."""
    if _status(exc) in _COLD_STATUS:
        return True
    try:
        from openai import APIConnectionError  # APITimeoutError é subclasse
    except ImportError:  # pragma: no cover
        APIConnectionError = ()  # type: ignore[assignment]
    return isinstance(exc, (APIConnectionError, ConnectionError, TimeoutError))


def _slow_not_cold(exc: BaseException) -> bool:
    """Estourou o prazo ESPERANDO a resposta (conectou, mas demorou): o remoto está lento, não dormindo."""
    try:
        from openai import APITimeoutError
    except ImportError:  # pragma: no cover
        return False
    return isinstance(exc, APITimeoutError) and type(exc.__cause__).__name__ != "ConnectTimeout"


class RemoteFirstChat:
    """Mesma interface de ChatClient. `fallback` é o cliente local (o agente troca pelo embrulhado na faixa do modelo em
    `attach_loop`). `ping` checa se o remoto está de pé (padrão: GET /v1/models); trocável nos testes."""

    def __init__(self, remote, fallback, *, think_max_tokens: int | None = None, wake_timeout_s: float = 900.0,
                 wake_every_s: float = 5.0, ping: Callable[[], None] | None = None,
                 on_event: Callable[[str, dict], None] | None = None) -> None:
        self.remote = remote
        self.fallback = fallback
        self.think_max_tokens = think_max_tokens
        self.wake_timeout_s = wake_timeout_s
        self.wake_every_s = wake_every_s
        self.ping = ping or (lambda: remote.client.with_options(timeout=10.0).models.list())
        self.on_event = on_event
        self.state = "frio"
        self.last_error: str | None = None
        self.last_ok = 0.0
        self.stats = {"remote": 0, "fallback": 0, "errors": 0, "wakes": 0}
        self._lock = threading.Lock()
        self._waker: threading.Thread | None = None
        self._stop = threading.Event()

    supports_tools = True

    @property
    def name(self) -> str:
        return getattr(self.remote, "name", "remoto")

    @property
    def model(self) -> str:
        return getattr(self.remote, "model", self.name)

    @property
    def awake(self) -> bool:
        return self.state == "acordado"

    def _emit(self, kind: str, data: dict) -> None:
        if self.on_event is not None:
            try:
                self.on_event(kind, data)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ conversa
    def chat(self, messages: Sequence[dict], *, thinking: bool = False, max_tokens: int | None = None, temperature: float | None = None,
             json_mode: bool = False, timeout_s: float | None = None, cancel_event: "threading.Event | None" = None,
             tools: list[dict] | None = None) -> ChatResult:
        kw: dict = {"thinking": thinking, "max_tokens": max_tokens, "temperature": temperature, "json_mode": json_mode}
        if tools:
            kw["tools"] = tools
        if self.state in ("frio", "acordado") and cancel_event is None:  # chamada de fundo (preemptível) fica sempre no local
            remote_kw = dict(kw)
            if thinking and self.think_max_tokens:  # o raciocínio do vLLM conta no limite: o orçamento do local cortaria a fala
                remote_kw["max_tokens"] = max(max_tokens or 0, self.think_max_tokens)
            try:
                return self.direct(messages, **remote_kw)
            except Exception:  # noqa: BLE001 - qualquer falha do remoto cai no local (o `direct` já anotou o estado)
                pass
        with self._lock:
            self.stats["fallback"] += 1
        if cancel_event is not None:
            kw["cancel_event"] = cancel_event
        if timeout_s is not None:
            kw["timeout_s"] = timeout_s
        return self.fallback.chat(messages, **kw)

    def direct(self, messages: Sequence[dict], *, wake: bool = True, **kw) -> ChatResult:
        """Só o remoto, sem a reserva local: quem chama (o roteador de modelos) precisa saber que este nível falhou para
        escolher o próximo. Em sucesso marca "acordado"; em falha anota o estado e levanta. `wake=False`: GPU fria fica
        fria — quem a acorda é a conversa, não uma decisão de câmera."""
        try:
            res = self.remote.chat(messages, **kw)
        except Exception as exc:  # noqa: BLE001
            self._failed(exc, wake=wake)
            raise
        with self._lock:
            self.state, self.last_ok, self.last_error = "acordado", time.time(), None
            self.stats["remote"] += 1
        return res

    def _failed(self, exc: BaseException, *, wake: bool = True) -> None:
        msg = f"{type(exc).__name__}: {exc}"[:300]
        with self._lock:
            self.stats["errors"] += 1
            self.last_error = msg
        if is_cold(exc) and (wake or not _slow_not_cold(exc)):  # o prazo curto do roteador de modelos não prova que a GPU dormiu
            with self._lock:
                self.state = "frio"
            self._emit("remoto_frio", {"error": msg})
            if wake:
                self.wake()
        elif _status(exc) in (401, 403):
            with self._lock:
                self.state = "erro"  # token do Modal errado: não adianta acordar
            self._emit("remoto_erro", {"error": msg})
        # outros erros (400: prompt grande demais, ferramenta malformada…) valem só para esta fala

    # ------------------------------------------------------------------- acordar
    def wake(self) -> bool:
        """Acorda a GPU numa thread (a primeira requisição dispara o boot no Modal) e espera ela ficar pronta.
        Devolve False se já está acordada, acordando, ou com erro de credencial."""
        with self._lock:
            if self.state in ("acordado", "erro") or (self._waker is not None and self._waker.is_alive()):
                return False
            self.state = "acordando"
            self.stats["wakes"] += 1
            self._waker = threading.Thread(target=self._wake_loop, name="acordar-remoto", daemon=True)
            self._waker.start()
        self._emit("remoto_acordando", {})
        return True

    def _wake_loop(self) -> None:
        t0 = time.time()
        while not self._stop.is_set():
            try:
                self.ping()
            except Exception as exc:  # noqa: BLE001
                if _status(exc) in (401, 403):
                    with self._lock:
                        self.state, self.last_error = "erro", f"{type(exc).__name__}: {exc}"[:300]
                    self._emit("remoto_erro", {"error": self.last_error})
                    return
                if time.time() - t0 > self.wake_timeout_s:
                    with self._lock:
                        self.state, self.last_error = "frio", f"não acordou em {self.wake_timeout_s:.0f} s ({type(exc).__name__})"
                    self._emit("remoto_desistiu", {"error": self.last_error})
                    return
                self._stop.wait(self.wake_every_s)
                continue
            with self._lock:
                self.state, self.last_ok, self.last_error = "acordado", time.time(), None
            self._emit("remoto_acordado", {"s": round(time.time() - t0, 1)})
            return

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict:
        with self._lock:
            return {"state": self.state, "model": self.model, "last_error": self.last_error,
                    "last_ok": self.last_ok or None, **self.stats}
