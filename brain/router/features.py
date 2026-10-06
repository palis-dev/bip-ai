"""Features do roteador local/nuvem.

Vetor = embedding da fala (o mesmo usado pela memória, então sai de graça)
      ⊕ features escalares baratas sobre a fala e sobre o que a memória encontrou.

Tudo fica em [0, 1] para a regressão logística não precisar de scaler.
"""

from __future__ import annotations

import math
import re

import numpy as np

from brain.memory.store import fold_text

WORLD_KEYWORDS = [
    "noticia", "noticias", "hoje", "ontem", "amanha", "agora", "atual", "atualmente", "ultimo", "ultima",
    "recente", "preco", "cotacao", "dolar", "bolsa", "clima", "previsao", "temperatura", "jogo", "placar",
    "resultado", "campeonato", "lancamento", "lancou", "saiu", "quando sai", "horario", "aberto", "fechado",
    "2025", "2026", "2027", "eleicao", "presidente", "governo",
]
HARD_KEYWORDS = [
    "explique", "explica", "detalhe", "detalhes", "demonstre", "prove", "codigo", "funcao", "algoritmo",
    "equacao", "integral", "derivada", "probabilidade", "estatistica", "diagnostico", "sintoma", "remedio",
    "juridico", "lei", "artigo", "contrato", "imposto", "compare", "comparacao", "analise", "estrategia",
    "planeje", "plano", "passo a passo", "resolva", "calcule", "quanto e", "prova", "teorema", "arquitetura",
    "python", "javascript", "sql", "regex", "traduza", "resuma", "escreva", "redija", "poema", "historia",
]
PERSONAL_KEYWORDS = [
    "meu", "minha", "meus", "minhas", "eu", "a gente", "nos", "lembra", "lembre", "voce sabe", "quem e",
    "gosto", "prefiro", "pai", "mae", "noiva", "familia", "casa", "aniversario", "nome", "sou", "estou",
    "trabalho", "rotina", "amigo", "amiga", "ontem eu", "hoje eu",
]
CODE_RE = re.compile(r"```|\bdef\b|\bclass\b|=>|;\s*$|\{.*\}|\bimport\b", re.MULTILINE)
MATH_RE = re.compile(r"\d\s*[\+\-\*/\^x×]\s*\d|\b\d+%|\bsqrt\b|\braiz\b")

SCALAR_NAMES = [
    "len", "question", "digits", "world_kw", "hard_kw", "personal_kw", "mem_top", "mem_hits",
    "entity", "code", "math", "sentences", "imperative",
]


def _count_kw(folded: str, kws: list[str]) -> int:
    return sum(1 for k in kws if re.search(rf"\b{re.escape(k)}\b", folded))


def scalar_features(text: str, *, mem_top: float = 0.0, mem_hits: int = 0, entities: int = 0) -> np.ndarray:
    folded = fold_text(text)
    words = folded.split()
    n_words = len(words)
    sentences = max(1, len(re.findall(r"[.!?]+", text)) or 1)
    first = words[0] if words else ""
    imperative = 1.0 if first in {"explique", "explica", "escreva", "escreve", "faca", "faz", "crie", "cria", "resuma", "resume", "traduza", "traduz", "calcule", "calcula", "liste", "lista", "compare", "compara", "me"} else 0.0
    feats = [
        min(1.0, math.log1p(n_words) / math.log1p(120)),
        1.0 if "?" in text else 0.0,
        min(1.0, sum(c.isdigit() for c in text) / 8.0),
        min(1.0, _count_kw(folded, WORLD_KEYWORDS) / 2.0),
        min(1.0, _count_kw(folded, HARD_KEYWORDS) / 2.0),
        min(1.0, _count_kw(folded, PERSONAL_KEYWORDS) / 3.0),
        float(max(0.0, min(1.0, mem_top))),
        min(1.0, mem_hits / 6.0),
        1.0 if entities > 0 else 0.0,
        1.0 if CODE_RE.search(text) else 0.0,
        1.0 if MATH_RE.search(folded) else 0.0,
        min(1.0, sentences / 5.0),
        imperative,
    ]
    return np.asarray(feats, dtype=np.float32)


def feature_vector(embedding: np.ndarray, scalars: np.ndarray, scalar_weight: float = 2.0) -> np.ndarray:
    """Concatena embedding (norma 1) com escalares reforçados (senão o embedding domina)."""
    return np.concatenate([np.asarray(embedding, dtype=np.float32), scalars * scalar_weight])
