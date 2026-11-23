"""Reindexar a memória: recalcular TODOS os vetores com o embedder de agora.

Precisa quando o embedder muda (ex.: o EmbeddingGemma do Ollama → `ROBO_EMBED_BACKEND=openai`). Vetores de dois modelos não se
comparam: se ficarem misturados no mesmo índice, a busca por sentido devolve lixo sem avisar (os dois têm 256 dimensões, então
nada quebra). Por isso o banco guarda o nome do embedder (`meta.embed_model`) e, enquanto ele não bate com o configurado, a busca
por sentido fica desligada (`embed_mismatch`) e o Bip avisa.

    python -m brain.memory.reindex --dry-run     # só conta o que seria recalculado
    python -m brain.memory.reindex               # copia o banco, recalcula tudo e remonta o índice
    python -m brain.router.train                 # depois: o roteador local/nuvem foi treinado com o embedder antigo

Rode com o Bip PARADO (o banco é dele). Recalcula os fatos, as histórias e as falas das pessoas — os mesmos textos, do mesmo
jeito que foram gravados — e não toca em rostos nem vozes (que são de outros modelos). A cópia de segurança fica em
`<pasta da memória>/backup/`.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Callable

import numpy as np

LEGACY_EMBEDDER = "embeddinggemma"  # bancos de antes de o nome ser guardado foram escritos com ele


def stored_embedder(store) -> str | None:
    """O embedder com que os vetores do banco foram escritos (None = banco sem vetor nenhum)."""
    name = store.get_meta("embed_model")
    if name:
        return name
    has = store.conn.execute("SELECT 1 FROM facts WHERE embedding IS NOT NULL LIMIT 1").fetchone() or \
        store.conn.execute("SELECT 1 FROM episodes WHERE embedding IS NOT NULL LIMIT 1").fetchone()
    return LEGACY_EMBEDDER if has else None


def embed_mismatch(store, embedder) -> str | None:
    """Aviso (ou None) quando os vetores do banco são de outro embedder. Sem vetores ainda, anota o de agora e segue."""
    stored = stored_embedder(store)
    if stored is None:
        store.set_meta("embed_model", embedder.name)
        return None
    if stored == embedder.name:
        if not store.get_meta("embed_model"):
            store.set_meta("embed_model", stored)
        return None
    return (f"a memória foi indexada com “{stored}”, mas o embedder agora é “{embedder.name}”: a busca por sentido fica desligada "
            f"até reindexar (pare o Bip e rode: python -m brain.memory.reindex)")


def backup(db_path: str | Path) -> Path:
    """Cópia íntegra do banco (inclui o que ainda está no WAL) em `<pasta>/backup/memoria-AAAAMMDD-HHMMSS.db`."""
    src = Path(db_path).expanduser()
    out = src.parent / "backup" / f"{src.stem}-{time.strftime('%Y%m%d-%H%M%S')}.db"
    out.parent.mkdir(parents=True, exist_ok=True)
    a, b = sqlite3.connect(str(src)), sqlite3.connect(str(out))
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()
    return out


def _blob(vec: np.ndarray) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


# (tabela, consulta dos textos, como montar o texto, tipo de embedding) — os mesmos textos de brain/memory/knowledge.py e da conversa
SOURCES: tuple[tuple[str, str, Callable[[sqlite3.Row], str], str], ...] = (
    ("facts", "SELECT id, text FROM facts WHERE text IS NOT NULL AND text != ''", lambda r: r["text"], "document"),
    ("documents", "SELECT id, title, text FROM documents", lambda r: f"{r['title']}. {r['text']}", "document"),
    ("episodes", "SELECT id, text FROM episodes WHERE role='user' AND embedding IS NOT NULL AND text IS NOT NULL AND text != ''",
     lambda r: r["text"], "query"),
)


def reindex(store, embedder, *, dry_run: bool = False, batch: int = 128, log: Callable[[str], None] = print) -> dict:
    """Recalcula os vetores das três tabelas e remonta o índice. Tudo ou nada: os vetores novos só são gravados depois que
    TODOS foram calculados (uma falha da rede no meio não deixa o banco pela metade). Devolve as contagens."""
    todo: list[tuple[str, list[int], list[str], str]] = []
    counts: dict = {}
    for table, sql, text_of, kind in SOURCES:
        rows = store.conn.execute(sql).fetchall()
        ids, texts = [int(r["id"]) for r in rows], [str(text_of(r)) for r in rows]
        counts[table] = len(ids)
        todo.append((table, ids, texts, kind))
    chars = sum(len(t) for _tb, _i, texts, _k in todo for t in texts)
    counts["chars"] = chars
    log(f"a recalcular: {counts['facts']} fatos, {counts['documents']} histórias, {counts['episodes']} falas (~{chars // 3:,} tokens) com {embedder.name}")
    if dry_run:
        return counts

    computed: list[tuple[str, list[int], np.ndarray]] = []
    for table, ids, texts, kind in todo:
        vecs: list[np.ndarray] = []
        for i in range(0, len(texts), batch):
            vecs.append(embedder.embed(texts[i:i + batch], kind=kind))  # type: ignore[arg-type]
        mat = np.concatenate(vecs) if vecs else np.zeros((0, 0), dtype=np.float32)
        if len(mat) != len(ids):
            raise RuntimeError(f"{table}: pedi {len(ids)} vetores e vieram {len(mat)}; nada foi gravado")
        computed.append((table, ids, mat))
    dims = {int(m.shape[1]) for _t, _i, m in computed if len(m)}
    if len(dims) > 1:
        raise RuntimeError(f"o embedder devolveu dimensões diferentes ({sorted(dims)}); nada foi gravado")

    with store.conn:  # uma transação só
        for table, ids, mat in computed:
            store.conn.executemany(f"UPDATE {table} SET embedding=? WHERE id=?", [(_blob(v), i) for i, v in zip(ids, mat)])
        # fala antiga que tinha vetor do embedder anterior e não foi recalculada (texto vazio) fica sem vetor
        store.conn.execute("UPDATE episodes SET embedding=NULL WHERE role='user' AND (text IS NULL OR text='')")
    if dims:
        dim = dims.pop()
        if store.vectors is not None and hasattr(store.vectors, "drop_all"):
            store.vectors.drop_all()
        store.vectors = None
        store._open_vectors(dim)  # noqa: SLF001 - recria o índice na dimensão nova e o remonta a partir das tabelas
        counts["index"] = store.rebuild_vectors()
        counts["dim"] = dim
    store.set_meta("embed_model", embedder.name)
    log(f"pronto: índice remontado ({counts.get('index')}), embedder anotado: {embedder.name}")
    return counts


def main(argv: list[str] | None = None) -> int:
    import argparse
    import socket

    from brain.config import load_settings
    from brain.llm.embedder import build_embedder
    from brain.memory.store import MemoryStore

    ap = argparse.ArgumentParser(prog="python -m brain.memory.reindex", description="recalcula os vetores da memória com o embedder configurado")
    ap.add_argument("--dry-run", action="store_true", help="só conta; não chama o embedder nem grava")
    ap.add_argument("--sem-copia", action="store_true", help="não faz a cópia de segurança do banco")
    ap.add_argument("--mesmo-rodando", action="store_true", help="não confere se o Bip está de pé (por sua conta)")
    args = ap.parse_args(argv)
    s = load_settings()
    if not args.dry_run and not args.mesmo_rodando:
        with socket.socket() as sock:
            sock.settimeout(0.5)
            if sock.connect_ex(("127.0.0.1", int(s.web_port))) == 0:
                print(f"o Bip parece estar rodando (porta {s.web_port}). Pare-o antes de reindexar: o banco é dele.")
                return 2
    store = MemoryStore(s.db_path, vector_backend=s.vector_backend)
    try:
        embedder = build_embedder(s)
        print(f"banco: {Path(s.db_path).expanduser()} · vetores de agora: {stored_embedder(store) or 'nenhum'} → {embedder.name}")
        if not args.dry_run and not args.sem_copia:
            print(f"cópia de segurança: {backup(s.db_path)}")
        reindex(store, embedder, dry_run=args.dry_run)
    finally:
        store.close()
    if not args.dry_run:
        print("agora retreine o roteador local/nuvem (ele foi treinado com o embedder antigo): python -m brain.router.train")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
