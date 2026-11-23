"""O modelo de visão da Anthropic para a Casa 3D (Claude Fable 5.2 por padrão), pelo SDK oficial `anthropic`.

- o raciocínio do Fable está sempre ligado: a profundidade é dada por `output_config.effort`;
- a resposta vem em streaming (`.stream()` + `get_final_message()`): um croqui de casa inteira leva minutos e é longo;
- recusa de segurança (`stop_reason == "refusal"`): o pedido já sai com o fallback do servidor ligado
  (`fallbacks="default"`), que refaz a chamada em outro modelo; se a cadeia inteira recusar, vira um erro explicado;
- o SDK não repete pedidos sozinho (`max_retries=0`): a repetição dele reenviaria os quadros sem passar pela trava do perfil
  de privacidade. Quem repete é o analista; cada envio daqui confere a trava (`allowed`, posta pelo serviço).
"""

from __future__ import annotations

import time
from collections.abc import Callable

import anthropic

from .errors import PRIVATE_ONLY, Cancelled, PrivacyBlocked, VisionError
from .vision import VisionReply, parse_json, run_cancellable

DEFAULT_MODEL = "claude-fable-5-2"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
_WITH_FALLBACK = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")


class AnthropicVision:
    provider = "anthropic"

    def __init__(self, *, api_key: str | None = None, model: str | None = None, effort: str = "high", timeout_s: float = 600.0) -> None:
        self.model = model or DEFAULT_MODEL
        self.effort = effort
        self.timeout_s = timeout_s
        self.allowed: Callable[[], bool] | None = None  # a trava do perfil (o serviço põe): conferida antes de cada envio
        # sem chave explícita, o SDK resolve sozinho (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN ou o perfil do `ant auth login`)
        key = {"api_key": api_key} if api_key else {}
        self._client = anthropic.Anthropic(**key, timeout=timeout_s, max_retries=0)

    @property
    def name(self) -> str:
        return self.model

    def ask(self, system: str, parts: list[dict], *, max_tokens: int = 32000, effort: str | None = None, cancel=None) -> VisionReply:
        t0 = time.monotonic()
        try:
            reply = run_cancellable(lambda: self._stream(system, parts, max_tokens, effort or self.effort), cancel, self.timeout_s + 30)
        except anthropic.AuthenticationError as exc:
            raise VisionError("a Anthropic recusou a chave (401): confira ANTHROPIC_API_KEY") from exc
        except anthropic.PermissionDeniedError as exc:
            raise VisionError(f"a chave da Anthropic não tem acesso a “{self.model}”: {exc.message[:200]}") from exc
        except anthropic.NotFoundError as exc:
            raise VisionError(f"o modelo “{self.model}” não existe na Anthropic: confira ROBO_MAP3D_MODEL") from exc
        except anthropic.RateLimitError as exc:
            raise VisionError(f"limite de uso da Anthropic (429): {exc.message[:200]} — tente de novo em instantes") from exc
        except anthropic.BadRequestError as exc:
            raise VisionError(f"a Anthropic não aceitou o pedido: {exc.message[:300]}") from exc
        except anthropic.APIStatusError as exc:
            raise VisionError(f"erro da Anthropic ({exc.status_code}): {exc.message[:240]}") from exc
        except anthropic.APIConnectionError as exc:
            raise VisionError("sem conexão com a Anthropic — confira a internet") from exc
        except (VisionError, Cancelled, PrivacyBlocked):
            raise
        except Exception as exc:  # noqa: BLE001 - a rede caiu no meio do streaming: o SDK repassa o erro do httpx2 cru
            # sem isto o analista não tenta de novo nem deixa o cômodo vazio: a análise inteira parava
            raise VisionError(f"a resposta da Anthropic não chegou inteira ({type(exc).__name__}: {str(exc)[:200]})") from exc
        reply.seconds = time.monotonic() - t0
        return reply

    def _stream(self, system: str, parts: list[dict], max_tokens: int, effort: str) -> VisionReply:
        if self.allowed is not None and not self.allowed():
            raise PrivacyBlocked(PRIVATE_ONLY)
        content = []
        for p in parts:
            if p["type"] == "text":
                content.append({"type": "text", "text": p["text"]})
            else:
                content.append({"type": "image", "source": {"type": "base64", "media_type": p.get("mime", "image/jpeg"), "data": p["data"]}})
        kwargs: dict = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": [{"role": "user", "content": content}],
                        "output_config": {"effort": effort}}
        if self.model in _WITH_FALLBACK:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        with self._client.beta.messages.stream(**kwargs) as stream:
            message = stream.get_final_message()
        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            why = getattr(details, "explanation", None) or getattr(details, "category", None) or "sem detalhes"
            raise VisionError(f"o modelo recusou analisar o vídeo ({why})")
        text = "".join(block.text for block in message.content if block.type == "text")
        if message.stop_reason == "max_tokens" and parse_json(text) is None:
            raise VisionError("a resposta do modelo foi cortada no meio (casa muito grande para uma resposta só)")
        usage = message.usage
        return VisionReply(text=text, data=parse_json(text), model=message.model or self.model,
                           input_tokens=int(usage.input_tokens or 0), output_tokens=int(usage.output_tokens or 0))
