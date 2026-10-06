"""Cliente de chat unificado.

Tudo fala a API de chat compatível com OpenAI, então o mesmo código atende:
  - Ollama (Mac M1 16 GB)                                      -> http://localhost:11434/v1
  - llama-server (llama.cpp)                                   -> http://localhost:8080/v1
  - OpenAI na nuvem                                            -> https://api.openai.com/v1

A única diferença entre os "sabores" é como se liga/desliga o modo thinking.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from openai import OpenAI

from brain.config import Settings

Flavor = Literal["ollama", "llama_server", "openai_compat", "openai"]

_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


class Preempted(RuntimeError):
    """A geração foi interrompida porque alguém mais urgente precisou do modelo (só chamadas de fundo, com `cancel_event`)."""


@dataclass
class ChatResult:
    text: str
    model: str
    latency_s: float
    reasoning: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    raw: dict = field(default_factory=dict)
    tool_calls: list[dict] = field(default_factory=list)  # [{"id", "name", "arguments" (JSON)}] quando o modelo pede ferramentas


class ChatClient(Protocol):
    name: str

    def chat(
        self,
        messages: Sequence[dict],
        *,
        thinking: bool = False,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_mode: bool = False,
        timeout_s: float | None = None,
        cancel_event: "threading.Event | None" = None,
        tools: list[dict] | None = None,
    ) -> ChatResult: ...


class OpenAICompatChat:
    """Chat via SDK da OpenAI apontando para qualquer servidor compatível."""

    def __init__(
        self,
        *,
        base_url: str | None,
        api_key: str,
        model: str,
        flavor: Flavor,
        timeout_s: float = 120.0,
        default_max_tokens: int = 300,
        default_temperature: float | None = 0.7,
        reasoning_effort: str | None = None,
        think_model: str | None = None,
    ) -> None:
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout_s, max_retries=1)
        self.model = model
        self.think_model = think_model
        self.flavor = flavor
        self.default_max_tokens = default_max_tokens
        self.default_temperature = default_temperature
        self.reasoning_effort = reasoning_effort
        self.name = f"{flavor}:{model}"

    supports_tools = True

    # -- montagem dos parâmetros específicos de cada runtime -------------------------
    def _thinking_params(self, thinking: bool) -> tuple[dict, dict]:
        """Retorna (kwargs, extra_body) para ligar/desligar thinking no runtime."""
        kwargs: dict = {}
        extra: dict = {}
        if self.flavor == "ollama":
            # Ollama: reasoning_effort "none" desliga; low/medium/high ligam.
            extra["reasoning_effort"] = "medium" if thinking else "none"
        elif self.flavor == "llama_server":
            extra["chat_template_kwargs"] = {"enable_thinking": thinking}
        elif self.flavor == "openai":
            if self.reasoning_effort:
                kwargs["reasoning_effort"] = self.reasoning_effort
        # openai_compat genérico: não envia nada (vLLM/LM Studio variam); use um modelo
        # específico em think_model se quiser thinking nesses casos.
        return kwargs, extra

    def chat(
        self,
        messages: Sequence[dict],
        *,
        thinking: bool = False,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_mode: bool = False,
        timeout_s: float | None = None,
        cancel_event: "threading.Event | None" = None,
        tools: list[dict] | None = None,
    ) -> ChatResult:
        """`timeout_s` curto para trabalhos de fundo (visão contínua, evolução): eles não podem segurar o modelo por minutos.
        `cancel_event`: gera em streaming e para no meio (fechando a conexão: o servidor para de gerar) quando o evento é
        disparado — é assim que uma pergunta da pessoa passa na frente de uma descrição de câmera em andamento."""
        model = self.think_model if (thinking and self.think_model) else self.model
        client = self.client.with_options(timeout=timeout_s) if timeout_s else self.client
        if cancel_event is not None:
            return self._chat_streaming(client, model, messages, thinking=thinking, max_tokens=max_tokens, temperature=temperature,
                                        json_mode=json_mode, cancel_event=cancel_event)
        kwargs, extra = self._thinking_params(thinking)
        limit = max_tokens or self.default_max_tokens
        if self.flavor == "openai":
            # Modelos gpt-5.x exigem max_completion_tokens e não aceitam temperature.
            kwargs["max_completion_tokens"] = limit
        else:
            kwargs["max_tokens"] = limit
            temp = self.default_temperature if temperature is None else temperature
            if temp is not None:
                kwargs["temperature"] = temp
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        if tools:
            kwargs["tools"] = list(tools)
            kwargs["tool_choice"] = "auto"

        t0 = time.perf_counter()
        try:
            resp = client.chat.completions.create(
                model=model, messages=list(messages), extra_body=extra or None, **kwargs
            )
        except Exception as exc:  # noqa: BLE001 - fallback deliberado
            # Alguns modelos/runtimes rejeitam os campos de thinking; tenta sem eles.
            if not extra and "reasoning_effort" not in kwargs:
                raise
            kwargs.pop("reasoning_effort", None)
            if "thinking" not in str(exc).lower() and "reasoning" not in str(exc).lower():
                raise
            resp = client.chat.completions.create(model=model, messages=list(messages), **kwargs)
        latency = time.perf_counter() - t0

        choice = resp.choices[0]
        content = choice.message.content or ""
        reasoning = getattr(choice.message, "reasoning", None) or getattr(
            choice.message, "reasoning_content", None
        )
        # Defesa: alguns runtimes devolvem o <think> dentro do content.
        if "<think>" in content:
            m = re.search(r"<think>(.*?)</think>", content, re.DOTALL)
            if m and not reasoning:
                reasoning = m.group(1).strip()
            content = _THINK_RE.sub("", content)
        usage = getattr(resp, "usage", None)
        calls = []
        for tc in getattr(choice.message, "tool_calls", None) or []:
            fn = getattr(tc, "function", None)
            if fn is not None and getattr(fn, "name", None):
                calls.append({"id": getattr(tc, "id", None) or f"call_{len(calls)}", "name": fn.name, "arguments": fn.arguments or "{}"})
        return ChatResult(
            text=content.strip(),
            model=model,
            latency_s=latency,
            reasoning=reasoning,
            prompt_tokens=getattr(usage, "prompt_tokens", None) if usage else None,
            completion_tokens=getattr(usage, "completion_tokens", None) if usage else None,
            tool_calls=calls,
        )


    supports_cancel = True

    def _chat_streaming(self, client, model, messages, *, thinking, max_tokens, temperature, json_mode, cancel_event) -> ChatResult:
        kwargs, extra = self._thinking_params(thinking)
        limit = max_tokens or self.default_max_tokens
        if self.flavor == "openai":
            kwargs["max_completion_tokens"] = limit
        else:
            kwargs["max_tokens"] = limit
            temp = self.default_temperature if temperature is None else temperature
            if temp is not None:
                kwargs["temperature"] = temp
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        t0 = time.perf_counter()
        if cancel_event.is_set():
            raise Preempted("cancelada antes de começar")
        stream = client.chat.completions.create(model=model, messages=list(messages), extra_body=extra or None, stream=True, **kwargs)
        parts: list[str] = []
        try:
            for chunk in stream:
                if cancel_event.is_set():
                    raise Preempted("interrompida por um pedido mais urgente")
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                piece = getattr(delta, "content", None)
                if piece:
                    parts.append(piece)
        finally:
            try:
                stream.close()  # fecha a conexão: o Ollama/llama-server param de gerar
            except Exception:  # noqa: BLE001
                pass
        content = _THINK_RE.sub("", "".join(parts))
        return ChatResult(text=content.strip(), model=model, latency_s=time.perf_counter() - t0)


class FakeChatClient:
    """Cliente falso para testes e para a CLI em modo --fake.

    `responder` recebe (messages, thinking, json_mode) e devolve o texto; se None,
    usa respostas enfileiradas em `queue`, e por fim um eco simples.
    """

    def __init__(
        self,
        responder: Callable[[Sequence[dict], bool, bool], str] | None = None,
        queue: list[str] | None = None,
        name: str = "fake",
    ) -> None:
        self.responder = responder
        self.queue = list(queue or [])
        self.calls: list[dict] = []
        self.name = name
        self.model = name

    supports_tools = True

    def chat(
        self,
        messages: Sequence[dict],
        *,
        thinking: bool = False,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_mode: bool = False,
        timeout_s: float | None = None,
        cancel_event: "threading.Event | None" = None,
        tools: list[dict] | None = None,
    ) -> ChatResult:
        """Respostas podem ser texto ou {"tool_calls": [{"name", "arguments"}], "text": ""} (pedido de ferramenta, nos testes)."""
        self.calls.append({"messages": list(messages), "thinking": thinking, "json_mode": json_mode, "tools": tools})
        if self.responder is not None:
            text = self.responder(messages, thinking, json_mode)
        elif self.queue:
            text = self.queue.pop(0)
        else:
            last = message_text(messages[-1]) if messages else ""
            text = "[] " if json_mode else f"[neutro] Você disse: {last}"
        if isinstance(text, dict):
            calls = [{"id": c.get("id") or f"call_{i}", "name": c["name"], "arguments": c["arguments"] if isinstance(c.get("arguments"), str)
                      else json.dumps(c.get("arguments") or {}, ensure_ascii=False)} for i, c in enumerate(text.get("tool_calls") or [])]
            return ChatResult(text=str(text.get("text") or ""), model=self.name, latency_s=0.0, tool_calls=calls if tools else [])
        return ChatResult(text=text, model=self.name, latency_s=0.0)


def message_text(message: dict) -> str:
    """Texto de uma mensagem, mesmo quando o conteúdo é multimodal (lista de partes)."""
    content = message.get("content", "")
    if isinstance(content, str):
        return content
    return " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text").strip()


def image_message(text: str, image_b64: str, mime: str = "image/jpeg") -> dict:
    """Mensagem de usuário com texto + imagem no formato OpenAI (Ollama e llama-server aceitam)."""
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}"}},
        ],
    }


def build_local_client(s: Settings) -> OpenAICompatChat:
    # Ollama: contexto fixo (sem cortar o prompt em silêncio) e modelo preso na memória — ver brain/llm/ollama_tune.py
    from brain.llm.ollama_tune import prepare

    return OpenAICompatChat(
        base_url=s.local_base_url,
        api_key=s.local_api_key,
        model=prepare(s),
        think_model=s.local_think_model,
        flavor=s.local_backend,
        timeout_s=s.local_timeout_s,
        default_max_tokens=s.local_max_tokens,
        default_temperature=s.local_temperature,
    )


def build_cloud_client(s: Settings) -> OpenAICompatChat | None:
    if not s.cloud_available:
        return None
    return OpenAICompatChat(
        base_url=s.cloud_base_url,
        api_key=s.openai_api_key or "",
        model=s.cloud_model,
        flavor="openai",
        timeout_s=s.cloud_timeout_s,
        default_max_tokens=s.cloud_max_tokens,
        default_temperature=None,
        reasoning_effort=s.cloud_reasoning_effort,
    )
