"""Guardrail de privacidade: o que pode sair de casa quando a nuvem é consultada.

Regras:
  1. Fatos marcados como "privada" nunca saem.
  2. Só vão os fatos relevantes para a pergunta (os recuperados), nunca a memória inteira.
  3. Nomes de pessoas viram papéis ([NOIVA], [PAI]) e o dono vira [DONO]; a resposta da nuvem
     volta com os nomes restaurados antes de o robô falar.
  4. Dados óbvios de documento/contato (CPF, telefone, e-mail, cartão) são mascarados.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from brain.memory.models import Entity, RetrievedFact
from brain.memory.store import fold_text

_PII_PATTERNS = [
    (re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "[CPF]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[CARTAO]"),
    (re.compile(r"\(?\b\d{2}\)?\s?9?\d{4}-?\d{4}\b"), "[TELEFONE]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[EMAIL]"),
]


def scrub_pii(text: str) -> str:
    for pat, repl in _PII_PATTERNS:
        text = pat.sub(repl, text)
    return text


@dataclass
class CloudContext:
    user_text: str
    memory_lines: list[str] = field(default_factory=list)
    name_map: dict[str, str] = field(default_factory=dict)  # token -> nome real
    dropped_private: int = 0

    def memory_block(self) -> str:
        return "\n".join(f"- {line}" for line in self.memory_lines)


def _role_token(entity: Entity, used: set[str]) -> str:
    base = fold_text(entity.relation or "pessoa").upper().replace(" ", "_").replace("/", "_")
    base = re.sub(r"[^A-Z_]", "", base) or "PESSOA"
    token = f"[{base}]"
    n = 2
    while token in used:
        token = f"[{base}{n}]"
        n += 1
    used.add(token)
    return token


_MARKS = "\u0300-\u036f"  # acentos soltos (texto decomposto em NFD)


def _replace_names(text: str, names: list[tuple[str, str]]) -> str:
    """names: [(nome_real, token)] — substitui com fronteira de palavra, ignorando caixa e acento ("Antonio" casa com
    "Antônio"). Nome de até 2 letras (Zé, Dé) continua exigindo a grafia exata: "de"/"do" não podem virar pessoa."""
    text = unicodedata.normalize("NFD", text)
    for real, token in sorted(names, key=lambda p: -len(p[0])):
        if len(real) < 2:
            continue
        base = fold_text(real)
        if len(base) >= 3:
            body = "".join(re.escape(c) + (f"[{_MARKS}]*" if c.isalpha() else "") for c in base)
        else:
            body = re.escape(unicodedata.normalize("NFD", real))
        text = re.compile(rf"(?<![\w{_MARKS}]){body}(?![\w{_MARKS}])", re.IGNORECASE).sub(token, text)
    return unicodedata.normalize("NFC", text)


def anonymize(text: str, names: list[str], token: str = "[PESSOA]") -> str:
    """Um texto solto (a pergunta feita a uma câmera, o objeto procurado) pronto para sair de casa: todo nome conhecido vira
    `token` e CPF, telefone, e-mail e cartão são mascarados. Sem mapa de volta: a resposta não traz nomes."""
    return scrub_pii(_replace_names(text or "", [(n, token) for n in names if n]))


def minimize_for_cloud(
    user_text: str,
    facts: list[RetrievedFact],
    entities: list[Entity],
    owner_name: str,
    *,
    pseudonymize: bool = True,
    max_facts: int = 8,
) -> CloudContext:
    ctx = CloudContext(user_text=user_text)
    names: list[tuple[str, str]] = []
    if pseudonymize:
        used: set[str] = set()
        names.append((owner_name, "[DONO]"))
        used.add("[DONO]")
        for e in entities:
            token = _role_token(e, used)
            names.append((e.name, token))
            names.extend((a, token) for a in e.aliases)
        ctx.name_map = {}
        for real, token in names:
            ctx.name_map.setdefault(token, real)

    kept = 0
    for rf in facts:
        if rf.fact.sensitivity == "privada":
            ctx.dropped_private += 1
            continue
        if kept >= max_facts:
            break
        line = rf.fact.text
        if rf.entity and pseudonymize:
            line = f"{_replace_names(rf.entity.name, names)} ({rf.entity.relation or 'pessoa'}): {line}"
        elif rf.entity:
            line = f"{rf.entity.label}: {line}"
        line = scrub_pii(_replace_names(line, names) if pseudonymize else line)
        ctx.memory_lines.append(line)
        kept += 1

    ctx.user_text = scrub_pii(_replace_names(user_text, names) if pseudonymize else user_text)
    return ctx


def restore_names(text: str, name_map: dict[str, str]) -> str:
    for token, real in name_map.items():
        text = text.replace(token, real)
    return text


def public_search_query(query: str, names: list[str]) -> str | None:
    """Só permite termos públicos: nunca envia memória, nomes conhecidos ou dados pessoais à busca."""
    if not isinstance(query, str) or any(ord(c) < 32 for c in query):
        return None
    query = " ".join(query.split())
    if not 3 <= len(query) <= 160 or scrub_pii(query) != query:
        return None
    folded = fold_text(query)
    if re.search(r"\b(meu|minha|meus|minhas|nosso|nossa|pai|mae|filho|filha|familia|senha|segredo|token|cpf|rg|cartao|telefone|email|endereco)\b", folded):
        return None
    if "://" in query or "www." in folded or "@" in query:
        return None
    for name in names:
        name = fold_text(name.strip())
        if len(name) >= 2 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", folded):
            return None
    return query
