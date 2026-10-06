"""Persistência do pipeline de código: intenções, propostas e o registro de cada etapa.

Banco próprio (`<dados>/selfcode/selfcode.db`, WAL) — separado da memória do robô: nada daqui vai para o modelo de
conversa, e nada da memória (pessoas, falas) vai para o modelo de código.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS code_intents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'dono',
    evidence TEXT,
    signature TEXT,
    status TEXT NOT NULL DEFAULT 'nova',
    proposal_id INTEGER,
    error TEXT,
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS ix_code_intents_sig ON code_intents(signature);
CREATE TABLE IF NOT EXISTS code_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    model TEXT,
    status TEXT NOT NULL DEFAULT 'gerando',
    stage TEXT,
    summary TEXT,
    rationale TEXT,
    risk TEXT,
    notes TEXT,
    test_plan TEXT,
    edits TEXT,
    base_hashes TEXT,
    applied_hashes TEXT,
    diff TEXT,
    files TEXT,
    warnings TEXT,
    validation TEXT,
    rounds INTEGER NOT NULL DEFAULT 0,
    usage TEXT,
    feedback TEXT,
    parent_id INTEGER,
    applied_at REAL,
    backup_dir TEXT,
    error TEXT,
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS ix_code_proposals_intent ON code_proposals(intent_id);
CREATE TABLE IF NOT EXISTS code_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    intent_id INTEGER,
    proposal_id INTEGER,
    stage TEXT,
    level TEXT NOT NULL DEFAULT 'info',
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_code_log_prop ON code_log(proposal_id);
"""

INTENT_JSON = ("evidence",)
PROPOSAL_JSON = ("edits", "base_hashes", "applied_hashes", "files", "warnings", "validation", "usage")
OPEN_INTENT = ("nova", "na_fila", "analisando", "proposta")
OPEN_PROPOSAL = ("gerando", "validando", "pronta", "com_falhas", "bloqueada")


def _encode(row: dict, json_cols: tuple[str, ...]) -> dict:
    return {k: (json.dumps(v, ensure_ascii=False) if k in json_cols and v is not None else v) for k, v in row.items()}


def _decode(row: sqlite3.Row | None, json_cols: tuple[str, ...]) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for k in json_cols:
        if out.get(k):
            try:
                out[k] = json.loads(out[k])
            except ValueError:
                out[k] = None
    return out


class SelfCodeStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None, timeout=10)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        self.conn.executescript(SCHEMA)
        # o processo anterior pode ter morrido no meio de uma análise: o que estava rodando volta para a fila
        now = time.time()
        with self._lock:
            self.conn.execute("UPDATE code_proposals SET status='erro', error='interrompida (o Bip reiniciou durante a análise)', updated_at=? "
                              "WHERE status IN ('gerando','validando')", (now,))
            self.conn.execute("UPDATE code_intents SET status='nova', error='interrompida (o Bip reiniciou durante a análise)', updated_at=? "
                              "WHERE status IN ('na_fila','analisando')", (now,))

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass

    # ------------------------------------------------------------------ intenções
    def add_intent(self, *, kind: str, title: str, description: str = "", source: str = "dono",
                   evidence: dict | None = None, signature: str | None = None) -> dict:
        now = time.time()
        row = _encode({"ts": now, "kind": kind, "title": title, "description": description, "source": source,
                       "evidence": evidence, "signature": signature, "status": "nova", "updated_at": now}, INTENT_JSON)
        with self._lock:
            cur = self.conn.execute(f"INSERT INTO code_intents ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
            return self.get_intent(cur.lastrowid)  # type: ignore[return-value]

    def get_intent(self, intent_id: int) -> dict | None:
        with self._lock:
            return _decode(self.conn.execute("SELECT * FROM code_intents WHERE id=?", (intent_id,)).fetchone(), INTENT_JSON)

    def update_intent(self, intent_id: int, **fields) -> dict | None:
        if fields:
            fields["updated_at"] = time.time()
            row = _encode(fields, INTENT_JSON)
            with self._lock:
                self.conn.execute(f"UPDATE code_intents SET {', '.join(f'{k}=?' for k in row)} WHERE id=?", (*row.values(), intent_id))
        return self.get_intent(intent_id)

    def list_intents(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM code_intents ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [_decode(r, INTENT_JSON) for r in rows]  # type: ignore[misc]

    def find_recent_intent(self, signature: str, since_ts: float) -> dict | None:
        """Intenção com a mesma assinatura ainda aberta, ou criada há pouco (evita propor a mesma coisa duas vezes)."""
        q = (f"SELECT * FROM code_intents WHERE signature=? AND (status IN ({','.join('?' * len(OPEN_INTENT))}) OR ts>=?) "
             "ORDER BY id DESC LIMIT 1")
        with self._lock:
            return _decode(self.conn.execute(q, (signature, *OPEN_INTENT, since_ts)).fetchone(), INTENT_JSON)

    # ------------------------------------------------------------------ propostas
    def add_proposal(self, intent_id: int, *, model: str, parent_id: int | None = None, feedback: str | None = None) -> dict:
        now = time.time()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO code_proposals (intent_id, ts, model, status, stage, parent_id, feedback, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (intent_id, now, model, "gerando", "contexto", parent_id, feedback, now))
            return self.get_proposal(cur.lastrowid)  # type: ignore[return-value]

    def get_proposal(self, proposal_id: int) -> dict | None:
        with self._lock:
            return _decode(self.conn.execute("SELECT * FROM code_proposals WHERE id=?", (proposal_id,)).fetchone(), PROPOSAL_JSON)

    def update_proposal(self, proposal_id: int, **fields) -> dict | None:
        if fields:
            fields["updated_at"] = time.time()
            row = _encode(fields, PROPOSAL_JSON)
            with self._lock:
                self.conn.execute(f"UPDATE code_proposals SET {', '.join(f'{k}=?' for k in row)} WHERE id=?", (*row.values(), proposal_id))
        return self.get_proposal(proposal_id)

    def list_proposals(self, limit: int = 50, *, intent_id: int | None = None) -> list[dict]:
        with self._lock:
            if intent_id is None:
                rows = self.conn.execute("SELECT * FROM code_proposals ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM code_proposals WHERE intent_id=? ORDER BY id DESC LIMIT ?", (intent_id, limit)).fetchall()
        return [_decode(r, PROPOSAL_JSON) for r in rows]  # type: ignore[misc]

    def runs_since(self, ts: float) -> int:
        """Quantas propostas foram geradas pelo modelo desde `ts` (limite diário)."""
        with self._lock:
            return int(self.conn.execute("SELECT COUNT(*) FROM code_proposals WHERE ts>=?", (ts,)).fetchone()[0])

    def total_cost(self) -> float:
        total = 0.0
        with self._lock:
            rows = self.conn.execute("SELECT usage FROM code_proposals WHERE usage IS NOT NULL").fetchall()
        for (raw,) in rows:
            try:
                total += float(json.loads(raw).get("cost_usd") or 0.0)
            except (ValueError, AttributeError, TypeError):
                pass
        return round(total, 4)

    # ------------------------------------------------------------------ registro
    def log(self, message: str, *, intent_id: int | None = None, proposal_id: int | None = None, stage: str | None = None,
            level: str = "info") -> dict:
        now = time.time()
        with self._lock:
            cur = self.conn.execute("INSERT INTO code_log (ts, intent_id, proposal_id, stage, level, message) VALUES (?,?,?,?,?,?)",
                                    (now, intent_id, proposal_id, stage, level, message[:4000]))
        return {"id": cur.lastrowid, "ts": now, "intent_id": intent_id, "proposal_id": proposal_id, "stage": stage, "level": level, "message": message[:4000]}

    def logs(self, *, proposal_id: int | None = None, intent_id: int | None = None, limit: int = 200) -> list[dict]:
        with self._lock:
            if proposal_id is not None:
                rows = self.conn.execute("SELECT * FROM code_log WHERE proposal_id=? ORDER BY id DESC LIMIT ?", (proposal_id, limit)).fetchall()
            elif intent_id is not None:
                rows = self.conn.execute("SELECT * FROM code_log WHERE intent_id=? ORDER BY id DESC LIMIT ?", (intent_id, limit)).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM code_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in reversed(rows)]
