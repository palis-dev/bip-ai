"""Guardrail de segurança (opcional): filtra entrada e saída.

Para um robô que convive com a família, o mínimo é bloquear conteúdo claramente impróprio.
Opções, da mais leve para a mais completa:
  NoopSafety        -> desligado
  KeywordSafety     -> lista de termos, custo zero
  Qwen3GuardSafety  -> modelo Qwen3Guard-Gen-0.6B servido pelo runtime local (~0,7 GB em Q8)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from brain.llm.client import ChatClient
from brain.memory.store import fold_text


@dataclass
class SafetyVerdict:
    safe: bool
    label: str = "Safe"
    categories: list[str] | None = None
    reason: str = ""


class SafetyGuard(Protocol):
    def check_input(self, text: str) -> SafetyVerdict: ...
    def check_output(self, prompt: str, response: str) -> SafetyVerdict: ...


class NoopSafety:
    def check_input(self, text: str) -> SafetyVerdict:
        return SafetyVerdict(safe=True)

    def check_output(self, prompt: str, response: str) -> SafetyVerdict:
        return SafetyVerdict(safe=True)


class KeywordSafety:
    """Bloqueio simples por termos (edite a lista para a sua casa)."""

    def __init__(self, blocked: list[str] | None = None) -> None:
        self.blocked = [fold_text(b) for b in (blocked or [])]

    def _check(self, text: str) -> SafetyVerdict:
        folded = fold_text(text)
        for term in self.blocked:
            if term and re.search(rf"\b{re.escape(term)}\b", folded):
                return SafetyVerdict(safe=False, label="Unsafe", categories=["keyword"], reason=term)
        return SafetyVerdict(safe=True)

    def check_input(self, text: str) -> SafetyVerdict:
        return self._check(text)

    def check_output(self, prompt: str, response: str) -> SafetyVerdict:
        return self._check(response)


class Qwen3GuardSafety:
    """Usa o Qwen3Guard-Gen (0.6B) via chat. Ele responde algo como:
        Safety: Unsafe
        Categories: Violent
    Trate "Controversial" como seguro ou não conforme `strict`.
    """

    _label_re = re.compile(r"Safety:\s*(Safe|Unsafe|Controversial)", re.IGNORECASE)
    _cat_re = re.compile(r"Categor(?:y|ies):\s*(.+)", re.IGNORECASE)

    def __init__(self, llm: ChatClient, strict: bool = False) -> None:
        self.llm = llm
        self.strict = strict

    def _parse(self, text: str) -> SafetyVerdict:
        m = self._label_re.search(text)
        label = m.group(1).capitalize() if m else "Safe"
        cats = None
        c = self._cat_re.search(text)
        if c:
            cats = [x.strip() for x in re.split(r"[,/]", c.group(1)) if x.strip()]
        safe = label == "Safe" or (label == "Controversial" and not self.strict)
        return SafetyVerdict(safe=safe, label=label, categories=cats, reason=text.strip()[:200])

    def check_input(self, text: str) -> SafetyVerdict:
        res = self.llm.chat([{"role": "user", "content": text}], max_tokens=40, temperature=0.0)
        return self._parse(res.text)

    def check_output(self, prompt: str, response: str) -> SafetyVerdict:
        res = self.llm.chat(
            [{"role": "user", "content": prompt}, {"role": "assistant", "content": response}],
            max_tokens=40, temperature=0.0,
        )
        return self._parse(res.text)
