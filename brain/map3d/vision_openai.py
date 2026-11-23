"""O modelo de visão da OpenAI para a Casa 3D (GPT‑6.2 Astra por padrão).

Responses API com imagens em data URL, raciocínio (`reasoning.effort`) e saída em JSON; num servidor compatível sem
Responses, cai para Chat Completions — o mesmo caminho do modelo de código (`selfcode/llm.py`).

O SDK não repete pedidos sozinho (`max_retries=0`): a repetição dele reenviaria os quadros sem passar pela trava do perfil
de privacidade. Quem repete é o analista, e cada envio daqui confere a trava (`allowed`, posta pelo serviço) — inclusive a
troca de Responses para Chat no meio de uma pergunta. Com um servidor de visão da rede de casa, a conexão vai direto
(`trust_env=False`): o proxy do ambiente pode estar fora de casa.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from .errors import PRIVATE_ONLY, Cancelled, PrivacyBlocked, VisionError
from .vision import VisionReply, local_endpoint, parse_json, run_cancellable

DEFAULT_MODEL = "gpt-6.2-astra"


class OpenAIVision:
    provider = "openai"

    def __init__(self, *, api_key: str | None, model: str | None = None, effort: str = "high", base_url: str | None = None,
                 timeout_s: float = 600.0) -> None:
        self.api_key = api_key
        self.model = model or DEFAULT_MODEL
        self.effort = effort
        self.base_url = base_url
        self.timeout_s = timeout_s
        self._client = None
        self._use_chat = False
        self.allowed: Callable[[], bool] | None = None  # a trava do perfil (o serviço põe): conferida antes de cada envio

    @property
    def name(self) -> str:
        return self.model

    def _get_client(self):
        if self._client is None:
            import openai

            kwargs: dict = {"api_key": self.api_key, "base_url": self.base_url, "timeout": self.timeout_s, "max_retries": 0}
            direct = getattr(openai, "DefaultHttpx2Client", None) or getattr(openai, "DefaultHttpxClient", None)
            if direct is not None and local_endpoint(self.base_url):  # o servidor da casa: sem o proxy do ambiente no caminho
                kwargs["http_client"] = direct(trust_env=False, timeout=self.timeout_s)
            self._client = openai.OpenAI(**kwargs)
        return self._client

    def _gate(self) -> None:
        if self.allowed is not None and not self.allowed():
            raise PrivacyBlocked(PRIVATE_ONLY)

    def ask(self, system: str, parts: list[dict], *, max_tokens: int = 32000, effort: str | None = None, cancel=None) -> VisionReply:
        if not self.api_key:
            raise VisionError("sem OPENAI_API_KEY: a análise do vídeo precisa de um modelo de visão na nuvem")
        effort = effort or self.effort
        t0 = time.monotonic()
        try:
            if not self._use_chat:
                try:
                    reply = run_cancellable(lambda: self._responses(system, parts, max_tokens, effort), cancel, self.timeout_s + 30)
                except (VisionError, Cancelled, PrivacyBlocked):
                    raise
                except Exception as exc:  # noqa: BLE001
                    if not _no_responses(exc):
                        raise
                    self._use_chat = True
                    self._gate()  # a mesma pergunta vai de novo, agora pelo Chat: o perfil pode ter mudado nesse meio-tempo
                    reply = run_cancellable(lambda: self._chat(system, parts, max_tokens, effort), cancel, self.timeout_s + 30)
            else:
                reply = run_cancellable(lambda: self._chat(system, parts, max_tokens, effort), cancel, self.timeout_s + 30)
        except (VisionError, Cancelled, PrivacyBlocked):
            raise
        except Exception as exc:  # noqa: BLE001
            raise VisionError(_describe(exc, self.model)) from exc
        reply.seconds = time.monotonic() - t0
        return reply

    def _responses(self, system: str, parts: list[dict], max_tokens: int, effort: str) -> VisionReply:
        self._gate()
        client = self._get_client()
        if not hasattr(client, "responses"):
            raise AttributeError("SDK sem Responses API")
        parts = _with_json_word(parts)
        content = []
        for p in parts:
            if p["type"] == "text":
                content.append({"type": "input_text", "text": p["text"]})
            else:
                content.append({"type": "input_image", "image_url": f"data:{p.get('mime', 'image/jpeg')};base64,{p['data']}", "detail": p.get("detail", "high")})
        kwargs: dict = {"model": self.model, "instructions": system, "input": [{"role": "user", "content": content}],
                        "text": {"format": {"type": "json_object"}}, "max_output_tokens": max_tokens, "store": False}
        if effort and effort != "none":
            kwargs["reasoning"] = {"effort": effort}
        resp = client.responses.create(**kwargs)
        text = getattr(resp, "output_text", "") or ""
        # parou no meio (o teto de saída): sem texto, ou com um JSON cortado que não se lê — o aviso diz o porquê, em vez de
        # "não devolveu o JSON esperado"
        if getattr(resp, "status", "completed") == "incomplete" and parse_json(text) is None:
            reason = getattr(getattr(resp, "incomplete_details", None), "reason", "?")
            raise VisionError(f"o modelo parou antes de responder ({reason}); tente um esforço menor (ROBO_MAP3D_EFFORT)")
        usage = getattr(resp, "usage", None)
        return VisionReply(text=text, data=parse_json(text), model=getattr(resp, "model", self.model) or self.model,
                           input_tokens=int(getattr(usage, "input_tokens", 0) or 0), output_tokens=int(getattr(usage, "output_tokens", 0) or 0))

    def _chat(self, system: str, parts: list[dict], max_tokens: int, effort: str) -> VisionReply:
        self._gate()
        content = []
        for p in parts:
            if p["type"] == "text":
                content.append({"type": "text", "text": p["text"]})
            else:
                content.append({"type": "image_url", "image_url": {"url": f"data:{p.get('mime', 'image/jpeg')};base64,{p['data']}", "detail": p.get("detail", "high")}})
        kwargs: dict = {"model": self.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
                        "response_format": {"type": "json_object"}, "max_completion_tokens": max_tokens}
        if effort and effort != "none":
            kwargs["reasoning_effort"] = effort
        resp = self._get_client().chat.completions.create(**kwargs)
        text = resp.choices[0].message.content or ""
        usage = getattr(resp, "usage", None)
        return VisionReply(text=text, data=parse_json(text), model=getattr(resp, "model", self.model) or self.model,
                           input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0), output_tokens=int(getattr(usage, "completion_tokens", 0) or 0))


def _with_json_word(parts: list[dict]) -> list[dict]:
    """A saída `json_object` exige a palavra "json" numa mensagem de ENTRADA (não basta estar nas instruções): sem ela a
    API devolve 400. Os pedidos do analista já a trazem; isto protege qualquer outro."""
    if any(p["type"] == "text" and "json" in p["text"].lower() for p in parts):
        return parts
    return [*parts, {"type": "text", "text": "Responda em JSON."}]


def _no_responses(exc: Exception) -> bool:
    if isinstance(exc, AttributeError):
        return True
    msg = str(exc).lower()
    return getattr(exc, "status_code", None) in (404, 405) and "model" not in msg


def _describe(exc: Exception, model: str) -> str:
    status = getattr(exc, "status_code", None)
    msg = str(exc)
    if status == 401:
        return "a OpenAI recusou a chave (401): confira OPENAI_API_KEY"
    if status == 404 or "model_not_found" in msg:
        return f"o modelo “{model}” não existe na sua conta da OpenAI: confira ROBO_MAP3D_MODEL"
    if status == 429:
        return f"limite ou crédito da OpenAI (429): {msg[:240]}"
    if status == 413 or "too large" in msg.lower():
        return "o pedido ficou grande demais para a OpenAI: diminua ROBO_MAP3D_FRAMES_PER_ROOM"
    return f"{type(exc).__name__}: {msg[:400]}"
