"""Persistência da memória em um único arquivo SQLite (grafo + fatos + documentos + vetores).

- Busca lexical: FTS5 (tokenizer unicode61 sem diacríticos -> "mae" acha "mãe") em fatos e documentos.
- Busca vetorial: sqlite-vec (tabelas vec0 no mesmo arquivo) com fallback para numpy (memory/vector.py).
  Os embeddings ficam como BLOB nas tabelas de origem; o índice é reconstruível.
- Migração: bancos antigos ganham as colunas/tabelas novas automaticamente ao abrir.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

from .models import SYMMETRIC, Document, Entity, Episode, Fact, Relation
from .vector import VectorIndex, build_vector_index

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    relation TEXT,
    aliases TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'person',
    gender TEXT,
    attributes TEXT NOT NULL DEFAULT '{}',
    is_owner INTEGER NOT NULL DEFAULT 0,
    placeholder INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_entities_lname ON entities(lower(name));

CREATE TABLE IF NOT EXISTS relations (
    id INTEGER PRIMARY KEY,
    src_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    dst_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    label TEXT,
    attributes TEXT NOT NULL DEFAULT '{}',
    confidence REAL NOT NULL DEFAULT 0.8,
    created_at TEXT NOT NULL,
    source_episode_ids TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_relations_src ON relations(src_id, type);
CREATE INDEX IF NOT EXISTS idx_relations_dst ON relations(dst_id, type);

CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 1,
    consolidated INTEGER NOT NULL DEFAULT 0,
    embedding BLOB,
    speaker_id INTEGER REFERENCES entities(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_episodes_session ON episodes(session_id, id);
CREATE INDEX IF NOT EXISTS idx_episodes_consolidated ON episodes(consolidated);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY,
    layer TEXT NOT NULL,
    entity_id INTEGER REFERENCES entities(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'fato',
    text TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 3,
    confidence REAL NOT NULL DEFAULT 0.8,
    sensitivity TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'ativa',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_accessed_at TEXT,
    access_count INTEGER NOT NULL DEFAULT 0,
    source_episode_ids TEXT NOT NULL DEFAULT '[]',
    embedding BLOB,
    predicate TEXT,
    value TEXT
);
CREATE INDEX IF NOT EXISTS idx_facts_layer ON facts(layer, status);
CREATE INDEX IF NOT EXISTS idx_facts_entity ON facts(entity_id, status);
CREATE INDEX IF NOT EXISTS idx_facts_predicate ON facts(entity_id, predicate, status);

CREATE TABLE IF NOT EXISTS fact_mentions (
    fact_id INTEGER NOT NULL REFERENCES facts(id) ON DELETE CASCADE,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    PRIMARY KEY (fact_id, entity_id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
    text, content='facts', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
    INSERT INTO facts_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE OF text ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO facts_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'historia',
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    "when" TEXT,
    importance INTEGER NOT NULL DEFAULT 3,
    status TEXT NOT NULL DEFAULT 'ativa',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    source_episode_ids TEXT NOT NULL DEFAULT '[]',
    embedding BLOB
);
CREATE TABLE IF NOT EXISTS document_entities (
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    PRIMARY KEY (document_id, entity_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    title, text, content='documents', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS documents_ai AFTER INSERT ON documents BEGIN
    INSERT INTO documents_fts(rowid, title, text) VALUES (new.id, new.title, new.text);
END;
CREATE TRIGGER IF NOT EXISTS documents_ad AFTER DELETE ON documents BEGIN
    INSERT INTO documents_fts(documents_fts, rowid, title, text) VALUES ('delete', old.id, old.title, old.text);
END;
CREATE TRIGGER IF NOT EXISTS documents_au AFTER UPDATE OF title, text ON documents BEGIN
    INSERT INTO documents_fts(documents_fts, rowid, title, text) VALUES ('delete', old.id, old.title, old.text);
    INSERT INTO documents_fts(rowid, title, text) VALUES (new.id, new.title, new.text);
END;

CREATE TABLE IF NOT EXISTS faces (
    id INTEGER PRIMARY KEY,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_faces_entity ON faces(entity_id);

CREATE TABLE IF NOT EXISTS voices (
    id INTEGER PRIMARY KEY,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL,
    engine TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'apresentacao',
    duration_s REAL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_voices_entity ON voices(entity_id);

CREATE TABLE IF NOT EXISTS turn_log (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    session_id TEXT NOT NULL,
    user_text TEXT NOT NULL,
    route TEXT NOT NULL,
    probs TEXT NOT NULL DEFAULT '{}',
    model TEXT,
    latency_s REAL,
    escalated INTEGER NOT NULL DEFAULT 0,
    feedback TEXT,
    label TEXT,
    emotion TEXT,
    user_len INTEGER,
    reply_len INTEGER,
    speaker_id INTEGER,
    source TEXT
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# colunas adicionadas depois da primeira versão (migração de bancos existentes)
_MIGRATIONS: dict[str, dict[str, str]] = {
    "entities": {
        "type": "TEXT NOT NULL DEFAULT 'person'", "gender": "TEXT", "attributes": "TEXT NOT NULL DEFAULT '{}'",
        "is_owner": "INTEGER NOT NULL DEFAULT 0", "placeholder": "INTEGER NOT NULL DEFAULT 0",
    },
    "facts": {"predicate": "TEXT", "value": "TEXT"},
    "episodes": {"speaker_id": "INTEGER REFERENCES entities(id) ON DELETE SET NULL"},
    # a auto-evolução lê o log dos turnos: emoção expressa, tamanho da fala e da resposta, quem falou, por onde veio
    "turn_log": {"emotion": "TEXT", "user_len": "INTEGER", "reply_len": "INTEGER", "speaker_id": "INTEGER", "source": "TEXT"},
}

_STOPWORDS = {
    "a", "o", "e", "de", "da", "do", "das", "dos", "em", "um", "uma", "que", "com", "para",
    "por", "se", "na", "no", "nas", "nos", "ao", "as", "os", "me", "eu", "te", "tu", "ele",
    "ela", "nao", "sim", "mas", "ou", "ja", "mais", "muito", "como", "qual", "quais", "voce",
    "isso", "esse", "essa", "este", "esta", "foi", "ser", "ter", "tem", "sao", "pra", "pro",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _parse(dt: str | None) -> datetime | None:
    return datetime.fromisoformat(dt) if dt else None


def _blob(vec: np.ndarray | None) -> bytes | None:
    if vec is None:
        return None
    return np.asarray(vec, dtype=np.float32).tobytes()


def _unblob(b: bytes | None) -> np.ndarray | None:
    if b is None:
        return None
    return np.frombuffer(b, dtype=np.float32)


def fold_text(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def fts_query(text: str) -> str:
    """Converte texto livre em uma consulta FTS5 segura ("tok1" OR "tok2" ...)."""
    toks = [t for t in re.findall(r"[a-z0-9]+", fold_text(text)) if len(t) >= 3 and t not in _STOPWORDS]
    toks = list(dict.fromkeys(toks))[:16]
    return " OR ".join(f'"{t}"' for t in toks)


class MemoryStore:
    def __init__(self, path: str | Path = ":memory:", vector_backend: str = "auto") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._migrate()
        self.conn.executescript(SCHEMA)
        self.merge_hooks: list[Callable[[int, int], None]] = []  # (keep_id, drop_id): módulos com tabelas próprias por pessoa
        self.vector_backend = vector_backend
        self.vectors: VectorIndex | None = None
        self.vector_info = "vetores: ainda sem embeddings"
        dim = self.get_meta("vec_dim")
        if not dim:  # banco antigo, sem índice: descobre a dimensão pelo primeiro embedding gravado
            row = self.conn.execute("SELECT embedding FROM facts WHERE embedding IS NOT NULL LIMIT 1").fetchone()
            if row is not None:
                dim = str(len(_unblob(row["embedding"])))  # type: ignore[arg-type]
        if dim:
            self._open_vectors(int(dim))

    def close(self) -> None:
        self.conn.close()

    # -------------------------------------------------------------- migração
    def _migrate(self) -> None:
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, cols in _MIGRATIONS.items():
            if table not in tables:
                continue
            have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for col, ddl in cols.items():
                if col not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        # nomes deixaram de ser únicos (duas "Ana" na família são possíveis; desambiguação pelo grafo)
        self.conn.execute("DROP INDEX IF EXISTS idx_entities_name")
        self.conn.commit()

    # --------------------------------------------------------------- vetores
    def _open_vectors(self, dim: int) -> None:
        if self.vectors is not None and self.vectors.dim == dim:
            return
        rebuild = self.vectors is not None or self.get_meta("vec_dim") != str(dim)
        self.vectors, self.vector_info = build_vector_index(self.conn, dim, self.vector_backend)
        self.set_meta("vec_dim", str(dim))
        if rebuild or self.vectors.name == "numpy" or self.vectors.count("facts") == 0:
            self.rebuild_vectors()

    def _ensure_vectors(self, vec: np.ndarray) -> VectorIndex:
        dim = int(np.asarray(vec).reshape(-1).shape[0])
        if self.vectors is None or self.vectors.dim != dim:
            if self.vectors is not None and hasattr(self.vectors, "drop_all"):
                self.vectors.drop_all()  # type: ignore[attr-defined]
                self.vectors = None
            self._open_vectors(dim)
        return self.vectors  # type: ignore[return-value]

    def rebuild_vectors(self) -> dict[str, int]:
        """Reconstrói o índice a partir dos BLOBs das tabelas de origem."""
        assert self.vectors is not None
        out: dict[str, int] = {}
        for coll, sql in (
            ("facts", "SELECT id, embedding FROM facts WHERE status='ativa' AND embedding IS NOT NULL"),
            ("documents", "SELECT id, embedding FROM documents WHERE status='ativa' AND embedding IS NOT NULL"),
            ("episodes", "SELECT id, embedding FROM episodes WHERE embedding IS NOT NULL AND role='user'"),
        ):
            rows = self.conn.execute(sql).fetchall()
            items = [(int(r["id"]), _unblob(r["embedding"])) for r in rows if len(_unblob(r["embedding"])) == self.vectors.dim]  # type: ignore[arg-type]
            out[coll] = self.vectors.rebuild(coll, items)
        return out

    # ------------------------------------------------------------------ meta
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    # -------------------------------------------------------------- entities
    def _row_to_entity(self, r: sqlite3.Row) -> Entity:
        return Entity(
            id=r["id"], name=r["name"], relation=r["relation"], aliases=json.loads(r["aliases"] or "[]"),
            notes=r["notes"] or "", created_at=_parse(r["created_at"]), type=r["type"] or "person",
            gender=r["gender"], attributes=json.loads(r["attributes"] or "{}"), is_owner=bool(r["is_owner"]),
            placeholder=bool(r["placeholder"]),
        )

    def list_entities(self, include_placeholders: bool = True) -> list[Entity]:
        rows = self.conn.execute("SELECT * FROM entities ORDER BY id").fetchall()
        ents = [self._row_to_entity(r) for r in rows]
        return ents if include_placeholders else [e for e in ents if not e.placeholder]

    def get_entity(self, entity_id: int) -> Entity | None:
        r = self.conn.execute("SELECT * FROM entities WHERE id=?", (entity_id,)).fetchone()
        return self._row_to_entity(r) if r else None

    def owner(self) -> Entity | None:
        r = self.conn.execute("SELECT * FROM entities WHERE is_owner=1 ORDER BY id LIMIT 1").fetchone()
        return self._row_to_entity(r) if r else None

    def find_entities(self, name: str) -> list[Entity]:
        """Todas as entidades com esse nome ou apelido (sem acentos, sem caixa)."""
        target = fold_text(name.strip())
        if not target:
            return []
        out = []
        for e in self.list_entities():
            if fold_text(e.name) == target or any(fold_text(a) == target for a in e.aliases):
                out.append(e)
        return out

    def find_entity(self, name: str) -> Entity | None:
        found = self.find_entities(name)
        if not found:
            return None
        # preferência: não-placeholder, com mais fatos
        found.sort(key=lambda e: (e.placeholder, -self.count_facts_for(e.id)))  # type: ignore[arg-type]
        return found[0]

    def find_entity_by_relation(self, relation: str) -> Entity | None:
        target = fold_text(relation)
        for e in self.list_entities():
            if e.relation and fold_text(e.relation) == target:
                return e
        return None

    def count_facts_for(self, entity_id: int) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM facts WHERE entity_id=? AND status='ativa'", (entity_id,)).fetchone()[0]

    def add_entity(self, name: str, *, relation: str | None = None, type: str = "person", gender: str | None = None,
                   aliases: Iterable[str] = (), notes: str = "", attributes: dict | None = None,
                   is_owner: bool = False, placeholder: bool = False) -> Entity:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO entities(name, relation, aliases, notes, created_at, type, gender, attributes, is_owner, placeholder) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (name.strip(), relation, json.dumps(list(aliases), ensure_ascii=False), notes, _iso(_now()), type, gender,
                 json.dumps(attributes or {}, ensure_ascii=False), int(is_owner), int(placeholder)),
            )
        return self.get_entity(cur.lastrowid)  # type: ignore[return-value]

    def upsert_entity(self, name: str, relation: str | None = None, aliases: Iterable[str] = (), notes: str = "",
                      gender: str | None = None) -> Entity:
        """Acha por nome/apelido ou cria. Atualiza relação/gênero se estavam vazios."""
        existing = self.find_entity(name)
        if existing:
            return self.update_entity(existing.id, relation=relation if not existing.relation else None,  # type: ignore[arg-type]
                                      gender=gender if not existing.gender else None, add_aliases=aliases, notes=notes or None)
        return self.add_entity(name, relation=relation, gender=gender, aliases=aliases, notes=notes)

    def update_entity(self, entity_id: int, *, name: str | None = None, relation: str | None = None,
                      gender: str | None = None, type: str | None = None, attributes: dict | None = None,
                      add_aliases: Iterable[str] = (), notes: str | None = None, placeholder: bool | None = None,
                      is_owner: bool | None = None) -> Entity:
        e = self.get_entity(entity_id)
        if e is None:
            raise KeyError(entity_id)
        new_name = name.strip() if name else e.name
        aliases = list(e.aliases)
        if name and fold_text(name) != fold_text(e.name) and not e.placeholder:
            aliases.append(e.name)  # o nome antigo vira apelido
        for a in add_aliases:
            if a and fold_text(a) != fold_text(new_name) and fold_text(a) not in {fold_text(x) for x in aliases}:
                aliases.append(a)
        attrs = dict(e.attributes)
        if attributes:
            attrs.update({k: v for k, v in attributes.items() if v not in (None, "")})
        with self.conn:
            self.conn.execute(
                "UPDATE entities SET name=?, relation=?, gender=?, type=?, attributes=?, aliases=?, notes=?, placeholder=?, is_owner=? WHERE id=?",
                (new_name, relation or e.relation, gender or e.gender, type or e.type, json.dumps(attrs, ensure_ascii=False),
                 json.dumps(aliases, ensure_ascii=False), notes if notes is not None else e.notes,
                 int(e.placeholder if placeholder is None else placeholder), int(e.is_owner if is_owner is None else is_owner), entity_id),
            )
        return self.get_entity(entity_id)  # type: ignore[return-value]

    def delete_entity(self, entity_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM entities WHERE id=?", (entity_id,))

    def merge_entities(self, keep_id: int, drop_id: int) -> Entity:
        """Funde `drop` em `keep`: fatos, menções, documentos, rostos, relações, episódios, apelidos."""
        if keep_id == drop_id:
            return self.get_entity(keep_id)  # type: ignore[return-value]
        keep, drop = self.get_entity(keep_id), self.get_entity(drop_id)
        if keep is None or drop is None:
            raise KeyError((keep_id, drop_id))
        with self.conn:
            self.conn.execute("UPDATE facts SET entity_id=? WHERE entity_id=?", (keep_id, drop_id))
            self.conn.execute("UPDATE OR IGNORE fact_mentions SET entity_id=? WHERE entity_id=?", (keep_id, drop_id))
            self.conn.execute("DELETE FROM fact_mentions WHERE entity_id=?", (drop_id,))
            self.conn.execute("UPDATE OR IGNORE document_entities SET entity_id=? WHERE entity_id=?", (keep_id, drop_id))
            self.conn.execute("DELETE FROM document_entities WHERE entity_id=?", (drop_id,))
            self.conn.execute("UPDATE faces SET entity_id=? WHERE entity_id=?", (keep_id, drop_id))
            self.conn.execute("UPDATE voices SET entity_id=? WHERE entity_id=?", (keep_id, drop_id))
            self.conn.execute("UPDATE episodes SET speaker_id=? WHERE speaker_id=?", (keep_id, drop_id))
            self.conn.execute("UPDATE relations SET src_id=? WHERE src_id=?", (keep_id, drop_id))
            self.conn.execute("UPDATE relations SET dst_id=? WHERE dst_id=?", (keep_id, drop_id))
            self.conn.execute("DELETE FROM relations WHERE src_id=dst_id")
            # relações duplicadas depois da fusão
            self.conn.execute(
                """DELETE FROM relations WHERE id NOT IN (
                       SELECT MIN(id) FROM relations GROUP BY src_id, dst_id, type, COALESCE(label, ''))"""
            )
            for hook in self.merge_hooks:
                hook(keep_id, drop_id)
            self.conn.execute("DELETE FROM entities WHERE id=?", (drop_id,))
        aliases = [a for a in [drop.name, *drop.aliases] if not drop.placeholder or fold_text(a) != fold_text(drop.name)]
        attrs = {**drop.attributes, **keep.attributes}
        return self.update_entity(keep_id, add_aliases=aliases, gender=keep.gender or drop.gender,
                                  relation=keep.relation or drop.relation, attributes=attrs,
                                  placeholder=False if not keep.placeholder or not drop.placeholder else None)

    # ------------------------------------------------------------- relations
    def _row_to_relation(self, r: sqlite3.Row) -> Relation:
        return Relation(id=r["id"], src_id=r["src_id"], dst_id=r["dst_id"], type=r["type"], label=r["label"],
                        attributes=json.loads(r["attributes"] or "{}"), confidence=r["confidence"],
                        created_at=_parse(r["created_at"]), source_episode_ids=json.loads(r["source_episode_ids"] or "[]"))

    def add_relation(self, src_id: int, type: str, dst_id: int, *, label: str | None = None, attributes: dict | None = None,
                     confidence: float = 0.8, source_episode_ids: Iterable[int] = ()) -> Relation:
        """Insere sem duplicar (simétricas são guardadas uma vez, em qualquer ordem)."""
        existing = self.find_relation(src_id, type, dst_id, label=label)
        if existing:
            if attributes:
                merged = {**existing.attributes, **attributes}
                with self.conn:
                    self.conn.execute("UPDATE relations SET attributes=?, confidence=MAX(confidence, ?) WHERE id=?",
                                      (json.dumps(merged, ensure_ascii=False), confidence, existing.id))
            return self.get_relation(existing.id)  # type: ignore[arg-type]
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO relations(src_id, dst_id, type, label, attributes, confidence, created_at, source_episode_ids) VALUES(?,?,?,?,?,?,?,?)",
                (src_id, dst_id, type, label, json.dumps(attributes or {}, ensure_ascii=False), confidence, _iso(_now()),
                 json.dumps(list(source_episode_ids))),
            )
        return self.get_relation(cur.lastrowid)  # type: ignore[return-value]

    def get_relation(self, relation_id: int) -> Relation | None:
        r = self.conn.execute("SELECT * FROM relations WHERE id=?", (relation_id,)).fetchone()
        return self._row_to_relation(r) if r else None

    def find_relation(self, src_id: int, type: str, dst_id: int, label: str | None = None) -> Relation | None:
        if type in SYMMETRIC:
            rows = self.conn.execute(
                "SELECT * FROM relations WHERE type=? AND ((src_id=? AND dst_id=?) OR (src_id=? AND dst_id=?))",
                (type, src_id, dst_id, dst_id, src_id)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM relations WHERE type=? AND src_id=? AND dst_id=?", (type, src_id, dst_id)).fetchall()
        for r in rows:
            rel = self._row_to_relation(r)
            if label is None or rel.label == label:
                return rel
        return None

    def relations_of(self, entity_id: int, type: str | None = None) -> list[Relation]:
        if type:
            rows = self.conn.execute("SELECT * FROM relations WHERE type=? AND (src_id=? OR dst_id=?) ORDER BY id",
                                     (type, entity_id, entity_id)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM relations WHERE src_id=? OR dst_id=? ORDER BY id", (entity_id, entity_id)).fetchall()
        return [self._row_to_relation(r) for r in rows]

    def list_relations(self) -> list[Relation]:
        return [self._row_to_relation(r) for r in self.conn.execute("SELECT * FROM relations ORDER BY id").fetchall()]

    def delete_relation(self, relation_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM relations WHERE id=?", (relation_id,))

    # -------------------------------------------------------------- episodes
    def _row_to_episode(self, r: sqlite3.Row) -> Episode:
        return Episode(id=r["id"], session_id=r["session_id"], ts=_parse(r["ts"]), role=r["role"], text=r["text"],  # type: ignore[arg-type]
                       importance=r["importance"], consolidated=bool(r["consolidated"]), speaker_id=r["speaker_id"])

    def add_episode(self, session_id: str, role: str, text: str, embedding: np.ndarray | None = None,
                    ts: datetime | None = None, importance: int = 1, speaker_id: int | None = None) -> Episode:
        ts = ts or _now()
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO episodes(session_id, ts, role, text, importance, consolidated, embedding, speaker_id) VALUES(?,?,?,?,?,0,?,?)",
                (session_id, _iso(ts), role, text, importance, _blob(embedding), speaker_id),
            )
        if embedding is not None and role == "user":
            self._ensure_vectors(embedding).upsert("episodes", int(cur.lastrowid), embedding)
        return Episode(id=cur.lastrowid, session_id=session_id, ts=ts, role=role, text=text, importance=importance, speaker_id=speaker_id)

    def recent_episodes(self, session_id: str, limit: int) -> list[Episode]:
        rows = self.conn.execute("SELECT * FROM episodes WHERE session_id=? ORDER BY id DESC LIMIT ?", (session_id, limit)).fetchall()
        return [self._row_to_episode(r) for r in reversed(rows)]

    def unconsolidated_episodes(self, limit: int = 60, session_id: str | None = None) -> list[Episode]:
        if session_id:
            rows = self.conn.execute("SELECT * FROM episodes WHERE consolidated=0 AND session_id=? ORDER BY id LIMIT ?", (session_id, limit)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM episodes WHERE consolidated=0 ORDER BY id LIMIT ?", (limit,)).fetchall()
        return [self._row_to_episode(r) for r in rows]

    def mark_consolidated(self, episode_ids: Iterable[int]) -> None:
        ids = list(episode_ids)
        if ids:
            with self.conn:
                self.conn.executemany("UPDATE episodes SET consolidated=1 WHERE id=?", [(i,) for i in ids])

    def get_episodes(self, ids: Iterable[int]) -> list[Episode]:
        ids = list(ids)
        if not ids:
            return []
        q = ",".join("?" for _ in ids)
        rows = self.conn.execute(f"SELECT * FROM episodes WHERE id IN ({q}) ORDER BY id", ids).fetchall()
        return [self._row_to_episode(r) for r in rows]

    def count_episodes(self, session_id: str | None = None) -> int:
        if session_id:
            return self.conn.execute("SELECT COUNT(*) FROM episodes WHERE session_id=?", (session_id,)).fetchone()[0]
        return self.conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]

    def search_episodes_vector(self, query_vec: np.ndarray, top_n: int = 5, exclude_session: str | None = None) -> list[tuple[int, float]]:
        if self.vectors is None:
            return []
        hits = self.vectors.search("episodes", query_vec, top_n * 3)
        if exclude_session and hits:
            sess = {r["id"] for r in self.conn.execute("SELECT id FROM episodes WHERE session_id=?", (exclude_session,))}
            hits = [(i, s) for i, s in hits if i not in sess]
        return hits[:top_n]

    # ----------------------------------------------------------------- facts
    def _row_to_fact(self, r: sqlite3.Row) -> Fact:
        return Fact(
            id=r["id"], layer=r["layer"], text=r["text"], kind=r["kind"], entity_id=r["entity_id"], importance=r["importance"],
            confidence=r["confidence"], sensitivity=r["sensitivity"], status=r["status"], created_at=_parse(r["created_at"]),
            updated_at=_parse(r["updated_at"]), last_accessed_at=_parse(r["last_accessed_at"]), access_count=r["access_count"],
            source_episode_ids=json.loads(r["source_episode_ids"] or "[]"), predicate=r["predicate"], value=r["value"],
        )

    def _attach_mentions(self, facts: list[Fact]) -> list[Fact]:
        ids = [f.id for f in facts if f.id is not None]
        if not ids:
            return facts
        q = ",".join("?" for _ in ids)
        rows = self.conn.execute(f"SELECT fact_id, entity_id FROM fact_mentions WHERE fact_id IN ({q})", ids).fetchall()
        by: dict[int, list[int]] = {}
        for r in rows:
            by.setdefault(int(r["fact_id"]), []).append(int(r["entity_id"]))
        for f in facts:
            f.mentions = by.get(f.id, [])  # type: ignore[arg-type]
        return facts

    def add_fact(self, fact: Fact, embedding: np.ndarray | None) -> Fact:
        now = _now()
        with self.conn:
            cur = self.conn.execute(
                """INSERT INTO facts(layer, entity_id, kind, text, importance, confidence, sensitivity, status,
                                     created_at, updated_at, source_episode_ids, embedding, predicate, value)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (fact.layer, fact.entity_id, fact.kind, fact.text.strip(), int(fact.importance), float(fact.confidence),
                 fact.sensitivity, fact.status, _iso(now), _iso(now), json.dumps(fact.source_episode_ids), _blob(embedding),
                 fact.predicate, fact.value),
            )
            fid = int(cur.lastrowid)
            for eid in dict.fromkeys(fact.mentions):
                if eid != fact.entity_id:
                    self.conn.execute("INSERT OR IGNORE INTO fact_mentions(fact_id, entity_id) VALUES(?,?)", (fid, eid))
        if embedding is not None and fact.status == "ativa":
            self._ensure_vectors(embedding).upsert("facts", fid, embedding)
        fact.id = fid
        fact.created_at = fact.updated_at = now
        return fact

    def get_fact(self, fact_id: int) -> Fact | None:
        r = self.conn.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone()
        return self._attach_mentions([self._row_to_fact(r)])[0] if r else None

    def get_facts(self, ids: Iterable[int]) -> list[Fact]:
        ids = list(ids)
        if not ids:
            return []
        q = ",".join("?" for _ in ids)
        rows = self.conn.execute(f"SELECT * FROM facts WHERE id IN ({q})", ids).fetchall()
        by_id = {r["id"]: self._row_to_fact(r) for r in rows}
        return self._attach_mentions([by_id[i] for i in ids if i in by_id])

    def list_facts(self, layer: str | None = None, entity_id: int | None = None, status: str = "ativa", limit: int = 500,
                   predicate: str | None = None) -> list[Fact]:
        sql = "SELECT * FROM facts WHERE status=?"
        args: list = [status]
        if layer:
            sql += " AND layer=?"
            args.append(layer)
        if entity_id is not None:
            sql += " AND entity_id=?"
            args.append(entity_id)
        if predicate is not None:
            sql += " AND predicate=?"
            args.append(predicate)
        sql += " ORDER BY importance DESC, updated_at DESC LIMIT ?"
        args.append(limit)
        return self._attach_mentions([self._row_to_fact(r) for r in self.conn.execute(sql, args).fetchall()])

    def facts_mentioning(self, entity_id: int, limit: int = 50) -> list[Fact]:
        rows = self.conn.execute(
            """SELECT f.* FROM facts f JOIN fact_mentions m ON m.fact_id=f.id
               WHERE m.entity_id=? AND f.status='ativa' ORDER BY f.importance DESC LIMIT ?""", (entity_id, limit)).fetchall()
        return self._attach_mentions([self._row_to_fact(r) for r in rows])

    def count_facts(self, status: str = "ativa") -> int:
        return self.conn.execute("SELECT COUNT(*) FROM facts WHERE status=?", (status,)).fetchone()[0]

    def supersede_fact(self, old_id: int, new_id: int | None = None) -> None:
        with self.conn:
            self.conn.execute("UPDATE facts SET status='superada', updated_at=? WHERE id=?", (_iso(_now()), old_id))
        if self.vectors is not None:
            self.vectors.delete("facts", old_id)

    def delete_fact(self, fact_id: int) -> bool:
        with self.conn:
            cur = self.conn.execute("DELETE FROM facts WHERE id=?", (fact_id,))
        if self.vectors is not None:
            self.vectors.delete("facts", fact_id)
        return cur.rowcount > 0

    def confirm_fact(self, fact_id: int, source_episode_ids: Iterable[int] = (), confidence_bump: float = 0.05) -> None:
        f = self.get_fact(fact_id)
        if not f:
            return
        sources = list(dict.fromkeys([*f.source_episode_ids, *source_episode_ids]))
        with self.conn:
            self.conn.execute("UPDATE facts SET confidence=MIN(1.0, confidence+?), updated_at=?, source_episode_ids=? WHERE id=?",
                              (confidence_bump, _iso(_now()), json.dumps(sources), fact_id))

    def touch_facts(self, ids: Iterable[int]) -> None:
        ids = list(ids)
        if ids:
            with self.conn:
                self.conn.executemany("UPDATE facts SET last_accessed_at=?, access_count=access_count+1 WHERE id=?",
                                      [(_iso(_now()), i) for i in ids])

    def search_facts_vector(self, query_vec: np.ndarray, top_n: int = 20, layers: Iterable[str] | None = None,
                            entity_id: int | None = None) -> list[tuple[int, float]]:
        if self.vectors is None:
            return []
        hits = self.vectors.search("facts", query_vec, top_n * 4 if (layers is not None or entity_id is not None) else top_n)
        if not hits:
            return []
        if layers is not None or entity_id is not None:
            sql = "SELECT id FROM facts WHERE status='ativa'"
            args: list = []
            if layers is not None:
                layer_list = list(layers)
                sql += f" AND layer IN ({','.join('?' for _ in layer_list)})"
                args.extend(layer_list)
            if entity_id is not None:
                sql += " AND entity_id=?"
                args.append(entity_id)
            allowed = {r["id"] for r in self.conn.execute(sql, args)}
            hits = [(i, s) for i, s in hits if i in allowed]
        return hits[:top_n]

    def search_facts_text(self, query: str, top_n: int = 20) -> list[tuple[int, float]]:
        q = fts_query(query)
        if not q:
            return []
        rows = self.conn.execute(
            """SELECT f.rowid AS id, bm25(facts_fts) AS rank FROM facts_fts f
               JOIN facts ON facts.id = f.rowid
               WHERE facts_fts MATCH ? AND facts.status='ativa'
               ORDER BY rank LIMIT ?""", (q, top_n)).fetchall()
        if not rows:
            return []
        scores = [max(0.0, -float(r["rank"])) for r in rows]
        best = max(scores) or 1.0
        return [(int(r["id"]), s / best) for r, s in zip(rows, scores)]

    # -------------------------------------------------------------- documents
    def _row_to_document(self, r: sqlite3.Row) -> Document:
        return Document(id=r["id"], kind=r["kind"], title=r["title"], text=r["text"], when=r["when"], importance=r["importance"],
                        status=r["status"], created_at=_parse(r["created_at"]), updated_at=_parse(r["updated_at"]),
                        source_episode_ids=json.loads(r["source_episode_ids"] or "[]"))

    def _attach_doc_entities(self, docs: list[Document]) -> list[Document]:
        ids = [d.id for d in docs if d.id is not None]
        if not ids:
            return docs
        q = ",".join("?" for _ in ids)
        rows = self.conn.execute(f"SELECT document_id, entity_id FROM document_entities WHERE document_id IN ({q})", ids).fetchall()
        by: dict[int, list[int]] = {}
        for r in rows:
            by.setdefault(int(r["document_id"]), []).append(int(r["entity_id"]))
        for d in docs:
            d.entity_ids = by.get(d.id, [])  # type: ignore[arg-type]
        return docs

    def add_document(self, doc: Document, embedding: np.ndarray | None) -> Document:
        now = _now()
        with self.conn:
            cur = self.conn.execute(
                """INSERT INTO documents(kind, title, text, "when", importance, status, created_at, updated_at, source_episode_ids, embedding)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (doc.kind, doc.title.strip(), doc.text.strip(), doc.when, int(doc.importance), doc.status, _iso(now), _iso(now),
                 json.dumps(doc.source_episode_ids), _blob(embedding)),
            )
            did = int(cur.lastrowid)
            for eid in dict.fromkeys(doc.entity_ids):
                self.conn.execute("INSERT OR IGNORE INTO document_entities(document_id, entity_id) VALUES(?,?)", (did, eid))
        if embedding is not None:
            self._ensure_vectors(embedding).upsert("documents", did, embedding)
        doc.id = did
        doc.created_at = doc.updated_at = now
        return doc

    def get_document(self, doc_id: int) -> Document | None:
        r = self.conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        return self._attach_doc_entities([self._row_to_document(r)])[0] if r else None

    def get_documents(self, ids: Iterable[int]) -> list[Document]:
        ids = list(ids)
        if not ids:
            return []
        q = ",".join("?" for _ in ids)
        rows = self.conn.execute(f"SELECT * FROM documents WHERE id IN ({q})", ids).fetchall()
        by_id = {r["id"]: self._row_to_document(r) for r in rows}
        return self._attach_doc_entities([by_id[i] for i in ids if i in by_id])

    def list_documents(self, entity_id: int | None = None, kind: str | None = None, limit: int = 50) -> list[Document]:
        if entity_id is not None:
            sql = """SELECT d.* FROM documents d JOIN document_entities de ON de.document_id=d.id
                     WHERE de.entity_id=? AND d.status='ativa'"""
            args: list = [entity_id]
        else:
            sql = "SELECT d.* FROM documents d WHERE d.status='ativa'"
            args = []
        if kind:
            sql += " AND d.kind=?"
            args.append(kind)
        sql += " ORDER BY d.importance DESC, d.updated_at DESC LIMIT ?"
        args.append(limit)
        return self._attach_doc_entities([self._row_to_document(r) for r in self.conn.execute(sql, args).fetchall()])

    def count_documents(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM documents WHERE status='ativa'").fetchone()[0]

    def delete_document(self, doc_id: int) -> bool:
        with self.conn:
            cur = self.conn.execute("DELETE FROM documents WHERE id=?", (doc_id,))
        if self.vectors is not None:
            self.vectors.delete("documents", doc_id)
        return cur.rowcount > 0

    def search_documents_vector(self, query_vec: np.ndarray, top_n: int = 10) -> list[tuple[int, float]]:
        if self.vectors is None:
            return []
        return self.vectors.search("documents", query_vec, top_n)

    def search_documents_text(self, query: str, top_n: int = 10) -> list[tuple[int, float]]:
        q = fts_query(query)
        if not q:
            return []
        rows = self.conn.execute(
            """SELECT d.rowid AS id, bm25(documents_fts) AS rank FROM documents_fts d
               JOIN documents ON documents.id = d.rowid
               WHERE documents_fts MATCH ? AND documents.status='ativa'
               ORDER BY rank LIMIT ?""", (q, top_n)).fetchall()
        if not rows:
            return []
        scores = [max(0.0, -float(r["rank"])) for r in rows]
        best = max(scores) or 1.0
        return [(int(r["id"]), s / best) for r, s in zip(rows, scores)]

    # ----------------------------------------------------------------- faces
    def add_face(self, entity_id: int, embedding: np.ndarray) -> int:
        vec = np.asarray(embedding, dtype=np.float32)
        n = float(np.linalg.norm(vec)) or 1.0
        with self.conn:
            cur = self.conn.execute("INSERT INTO faces(entity_id, embedding, created_at) VALUES(?,?,?)",
                                    (entity_id, _blob(vec / n), _iso(_now())))
        return int(cur.lastrowid)

    def list_faces(self) -> list[tuple[int, int, np.ndarray]]:
        rows = self.conn.execute("SELECT id, entity_id, embedding FROM faces ORDER BY id").fetchall()
        return [(int(r["id"]), int(r["entity_id"]), _unblob(r["embedding"])) for r in rows]  # type: ignore[misc]

    def count_faces(self, entity_id: int | None = None) -> int:
        if entity_id is None:
            return self.conn.execute("SELECT COUNT(*) FROM faces").fetchone()[0]
        return self.conn.execute("SELECT COUNT(*) FROM faces WHERE entity_id=?", (entity_id,)).fetchone()[0]

    def delete_latest_faces(self, entity_id: int, n: int = 1, *, within_s: float | None = None) -> int:
        """Apaga as últimas `n` amostras de rosto da pessoa (opcionalmente só as mais recentes que `within_s`): correção de 'eu não sou a X'."""
        q = "SELECT id, created_at FROM faces WHERE entity_id=? ORDER BY id DESC LIMIT ?"
        rows = self.conn.execute(q, (entity_id, n)).fetchall()
        ids = []
        for r in rows:
            if within_s is not None:
                ts = _parse(r["created_at"])
                if ts is not None and (_now() - ts).total_seconds() > within_s:
                    continue
            ids.append(int(r["id"]))
        if not ids:
            return 0
        with self.conn:
            self.conn.execute(f"DELETE FROM faces WHERE id IN ({','.join('?' * len(ids))})", ids)
        return len(ids)

    def delete_faces(self, entity_id: int) -> int:
        with self.conn:
            cur = self.conn.execute("DELETE FROM faces WHERE entity_id=?", (entity_id,))
        return cur.rowcount

    def match_face(self, embedding: np.ndarray, threshold: float = 0.363) -> tuple[int, float] | None:
        faces = self.list_faces()
        if not faces:
            return None
        vec = np.asarray(embedding, dtype=np.float32)
        vec = vec / (float(np.linalg.norm(vec)) or 1.0)
        mat = np.stack([f[2] for f in faces])
        sims = mat @ vec
        i = int(np.argmax(sims))
        return (faces[i][1], float(sims[i])) if sims[i] >= threshold else None

    # ---------------------------------------------------------------- voices
    def add_voice(self, entity_id: int, embedding: np.ndarray, *, engine: str = "", source: str = "apresentacao", duration_s: float | None = None) -> int:
        """Guarda uma amostra de voz (embedding do falante, normalizado) para a pessoa."""
        vec = np.asarray(embedding, dtype=np.float32).reshape(-1)
        n = float(np.linalg.norm(vec)) or 1.0
        with self.conn:
            cur = self.conn.execute("INSERT INTO voices(entity_id, embedding, engine, source, duration_s, created_at) VALUES(?,?,?,?,?,?)",
                                    (entity_id, _blob(vec / n), engine, source, duration_s, _iso(_now())))
        return int(cur.lastrowid)

    def list_voices(self, engine: str | None = None) -> list[tuple[int, int, np.ndarray]]:
        if engine is None:
            rows = self.conn.execute("SELECT id, entity_id, embedding FROM voices ORDER BY id").fetchall()
        else:
            rows = self.conn.execute("SELECT id, entity_id, embedding FROM voices WHERE engine=? ORDER BY id", (engine,)).fetchall()
        return [(int(r["id"]), int(r["entity_id"]), _unblob(r["embedding"])) for r in rows]  # type: ignore[misc]

    def voice_samples(self, engine: str | None = None) -> list[tuple[int, int, str, np.ndarray]]:
        """Como `list_voices`, com a origem de cada amostra: (id, entity_id, source, embedding)."""
        if engine is None:
            rows = self.conn.execute("SELECT id, entity_id, source, embedding FROM voices ORDER BY id").fetchall()
        else:
            rows = self.conn.execute("SELECT id, entity_id, source, embedding FROM voices WHERE engine=? ORDER BY id", (engine,)).fetchall()
        return [(int(r["id"]), int(r["entity_id"]), str(r["source"] or ""), _unblob(r["embedding"])) for r in rows]  # type: ignore[misc]

    def delete_voice(self, voice_id: int) -> bool:
        with self.conn:
            cur = self.conn.execute("DELETE FROM voices WHERE id=?", (voice_id,))
        return cur.rowcount > 0

    def count_voices(self, entity_id: int | None = None) -> int:
        if entity_id is None:
            return self.conn.execute("SELECT COUNT(*) FROM voices").fetchone()[0]
        return self.conn.execute("SELECT COUNT(*) FROM voices WHERE entity_id=?", (entity_id,)).fetchone()[0]

    def voice_sources(self, entity_id: int) -> dict[str, int]:
        rows = self.conn.execute("SELECT source, COUNT(*) n FROM voices WHERE entity_id=? GROUP BY source", (entity_id,)).fetchall()
        return {r["source"]: int(r["n"]) for r in rows}

    def delete_voices(self, entity_id: int) -> int:
        with self.conn:
            cur = self.conn.execute("DELETE FROM voices WHERE entity_id=?", (entity_id,))
        return cur.rowcount

    def delete_oldest_voice(self, entity_id: int, source: str | None = None) -> bool:
        if source is None:
            row = self.conn.execute("SELECT id FROM voices WHERE entity_id=? ORDER BY id LIMIT 1", (entity_id,)).fetchone()
        else:
            row = self.conn.execute("SELECT id FROM voices WHERE entity_id=? AND source=? ORDER BY id LIMIT 1", (entity_id, source)).fetchone()
        if not row:
            return False
        with self.conn:
            self.conn.execute("DELETE FROM voices WHERE id=?", (row["id"],))
        return True

    def match_voice(self, embedding: np.ndarray, *, engine: str | None = None, top: int = 3,
                    skip: set[int] | None = None) -> list[tuple[int, float]]:
        """Pessoas mais parecidas com a voz: (entity_id, similaridade) em ordem decrescente.
        A pontuação de cada pessoa é a média entre a melhor amostra e o centróide das amostras dela
        (robusto a uma amostra ruim e a poucas amostras). `skip`: ids de amostras que ficam fora da conta."""
        voices = self.list_voices(engine)
        if not voices:
            return []
        vec = np.asarray(embedding, dtype=np.float32).reshape(-1)
        vec = vec / (float(np.linalg.norm(vec)) or 1.0)
        by: dict[int, list[np.ndarray]] = {}
        for vid, eid, emb in voices:
            if skip and vid in skip:
                continue
            if emb.shape[0] == vec.shape[0]:
                by.setdefault(eid, []).append(emb)
        scores: list[tuple[int, float]] = []
        for eid, embs in by.items():
            mat = np.stack(embs)
            best = float(np.max(mat @ vec))
            centroid = mat.mean(axis=0)
            centroid /= float(np.linalg.norm(centroid)) or 1.0
            scores.append((eid, 0.5 * best + 0.5 * float(centroid @ vec)))
        scores.sort(key=lambda s: -s[1])
        return scores[:top]

    # -------------------------------------------------------------- turn log
    def log_turn(self, session_id: str, user_text: str, route: str, probs: dict, model: str | None, latency_s: float, escalated: bool,
                 *, emotion: str | None = None, reply_text: str | None = None, speaker_id: int | None = None, source: str | None = None) -> int:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO turn_log(ts, session_id, user_text, route, probs, model, latency_s, escalated, emotion, user_len, reply_len, speaker_id, source) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (_iso(_now()), session_id, user_text, route, json.dumps(probs), model, latency_s, int(escalated), emotion,
                 len(user_text.split()), len(reply_text.split()) if reply_text else None, speaker_id, source))
        return int(cur.lastrowid)

    def turns_after(self, after_id: int = 0, *, limit: int = 400, routes: tuple[str, ...] | None = None) -> list[sqlite3.Row]:
        """Turnos com id maior que `after_id` (janela de evidências da auto-evolução), em ordem cronológica."""
        q = "SELECT * FROM turn_log WHERE id > ?"
        args: list = [after_id]
        if routes:
            q += f" AND route IN ({','.join('?' * len(routes))})"
            args += list(routes)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return list(reversed(self.conn.execute(q, args).fetchall()))

    def last_turn_id(self) -> int:
        row = self.conn.execute("SELECT MAX(id) AS m FROM turn_log").fetchone()
        return int(row["m"] or 0)

    def episodes_between(self, start: str, end: str, roles: tuple[str, ...] = ("user", "robot")) -> list[Episode]:
        rows = self.conn.execute(
            f"SELECT * FROM episodes WHERE ts >= ? AND ts <= ? AND role IN ({','.join('?' * len(roles))}) ORDER BY id",
            (start, end, *roles)).fetchall()
        return [self._row_to_episode(r) for r in rows]

    def set_feedback(self, turn_id: int, feedback: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE turn_log SET feedback=? WHERE id=?", (feedback, turn_id))

    def set_label(self, turn_id: int, label: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE turn_log SET label=? WHERE id=?", (label, turn_id))

    def unlabeled_turns(self, limit: int = 200) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM turn_log WHERE label IS NULL ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def labeled_turns(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM turn_log WHERE label IS NOT NULL ORDER BY id").fetchall()

    def route_stats(self) -> dict[str, int]:
        rows = self.conn.execute("SELECT route, COUNT(*) AS n FROM turn_log GROUP BY route").fetchall()
        return {r["route"]: r["n"] for r in rows}
