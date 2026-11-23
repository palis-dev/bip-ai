"""Ajuste do Ollama para a máquina onde o Bip roda (Mac M1 com 16 GB).

Três problemas silenciosos fazem um modelo local parecer "burro" ou lento:

1. **Contexto curto.** Pela API /v1 o Ollama usa o contexto padrão do servidor (4k tokens em máquinas com pouca
   memória) e corta o começo do prompt sem avisar — justamente a persona e as memórias. Aqui o contexto vira parte do
   modelo: criamos um modelo derivado (`bip-qwen3.5-9b-c8192`) pela API /api/create, e toda chamada /v1 já nasce com 8k.
2. **Modelo descarregado.** Depois de 5 min sem uso o Ollama tira o modelo da memória, e a próxima fala paga o
   carregamento (vários segundos). Um pedido com `keep_alive=-1` prende o cérebro e o embedder na memória.
3. **Recarregamento por troca de parâmetros.** Se o contexto pedido muda entre chamadas, o Ollama descarrega e carrega
   o modelo de novo. O modelo derivado evita isso: o contexto é sempre o mesmo.

Tudo é "melhor esforço": se o Ollama não responde ou algo falha, o Bip segue com o modelo original.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import urllib.request

from brain.config import Settings

log = logging.getLogger(__name__)

_lock = threading.Lock()
_resolved: dict[tuple[str, str, int], str] = {}
_pinned: set[tuple[str, str]] = set()


def native_base(base_url: str) -> str:
    """`http://localhost:11434/v1` -> `http://localhost:11434` (a API nativa do Ollama fica fora do /v1)."""
    b = base_url.rstrip("/")
    return b[:-3] if b.endswith("/v1") else b


def _call(base: str, path: str, payload: dict | None = None, *, timeout: float = 5.0) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"},
                                 method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL vem da configuração local
        body = resp.read()
    return json.loads(body) if body else {}


def installed_models(base: str, timeout: float = 3.0) -> dict[str, int]:
    """Modelos baixados: nome -> tamanho em bytes."""
    data = _call(base, "/api/tags", timeout=timeout)
    return {m["name"]: int(m.get("size") or 0) for m in data.get("models", [])}


def loaded_models(base: str, timeout: float = 3.0) -> list[dict]:
    """Modelos carregados agora na memória (`/api/ps`): name, size, size_vram, context_length…"""
    return list(_call(base, "/api/ps", timeout=timeout).get("models", []))


def has_model(models: dict[str, int] | set[str], name: str) -> bool:
    return name in models or (":" not in name and f"{name}:latest" in models)


def tuned_name(model: str, num_ctx: int) -> str:
    slug = re.sub(r"[^a-z0-9.]+", "-", model.lower()).strip("-")
    return f"bip-{slug}-c{num_ctx}"


def _resolve(base: str, model: str, num_ctx: int | None) -> tuple[str, bool]:
    """(nome a usar, servidor respondeu?). Só guardamos o resultado em cache quando o servidor respondeu."""
    try:
        models = installed_models(base)
    except Exception:  # noqa: BLE001 - servidor fora do ar: o erro "de verdade" aparece na primeira fala
        return model, False
    if not num_ctx or not has_model(models, model):
        return model, True  # modelo ausente: deixa o erro normal aparecer (o doctor explica o `ollama pull`)
    tuned = tuned_name(model, int(num_ctx))
    if has_model(models, tuned):
        return tuned, True
    try:
        _call(base, "/api/create", {"model": tuned, "from": model, "parameters": {"num_ctx": int(num_ctx)}, "stream": False},
              timeout=180.0)
        log.info("modelo derivado criado: %s (contexto %d)", tuned, num_ctx)
        return tuned, True
    except Exception as exc:  # noqa: BLE001
        log.warning("não consegui criar %s (%s); usando %s com o contexto padrão do servidor", tuned, exc, model)
        return model, True


def keep_loaded(base: str, model: str, embed_model: str | None = None) -> None:
    """Carrega e prende na memória o cérebro (e o embedder). Roda numa thread: não bloqueia a partida."""
    for kind, name in (("generate", model), ("embed", embed_model)):
        if not name or (base, name) in _pinned:
            continue
        try:
            if kind == "generate":
                _call(base, "/api/generate", {"model": name, "prompt": "", "keep_alive": -1, "stream": False}, timeout=300.0)
            else:
                _call(base, "/api/embed", {"model": name, "input": "aquecer", "keep_alive": -1}, timeout=120.0)
            _pinned.add((base, name))
        except Exception as exc:  # noqa: BLE001
            log.warning("não consegui prender %s na memória: %s", name, exc)


def swap_back(base: str, big: str, small: str | None) -> None:
    """O modelo local MAIOR acabou de responder: tira-o da memória e prende o pequeno de novo (o M1 de 16 GB não segura os dois).
    Roda dentro da faixa do modelo, então os prazos são curtos. Melhor esforço: nunca levanta."""
    for body, timeout in (({"model": big, "prompt": "", "keep_alive": 0, "stream": False}, 5.0),  # descarregar é só um sinal
                          ({"model": small, "prompt": "", "keep_alive": -1, "stream": False} if small else None, 20.0)):
        if body is None:
            continue
        try:
            _call(base, "/api/generate", body, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            log.warning("não consegui devolver a memória ao modelo pequeno (%s): %s", body["model"], exc)


def prepare(s: Settings, model: str | None = None, *, pin: bool = True) -> str:
    """Nome do modelo que o cliente local deve usar (padrão: `s.local_model`). `pin=False` não o prende na memória — é o
    caso do modelo local maior, que entra e sai. Nunca levanta exceção."""
    model = model or s.local_model
    if s.local_backend != "ollama" or not s.local_tune:
        return model
    base = native_base(s.local_base_url)
    key = (base, model, int(s.local_num_ctx or 0))
    with _lock:
        effective = _resolved.get(key)
        if effective is None:
            effective, ok = _resolve(base, model, s.local_num_ctx)
            if ok:
                _resolved[key] = effective
    if pin and s.local_keep_loaded and (base, effective) not in _pinned:
        threading.Thread(target=keep_loaded, args=(base, effective, s.embed_model), daemon=True, name="ollama-keep-loaded").start()
    return effective
