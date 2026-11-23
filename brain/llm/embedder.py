"""Embeddings para a memória semântica e para o roteador.

Em produção: EmbeddingGemma (308M, ~200 MB quantizado, 100+ idiomas) servido pelo Ollama
ou llama-server via /v1/embeddings. Alternativa: qwen3-embedding:0.6b.

`HashEmbedder` é um embedder determinístico (n-gramas de caracteres com hashing) usado em
testes e no modo --fake: não entende semântica, mas textos parecidos ficam próximos.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Literal, Protocol

import numpy as np
from openai import OpenAI

from brain.config import Settings

Kind = Literal["query", "document"]


class Embedder(Protocol):
    dim: int
    name: str

    def embed(self, texts: list[str], *, kind: Kind = "document") -> np.ndarray: ...


def _normalize_rows(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    if m.ndim == 1:
        m = m[None, :]
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


class OpenAICompatEmbedder:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        dimensions: int | None = None,
        query_prefix: str = "",
        doc_prefix: str = "",
        timeout_s: float = 60.0,
        batch_size: int = 32,
        max_retries: int = 1,
    ) -> None:
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout_s, max_retries=max_retries)
        self.model = model
        self.name = model
        self.dimensions = dimensions
        self.query_prefix = query_prefix
        self.doc_prefix = doc_prefix
        self.batch_size = batch_size
        self._dim: int | None = dimensions

    @property
    def dim(self) -> int:
        if self._dim is None:
            self._dim = int(self.embed(["dimensão"]).shape[1])
        return self._dim

    def embed(self, texts: list[str], *, kind: Kind = "document") -> np.ndarray:
        if not texts:
            return np.zeros((0, self._dim or 0), dtype=np.float32)
        prefix = self.query_prefix if kind == "query" else self.doc_prefix
        inputs = [prefix + t for t in texts]
        out: list[list[float]] = []
        for i in range(0, len(inputs), self.batch_size):
            chunk = inputs[i : i + self.batch_size]
            kwargs = {"model": self.model, "input": chunk}
            if self.dimensions:
                kwargs["dimensions"] = self.dimensions
            resp = self.client.embeddings.create(**kwargs)
            out.extend(d.embedding for d in resp.data)
        m = np.asarray(out, dtype=np.float32)
        if self.dimensions and m.shape[1] > self.dimensions:
            m = m[:, : self.dimensions]  # truncamento Matryoshka
        m = _normalize_rows(m)
        self._dim = int(m.shape[1])
        return m


_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


class HashEmbedder:
    """Embedding por hashing de n-gramas (determinístico, sem rede). Só para testes/demo."""

    def __init__(self, dim: int = 256) -> None:
        self.dim = dim
        self.name = f"hash-{dim}"

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        folded = _fold(text)
        feats: list[str] = []
        words = _TOKEN_RE.findall(folded)
        feats.extend("w:" + w for w in words)
        padded = " " + " ".join(words) + " "
        for n in (3, 4):
            feats.extend("c:" + padded[i : i + n] for i in range(max(0, len(padded) - n + 1)))
        for f in feats:
            h = hashlib.blake2b(f.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(h[:4], "little") % self.dim
            sign = 1.0 if h[4] & 1 else -1.0
            v[idx] += sign
        return v

    def embed(self, texts: list[str], *, kind: Kind = "document") -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return _normalize_rows(np.stack([self._vec(t) for t in texts]))


def build_embedder(s: Settings) -> OpenAICompatEmbedder:
    if getattr(s, "embed_backend", "local") == "openai":
        # embeddings pela OpenAI: nenhum modelo no computador. Sem os prefixos do EmbeddingGemma, e com prazo curto — isto roda
        # a cada fala, antes da resposta
        if not s.openai_api_key:
            raise RuntimeError("ROBO_EMBED_BACKEND=openai precisa da OPENAI_API_KEY")
        if not str(s.embed_model).startswith("text-embedding"):
            raise RuntimeError(f"ROBO_EMBED_BACKEND=openai com ROBO_EMBED_MODEL={s.embed_model}: use text-embedding-3-small (ou -large)")
        return OpenAICompatEmbedder(base_url=s.cloud_base_url, api_key=s.openai_api_key, model=s.embed_model,  # type: ignore[arg-type]
                                    dimensions=s.embed_dimensions, timeout_s=6.0, batch_size=128, max_retries=0)
    if getattr(s, "local_backend", "") == "vllm":
        raise RuntimeError("o servidor vLLM do cérebro local não calcula embeddings: defina ROBO_EMBED_BACKEND=openai e "
                           "ROBO_EMBED_MODEL=text-embedding-3-small (e reindexe: python -m brain.memory.reindex)")
    return OpenAICompatEmbedder(
        base_url=s.local_base_url,
        api_key=s.local_api_key,
        model=s.embed_model,
        dimensions=s.embed_dimensions,
        query_prefix=s.embed_query_prefix,
        doc_prefix=s.embed_doc_prefix,
        timeout_s=s.local_timeout_s,
    )
