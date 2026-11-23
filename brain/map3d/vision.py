"""O modelo de visão da Casa 3D: quem olha os quadros do vídeo e escreve o croqui.

Um contrato só para os dois provedores — `ask(system, parts)` com `parts` = textos e imagens na ordem em que o modelo deve
vê-los — e a escolha de qual usar (`ROBO_MAP3D_PROVIDER`):

- `anthropic`  Claude Fable 5.2 (`vision_anthropic.py`, precisa do pacote `anthropic` e de `ANTHROPIC_API_KEY`);
- `openai`     GPT‑6.2 Astra (`vision_openai.py`, com a `OPENAI_API_KEY` que o Bip já usa);
- `auto`       Anthropic se houver chave e pacote, senão OpenAI.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from .errors import Cancelled, VisionError


@dataclass
class VisionReply:
    text: str
    data: dict | None
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


class VisionModel(Protocol):
    provider: str

    @property
    def name(self) -> str: ...

    def ask(self, system: str, parts: list[dict], *, max_tokens: int = 32000, effort: str | None = None,
            cancel: threading.Event | None = None) -> VisionReply: ...


def text_part(text: str) -> dict:
    return {"type": "text", "text": text}


def image_part(b64: str, *, mime: str = "image/jpeg", detail: str = "high") -> dict:
    return {"type": "image", "data": b64, "mime": mime, "detail": detail}


def parse_json(text: str) -> dict | None:
    """JSON tolerante: aceita cercas ```json, texto antes/depois e vírgulas sobrando."""
    if not text:
        return None
    t = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if fence:
        t = fence.group(1)
    for cand in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t and "}" in t else ""):
        if not cand:
            continue
        for attempt in (cand, re.sub(r",\s*([}\]])", r"\1", cand)):
            try:
                data = json.loads(attempt)
            except ValueError:
                continue
            return data if isinstance(data, dict) else None
    return None


def run_cancellable(fn: Callable[[], VisionReply], cancel: threading.Event | None, timeout_s: float) -> VisionReply:
    """Roda `fn` numa thread e volta quando terminar, quando o dono cancelar ou no prazo (a resposta atrasada é descartada)."""
    box: dict = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - devolvido para quem chamou
            box["error"] = exc

    th = threading.Thread(target=target, name="casa3d-visao", daemon=True)
    th.start()
    deadline = time.monotonic() + timeout_s
    while th.is_alive():
        if cancel is not None and cancel.is_set():
            raise Cancelled("análise cancelada")
        if time.monotonic() > deadline:
            raise VisionError(f"o modelo de visão não respondeu em {timeout_s:.0f} s")
        th.join(0.25)
    if "error" in box:
        raise box["error"]
    return box["value"]


@dataclass
class FakeVision:
    """Modelo roteirizado para os testes: cada chamada devolve o próximo item (dict, texto ou função(system, parts))."""

    script: list = field(default_factory=list)
    model: str = "fake-visao"
    provider: str = "fake"
    calls: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.model

    def ask(self, system: str, parts: list[dict], *, max_tokens: int = 32000, effort: str | None = None, cancel=None) -> VisionReply:
        self.calls.append({"system": system, "parts": parts, "effort": effort})
        if cancel is not None and cancel.is_set():
            raise Cancelled("análise cancelada")
        item = self.script.pop(0) if self.script else {}
        if callable(item):
            item = item(system, parts)
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        return VisionReply(text=text, data=parse_json(text), model=self.model, input_tokens=1000, output_tokens=500)


# ----------------------------------------------------------------------------- onde o modelo roda
# as redes que não saem de casa, uma a uma: `ip.is_private` do Python também aceita Teredo (2001::/32), NAT64 (64:ff9b:1::/48),
# as faixas de documentação e de testes de rede — endereços que levam o pedido para fora
_HOME_NETS = tuple(ipaddress.ip_network(n) for n in (
    "127.0.0.0/8",      # este notebook
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",  # a rede de casa (RFC 1918)
    "169.254.0.0/16",   # link-local (dois aparelhos ligados direto)
    "::1/128", "fe80::/10", "fc00::/7",  # o mesmo no IPv6: loopback, link-local e a rede local única (ULA)
))
# 0.0.0.0 (e o "::" do IPv6) como destino é "esta máquina": no macOS e no Linux a conexão vai para o próprio notebook, no Windows
# ela nem abre — nunca sai de casa. É o que muita gente copia do `OLLAMA_HOST=0.0.0.0`. O resto de 0.0.0.0/8 não é destino válido
_THIS_HOST = (ipaddress.ip_address("0.0.0.0"), ipaddress.ip_address("::"))
_CLOUD_TAGS = (":cloud", "-cloud")  # o Ollama roda esses modelos em ollama.com, mesmo chamado pelo daemon local


def _hosts(url: str) -> list[str]:
    """O host do endereço, lido pelos dois jeitos que importam: o `urlparse` e o `httpx2.URL` (o do SDK, que é quem conecta) —
    um endereço que os dois leem diferente não passa por local."""
    from urllib.parse import unquote, urlparse

    full = url if "//" in url else f"http://{url}"
    hosts = [unquote(urlparse(full).hostname or "").lower()]
    try:
        import httpx2

        hosts.append(unquote(str(httpx2.URL(full).host or "")).lower())
    except ImportError:
        pass
    except Exception:  # noqa: BLE001 - o cliente do SDK nem aceitaria esse endereço: não é local
        hosts.append("")
    return hosts


def _home_host(host: str) -> bool:
    if not host:
        return False
    if host == "localhost" or host.endswith((".local", ".localhost")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):  # ::ffff:192.168.0.5 é o 192.168.0.5
        ip = ip.ipv4_mapped
    return ip in _THIS_HOST or any(ip in net for net in _HOME_NETS if net.version == ip.version)


def local_endpoint(url: str | None) -> bool:
    """O servidor de visão configurado roda nesta casa (este notebook, a rede local, um nome .local)? Aí nada sai do notebook."""
    if not url or not isinstance(url, str):
        return False
    return all(_home_host(h) for h in _hosts(url.strip()))


def cloud_model(model: str | None) -> bool:
    """Um modelo `:cloud`/`-cloud` do Ollama roda na nuvem mesmo pedido ao daemon local: conta como saída."""
    name = str(model or "").lower()
    return any(tag in name for tag in _CLOUD_TAGS)


def vision_base_url(settings) -> str | None:
    """O servidor compatível com a OpenAI da visão (ROBO_MAP3D_BASE_URL, senão o da nuvem do Bip)."""
    return getattr(settings, "map3d_base_url", None) or getattr(settings, "cloud_base_url", None)


# ----------------------------------------------------------------------------- qual modelo usar
def _anthropic_ready(settings) -> tuple[bool, str]:
    try:
        import anthropic  # noqa: F401
    except Exception:  # noqa: BLE001
        return False, "falta o pacote anthropic (pip install -e '.[casa3d]')"
    if getattr(settings, "anthropic_api_key", None) or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True, ""
    return False, "falta a ANTHROPIC_API_KEY no .env"


def vision_status(settings) -> dict:
    """{"available", "provider", "model", "reason"}: o que o painel mostra antes de aceitar um vídeo."""
    mode = str(getattr(settings, "map3d_provider", "auto") or "auto").lower()
    model = getattr(settings, "map3d_model", None)
    has_openai = bool(getattr(settings, "openai_api_key", None))
    ant_ok, ant_why = _anthropic_ready(settings)
    if mode == "anthropic" or (mode == "auto" and ant_ok):
        try:
            from .vision_anthropic import DEFAULT_MODEL
        except ImportError:  # sem o pacote `anthropic` o módulo nem carrega: o painel ainda precisa saber o que falta
            DEFAULT_MODEL = "claude-fable-5-2"

        return {"available": ant_ok, "provider": "anthropic", "model": model or DEFAULT_MODEL, "reason": ant_why}
    if mode in ("openai", "auto"):
        from .vision_openai import DEFAULT_MODEL

        why = "" if has_openai else ("falta uma chave de modelo de visão: OPENAI_API_KEY (GPT Astra) ou ANTHROPIC_API_KEY (Claude Fable) no .env")
        return {"available": has_openai, "provider": "openai", "model": model or DEFAULT_MODEL, "reason": why}
    return {"available": False, "provider": mode, "model": model or "", "reason": f"ROBO_MAP3D_PROVIDER desconhecido: {mode} (use auto, anthropic ou openai)"}


def build_vision(settings) -> VisionModel:
    st = vision_status(settings)
    if not st["available"]:
        raise VisionError(st["reason"] or "nenhum modelo de visão configurado")
    effort = str(getattr(settings, "map3d_effort", "high") or "high")
    timeout = float(getattr(settings, "map3d_timeout_s", 600.0) or 600.0)
    if st["provider"] == "anthropic":
        from .vision_anthropic import AnthropicVision

        return AnthropicVision(api_key=getattr(settings, "anthropic_api_key", None), model=st["model"], effort=effort, timeout_s=timeout)
    from .vision_openai import OpenAIVision

    return OpenAIVision(api_key=settings.openai_api_key, model=st["model"], effort=effort, timeout_s=timeout, base_url=vision_base_url(settings))
