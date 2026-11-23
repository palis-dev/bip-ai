"""O cérebro de texto usando ferramentas: chama o modelo com as ferramentas, executa o que ele pedir, devolve os
resultados e repete (até `tools_max_rounds`). A última rodada vai sem ferramentas — sempre termina com uma fala.

Funciona com o Qwen no Ollama (function calling da API compatível com OpenAI), com a nuvem e com o cliente falso dos
testes. Se o modelo local escrever a chamada como texto (`<tool_call>{…}</tool_call>`, comum em modelos pequenos), ela é
reconhecida também. Na nuvem, os nomes da família vão pseudonimizados: os argumentos voltam com os nomes reais antes de
executar e os resultados voltam pseudonimizados.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable

from .registry import ToolContext, ToolRegistry

_INLINE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)
# "vou checar o clima" sem chamar nada: modelo pequeno prometendo em vez de usar a ferramenta
_PROMISE = re.compile(r"\b(?:vou|deixa eu|deixe-me|já vou|vou já)\s+(?:dar uma\s+)?(?:checar|verificar|ver|olhar|pesquisar|buscar|procurar|consultar|conferir)", re.I)
_NUDGE = "Você disse que ia verificar, mas não chamou nenhuma ferramenta. Chame a ferramenta agora; não prometa."


def parse_inline_calls(text: str, names: set[str]) -> list[dict]:
    calls = []
    for m in _INLINE.finditer(text or ""):
        try:
            obj = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        name = obj.get("name")
        if name in names:
            args = obj.get("arguments", obj.get("parameters", {}))
            calls.append({"id": "inline_" + secrets.token_hex(4), "name": name, "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)})
    return calls


def strip_inline(text: str) -> str:
    return _INLINE.sub("", text or "").strip()


def _map_strings(obj, fn: Callable[[str], str]):
    if isinstance(obj, str):
        return fn(obj)
    if isinstance(obj, list):
        return [_map_strings(x, fn) for x in obj]
    if isinstance(obj, dict):
        return {k: _map_strings(v, fn) for k, v in obj.items()}
    return obj


def chat_with_tools(client, messages: list[dict], registry: ToolRegistry | None, ctx: ToolContext, *, kind: str = "text",
                    max_rounds: int = 4, name_map: dict[str, str] | None = None, on_call: Callable[[str, dict, object], None] | None = None,
                    **chat_kwargs):
    """Devolve (ChatResult final, [ferramentas usadas]).
    No texto local (`kind="text"`), só vão as ferramentas que a fala pede (`select.pick_tools`): o modelo local lê o
    prompt devagar e a descrição de todas custava ~30 s por turno. A nuvem recebe todas."""
    names_wanted = None
    if kind == "text" and registry is not None and getattr(registry.s, "tools_text_select", True):
        from .select import pick_tools

        said = [m["content"] for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str)]
        names_wanted = pick_tools(*said[-2:])
        watch = getattr(registry, "watch", None)
        if watch is not None and said and "camera" not in names_wanted and watch.camera_for(said[-1]) is not None:
            names_wanted.add("camera")  # falam de algo que uma câmera já viu ("me mostra a caixa de areia"): ela entra sem ser citada
        if not names_wanted:
            return client.chat(messages, **chat_kwargs), []
    specs = registry.specs(kind, ctx, names=names_wanted) if registry is not None else []
    if not specs or not getattr(client, "supports_tools", False):
        return client.chat(messages, **chat_kwargs), []
    names = {s["function"]["name"] for s in specs}
    msgs = [dict(m) for m in messages]
    guide = registry.guidance()
    if guide and msgs and msgs[0].get("role") == "system" and isinstance(msgs[0].get("content"), str):
        msgs[0]["content"] = msgs[0]["content"] + "\n\n## Ferramentas\n" + guide
    used: list[dict] = []
    res = None
    for rnd in range(max(1, max_rounds)):
        last = rnd == max_rounds - 1
        res = client.chat(msgs, tools=None if last else specs, **chat_kwargs)
        calls = list(getattr(res, "tool_calls", None) or [])
        if not calls and not last:
            calls = parse_inline_calls(res.text, names)
        if not calls and not last and rnd == 0 and _PROMISE.search(res.text or ""):  # uma segunda chance, só uma
            retry = msgs + [{"role": "assistant", "content": strip_inline(res.text)}, {"role": "user", "content": _NUDGE}]
            res = client.chat(retry, tools=specs, **chat_kwargs)
            calls = list(getattr(res, "tool_calls", None) or []) or parse_inline_calls(res.text, names)
        if not calls:
            res.text = strip_inline(res.text)
            return res, used
        msgs.append({"role": "assistant", "content": strip_inline(res.text) or "",
                     "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for c in calls]})
        for c in calls:
            try:
                args = json.loads(c["arguments"] or "{}") if isinstance(c["arguments"], str) else dict(c["arguments"] or {})
            except json.JSONDecodeError:
                args = {}
            if name_map:  # nuvem: tokens → nomes reais antes de agir no mundo
                args = _map_strings(args, lambda t: _restore(t, name_map))
            out = registry.run(c["name"], args, ctx) if c["name"] in names else None
            text = out.text if out is not None else f"ferramenta indisponível: {c['name']}"
            if name_map:  # e o que volta para a nuvem sai sem os nomes reais
                text = _pseudo(text, name_map)
            used.append({"name": c["name"], "ok": bool(out and out.ok), "summary": (out.summary if out else "indisponível")})
            if on_call is not None:
                on_call(c["name"], args, out)
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": text[:8000]})
    assert res is not None
    res.text = strip_inline(res.text)
    return res, used


def _restore(text: str, name_map: dict[str, str]) -> str:
    for token, real in name_map.items():
        text = text.replace(token, real)
    return text


def _pseudo(text: str, name_map: dict[str, str]) -> str:
    for token, real in sorted(name_map.items(), key=lambda kv: -len(kv[1])):
        if real:
            text = re.sub(rf"\b{re.escape(real)}\b", token, text)
    return text
