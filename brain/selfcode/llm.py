"""O modelo de código (OpenAI GPT‑6 Sol por padrão) — chamado só pelo pipeline, nunca na conversa.

Usa a Responses API (`reasoning.effort`, saída em JSON); se o servidor/SDK não tiver Responses, cai para Chat
Completions com `reasoning_effort`. Cada chamada roda numa thread própria para poder ser abandonada se o dono
cancelar a análise (a resposta, se chegar depois, é descartada).
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field


class CodeModelError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    """A análise foi cancelada pelo dono (ou o Bip está desligando)."""


@dataclass
class CodeReply:
    text: str
    data: dict | None
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    latency_s: float = 0.0
    api: str = "responses"

    def usage(self) -> dict:
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens, "reasoning_tokens": self.reasoning_tokens,
                "cached_tokens": self.cached_tokens, "latency_s": round(self.latency_s, 1)}


def parse_json(text: str) -> dict | None:
    """JSON tolerante: aceita cercas ```json, texto antes/depois e vírgulas finais simples."""
    if not text:
        return None
    t = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if fence:
        t = fence.group(1)
    for candidate in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t and "}" in t else ""):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
            return data if isinstance(data, dict) else None
        except ValueError:
            try:
                data = json.loads(re.sub(r",\s*([}\]])", r"\1", candidate))
                return data if isinstance(data, dict) else None
            except ValueError:
                continue
    return None


def _usage_from(obj) -> tuple[int, int, int, int]:
    u = getattr(obj, "usage", None)
    if u is None:
        return 0, 0, 0, 0
    inp = getattr(u, "input_tokens", None) or getattr(u, "prompt_tokens", None) or 0
    out = getattr(u, "output_tokens", None) or getattr(u, "completion_tokens", None) or 0
    det = getattr(u, "output_tokens_details", None) or getattr(u, "completion_tokens_details", None)
    reasoning = getattr(det, "reasoning_tokens", 0) or 0 if det is not None else 0
    idet = getattr(u, "input_tokens_details", None) or getattr(u, "prompt_tokens_details", None)
    cached = getattr(idet, "cached_tokens", 0) or 0 if idet is not None else 0
    return int(inp), int(out), int(reasoning), int(cached)


def _run_cancellable(fn: Callable[[], object], cancel_event: threading.Event | None, timeout_s: float):
    """Roda `fn` numa thread; volta quando terminar, quando o dono cancelar ou no timeout."""
    box: dict = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - devolvido para quem chamou
            box["error"] = exc

    th = threading.Thread(target=target, name="modelo-de-codigo", daemon=True)
    th.start()
    deadline = time.monotonic() + timeout_s
    while th.is_alive():
        if cancel_event is not None and cancel_event.is_set():
            raise Cancelled("análise cancelada")
        if time.monotonic() > deadline:
            raise CodeModelError(f"o modelo de código não respondeu em {timeout_s:.0f}s")
        th.join(0.25)
    if "error" in box:
        raise box["error"]
    return box.get("value")


class CodeModel:
    def __init__(self, *, api_key: str | None, model: str = "gpt-6-sol", effort: str = "high", base_url: str | None = None,
                 timeout_s: float = 900.0, max_output_tokens: int = 64_000) -> None:
        self.api_key = api_key
        self.model = model
        self.effort = effort
        self.base_url = base_url
        self.timeout_s = timeout_s
        self.max_output_tokens = max_output_tokens
        self._client = None
        self._use_chat = False  # descoberto na primeira chamada se Responses não existir

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    @property
    def name(self) -> str:
        return self.model

    def _get_client(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(api_key=self.api_key, base_url=self.base_url, timeout=self.timeout_s, max_retries=2)
        return self._client

    def complete(self, messages: Sequence[dict], *, effort: str | None = None, max_output_tokens: int | None = None,
                 cancel_event: threading.Event | None = None) -> CodeReply:
        if not self.available:
            raise CodeModelError("sem OPENAI_API_KEY: o pipeline de código precisa da API da OpenAI")
        effort = effort or self.effort
        max_out = max_output_tokens or self.max_output_tokens
        t0 = time.monotonic()
        if not self._use_chat:
            try:
                reply = _run_cancellable(lambda: self._responses(messages, effort, max_out), cancel_event, self.timeout_s + 30)
                reply.latency_s = time.monotonic() - t0
                return reply
            except (Cancelled, CodeModelError):
                raise
            except Exception as exc:  # noqa: BLE001
                if not _looks_unsupported(exc):
                    raise CodeModelError(_describe(exc)) from exc
                self._use_chat = True  # servidor compatível sem Responses: segue por Chat Completions
        try:
            reply = _run_cancellable(lambda: self._chat(messages, effort, max_out), cancel_event, self.timeout_s + 30)
        except (Cancelled, CodeModelError):
            raise
        except Exception as exc:  # noqa: BLE001
            raise CodeModelError(_describe(exc)) from exc
        reply.latency_s = time.monotonic() - t0
        return reply

    def _responses(self, messages: Sequence[dict], effort: str, max_out: int) -> CodeReply:
        client = self._get_client()
        if not hasattr(client, "responses"):
            raise AttributeError("SDK sem Responses API")
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        items = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
        kwargs: dict = {"model": self.model, "input": items, "text": {"format": {"type": "json_object"}},
                        "max_output_tokens": max_out, "store": False}
        if system:
            kwargs["instructions"] = system
        if effort:
            kwargs["reasoning"] = {"effort": effort}
        resp = client.responses.create(**kwargs)
        status = getattr(resp, "status", "completed")
        text = getattr(resp, "output_text", "") or ""
        if status == "incomplete" and not text.strip():
            reason = getattr(getattr(resp, "incomplete_details", None), "reason", "?")
            raise CodeModelError(f"resposta incompleta do modelo ({reason}); tente um esforço menor ou uma intenção mais focada")
        inp, out, rsn, cached = _usage_from(resp)
        return CodeReply(text=text, data=parse_json(text), model=getattr(resp, "model", self.model) or self.model,
                         input_tokens=inp, output_tokens=out, reasoning_tokens=rsn, cached_tokens=cached, api="responses")

    def _chat(self, messages: Sequence[dict], effort: str, max_out: int) -> CodeReply:
        client = self._get_client()
        kwargs: dict = {"model": self.model, "messages": list(messages), "response_format": {"type": "json_object"},
                        "max_completion_tokens": max_out}
        if effort and effort != "none":
            kwargs["reasoning_effort"] = effort
        resp = client.chat.completions.create(**kwargs)
        text = resp.choices[0].message.content or ""
        inp, out, rsn, cached = _usage_from(resp)
        return CodeReply(text=text, data=parse_json(text), model=getattr(resp, "model", self.model) or self.model,
                         input_tokens=inp, output_tokens=out, reasoning_tokens=rsn, cached_tokens=cached, api="chat")


def _looks_unsupported(exc: Exception) -> bool:
    if isinstance(exc, AttributeError):
        return True
    status = getattr(exc, "status_code", None)
    msg = str(exc).lower()
    return status in (404, 405) or "responses" in msg and ("not found" in msg or "unsupported" in msg)


def _describe(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    msg = str(exc)
    if status == 401:
        return "a OpenAI recusou a chave (401): confira OPENAI_API_KEY"
    if status == 404 or "model_not_found" in msg:
        return f"modelo não encontrado na sua conta (404): confira ROBO_SELFCODE_MODEL — {msg[:300]}"
    if status == 429:
        return f"limite/crédito da OpenAI (429): {msg[:300]}"
    return f"{type(exc).__name__}: {msg[:500]}"


@dataclass
class FakeCodeModel:
    """Modelo roteirizado para testes: cada chamada devolve o próximo item (dict, str ou função(messages) -> dict|str)."""

    script: list = field(default_factory=list)
    model: str = "fake-code"
    effort: str = "high"
    calls: list = field(default_factory=list)
    delay_s: float = 0.0

    @property
    def available(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return self.model

    def complete(self, messages: Sequence[dict], *, effort: str | None = None, max_output_tokens: int | None = None,
                 cancel_event: threading.Event | None = None) -> CodeReply:
        self.calls.append({"messages": list(messages), "effort": effort or self.effort})
        if self.delay_s:
            end = time.monotonic() + self.delay_s
            while time.monotonic() < end:
                if cancel_event is not None and cancel_event.is_set():
                    raise Cancelled("análise cancelada")
                time.sleep(0.01)
        if not self.script:
            raise CodeModelError("roteiro do modelo falso acabou")
        item = self.script.pop(0)
        if callable(item):
            item = item(list(messages))
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        size = sum(len(m.get("content", "")) for m in messages)
        return CodeReply(text=text, data=parse_json(text), model=self.model, input_tokens=size // 4, output_tokens=len(text) // 4, api="fake")
