"""Índice vetorial local.

Dois backends atrás da mesma interface:
  SqliteVecIndex  tabelas vec0 do sqlite-vec no MESMO arquivo da memória (uma coleção por tabela),
                  métrica cosseno, busca k-NN no SQLite. É o padrão quando a extensão carrega.
  NumpyIndex      matriz em memória por coleção (força bruta). Fallback automático e usado nos testes.

Os embeddings continuam gravados como BLOB nas tabelas de origem (fonte da verdade); o índice é
reconstruível a qualquer momento (`rebuild`).
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Iterable, Protocol

import numpy as np


class VectorIndex(Protocol):
    name: str
    dim: int

    def upsert(self, collection: str, item_id: int, vec: np.ndarray) -> None: ...
    def delete(self, collection: str, item_id: int) -> None: ...
    def search(self, collection: str, query: np.ndarray, k: int) -> list[tuple[int, float]]: ...
    def rebuild(self, collection: str, items: Iterable[tuple[int, np.ndarray]]) -> int: ...
    def count(self, collection: str) -> int: ...


def _norm(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v)) or 1.0
    return v / n


class NumpyIndex:
    name = "numpy"

    def __init__(self, dim: int) -> None:
        self.dim = dim
        self._ids: dict[str, list[int]] = {}
        self._vecs: dict[str, list[np.ndarray]] = {}
        self._mat: dict[str, np.ndarray | None] = {}

    def _invalidate(self, c: str) -> None:
        self._mat[c] = None

    def upsert(self, collection: str, item_id: int, vec: np.ndarray) -> None:
        ids = self._ids.setdefault(collection, [])
        vecs = self._vecs.setdefault(collection, [])
        v = _norm(vec)
        if item_id in ids:
            vecs[ids.index(item_id)] = v
        else:
            ids.append(item_id)
            vecs.append(v)
        self._invalidate(collection)

    def delete(self, collection: str, item_id: int) -> None:
        ids = self._ids.get(collection, [])
        if item_id in ids:
            i = ids.index(item_id)
            del ids[i]
            del self._vecs[collection][i]
            self._invalidate(collection)

    def search(self, collection: str, query: np.ndarray, k: int) -> list[tuple[int, float]]:
        ids = self._ids.get(collection, [])
        if not ids:
            return []
        mat = self._mat.get(collection)
        if mat is None:
            mat = self._mat[collection] = np.stack(self._vecs[collection])
        q = _norm(query)
        if mat.shape[1] != q.shape[0]:
            return []
        sims = mat @ q
        order = np.argsort(-sims)[:k]
        return [(ids[i], float(sims[i])) for i in order]

    def rebuild(self, collection: str, items: Iterable[tuple[int, np.ndarray]]) -> int:
        self._ids[collection] = []
        self._vecs[collection] = []
        for item_id, vec in items:
            self._ids[collection].append(item_id)
            self._vecs[collection].append(_norm(vec))
        self._invalidate(collection)
        return len(self._ids[collection])

    def count(self, collection: str) -> int:
        return len(self._ids.get(collection, []))


class SqliteVecIndex:
    name = "sqlite-vec"

    def __init__(self, conn: sqlite3.Connection, dim: int) -> None:
        self.conn = conn
        self.dim = dim
        self._ready: set[str] = set()

    @staticmethod
    def load_extension(conn: sqlite3.Connection) -> str:
        """Carrega o sqlite-vec na conexão. Lança se não der (sem pacote, sem suporte a extensão)."""
        import sqlite_vec  # noqa: PLC0415

        conn.enable_load_extension(True)
        try:
            sqlite_vec.load(conn)
        finally:
            conn.enable_load_extension(False)
        return str(conn.execute("select vec_version()").fetchone()[0])

    def _table(self, collection: str) -> str:
        if collection not in self._ready:
            self.conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_{collection} USING vec0(id INTEGER PRIMARY KEY, embedding float[{self.dim}] distance_metric=cosine)"
            )
            self._ready.add(collection)
        return f"vec_{collection}"

    def upsert(self, collection: str, item_id: int, vec: np.ndarray) -> None:
        t = self._table(collection)
        blob = _norm(vec).tobytes()
        with self.conn:
            self.conn.execute(f"DELETE FROM {t} WHERE id = ?", (item_id,))
            self.conn.execute(f"INSERT INTO {t}(id, embedding) VALUES (?, ?)", (item_id, blob))

    def delete(self, collection: str, item_id: int) -> None:
        t = self._table(collection)
        with self.conn:
            self.conn.execute(f"DELETE FROM {t} WHERE id = ?", (item_id,))

    def search(self, collection: str, query: np.ndarray, k: int) -> list[tuple[int, float]]:
        t = self._table(collection)
        q = _norm(query)
        if q.shape[0] != self.dim or k <= 0:
            return []
        rows = self.conn.execute(
            f"SELECT id, distance FROM {t} WHERE embedding MATCH ? AND k = ? ORDER BY distance", (q.tobytes(), int(k))
        ).fetchall()
        return [(int(r[0]), 1.0 - float(r[1])) for r in rows]  # cosseno: sim = 1 - distância

    def rebuild(self, collection: str, items: Iterable[tuple[int, np.ndarray]]) -> int:
        t = self._table(collection)
        n = 0
        with self.conn:
            self.conn.execute(f"DELETE FROM {t}")
            for item_id, vec in items:
                self.conn.execute(f"INSERT INTO {t}(id, embedding) VALUES (?, ?)", (item_id, _norm(vec).tobytes()))
                n += 1
        return n

    def count(self, collection: str) -> int:
        t = self._table(collection)
        return int(self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])

    def drop_all(self) -> None:
        names = [r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'vec\\_%' ESCAPE '\\'")]
        with self.conn:
            for n in names:
                self.conn.execute(f"DROP TABLE IF EXISTS {n}")
        self._ready.clear()


def build_vector_index(conn: sqlite3.Connection, dim: int, backend: str = "auto") -> tuple[VectorIndex, str]:
    """backend: auto | sqlite_vec | numpy. Em 'auto' tenta o sqlite-vec e cai no numpy."""
    if backend in ("auto", "sqlite_vec"):
        try:
            version = SqliteVecIndex.load_extension(conn)
            return SqliteVecIndex(conn, dim), f"vetores: sqlite-vec {version} (dim {dim})"
        except Exception as exc:  # noqa: BLE001
            if backend == "sqlite_vec":
                raise
            reason = str(exc).splitlines()[0][:80]
            return NumpyIndex(dim), f"vetores: numpy em memória (sqlite-vec indisponível: {reason})"
    return NumpyIndex(dim), f"vetores: numpy em memória (dim {dim})"
