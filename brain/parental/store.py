"""Persistência do modo parental, nas mesmas tabelas SQLite da memória (mesmo arquivo, mesma conexão)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from brain.memory.store import MemoryStore

from .models import Assessment, AttentionPoint, ChildProfile, ParentalRule

SCHEMA = """
CREATE TABLE IF NOT EXISTS child_profiles (
    entity_id INTEGER PRIMARY KEY REFERENCES entities(id) ON DELETE CASCADE,
    age INTEGER,
    birth_year INTEGER,
    grade TEXT,
    interests TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'conversa',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS parental_rules (
    id INTEGER PRIMARY KEY,
    child_id INTEGER REFERENCES entities(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'tema',
    text TEXT NOT NULL,
    params TEXT NOT NULL DEFAULT '{}',
    active INTEGER NOT NULL DEFAULT 1,
    created_by TEXT NOT NULL DEFAULT 'painel',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS child_assessments (
    id INTEGER PRIMARY KEY,
    child_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    ts TEXT NOT NULL,
    areas TEXT NOT NULL DEFAULT '{}',
    summary TEXT NOT NULL DEFAULT '',
    strengths TEXT NOT NULL DEFAULT '[]',
    suggestions TEXT NOT NULL DEFAULT '[]',
    episodes INTEGER NOT NULL DEFAULT 0,
    model TEXT
);
CREATE INDEX IF NOT EXISTS idx_assessments_child ON child_assessments(child_id, id);
CREATE TABLE IF NOT EXISTS attention_points (
    id INTEGER PRIMARY KEY,
    child_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    ts TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'atencao',
    text TEXT NOT NULL,
    evidence TEXT NOT NULL DEFAULT '[]',
    resolved INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_attention_child ON attention_points(child_id, resolved);
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


class ParentalStore:
    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory
        self.conn = memory.conn
        self.conn.executescript(SCHEMA)
        if self._on_merge not in memory.merge_hooks:
            memory.merge_hooks.append(self._on_merge)

    def _on_merge(self, keep_id: int, drop_id: int) -> None:
        """Quando um placeholder ('Filho de Leo') vira a pessoa real, o perfil infantil vai junto."""
        keep = self.conn.execute("SELECT 1 FROM child_profiles WHERE entity_id=?", (keep_id,)).fetchone()
        drop = self.conn.execute("SELECT * FROM child_profiles WHERE entity_id=?", (drop_id,)).fetchone()
        if drop is not None and keep is None:
            self.conn.execute("UPDATE child_profiles SET entity_id=? WHERE entity_id=?", (keep_id, drop_id))
        elif drop is not None and keep is not None:
            self.conn.execute("UPDATE child_profiles SET age=COALESCE(age, ?), grade=COALESCE(grade, ?) WHERE entity_id=?",
                              (drop["age"], drop["grade"], keep_id))
            self.conn.execute("DELETE FROM child_profiles WHERE entity_id=?", (drop_id,))
        for table in ("parental_rules", "child_assessments", "attention_points"):
            self.conn.execute(f"UPDATE {table} SET child_id=? WHERE child_id=?", (keep_id, drop_id))

    # ------------------------------------------------------------- crianças
    def _row_to_child(self, r) -> ChildProfile:
        ent = self.memory.get_entity(int(r["entity_id"]))
        return ChildProfile(
            entity_id=int(r["entity_id"]), name=ent.name if ent else f"#{r['entity_id']}", age=r["age"], birth_year=r["birth_year"],
            grade=r["grade"], interests=json.loads(r["interests"] or "[]"), enabled=bool(r["enabled"]), notes=r["notes"] or "",
            source=r["source"] or "conversa", created_at=_parse(r["created_at"]), updated_at=_parse(r["updated_at"]),
            gender=ent.gender if ent else None, relation=ent.relation if ent else None,
        )

    def get_child(self, entity_id: int) -> ChildProfile | None:
        r = self.conn.execute("SELECT * FROM child_profiles WHERE entity_id=?", (entity_id,)).fetchone()
        return self._row_to_child(r) if r else None

    def list_children(self, enabled_only: bool = False) -> list[ChildProfile]:
        sql = "SELECT * FROM child_profiles" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY created_at"
        return [self._row_to_child(r) for r in self.conn.execute(sql).fetchall()]

    def upsert_child(self, entity_id: int, *, age: int | None = None, grade: str | None = None, interests: list[str] | None = None,
                     enabled: bool | None = None, notes: str | None = None, source: str | None = None) -> ChildProfile:
        now = _now().isoformat()
        existing = self.get_child(entity_id)
        birth_year = (_now().year - age) if age is not None else None
        with self.conn:
            if existing is None:
                self.conn.execute(
                    "INSERT INTO child_profiles(entity_id, age, birth_year, grade, interests, enabled, notes, source, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (entity_id, age, birth_year, grade, json.dumps(interests or [], ensure_ascii=False), int(True if enabled is None else enabled),
                     notes or "", source or "conversa", now, now))
            else:
                merged_interests = list(dict.fromkeys([*existing.interests, *(interests or [])]))
                self.conn.execute(
                    "UPDATE child_profiles SET age=?, birth_year=?, grade=?, interests=?, enabled=?, notes=?, source=?, updated_at=? WHERE entity_id=?",
                    (age if age is not None else existing.age, birth_year if age is not None else existing.birth_year,
                     grade if grade is not None else existing.grade, json.dumps(merged_interests, ensure_ascii=False),
                     int(existing.enabled if enabled is None else enabled), notes if notes is not None else existing.notes,
                     source or existing.source, now, entity_id))
        return self.get_child(entity_id)  # type: ignore[return-value]

    def delete_child(self, entity_id: int) -> bool:
        with self.conn:
            cur = self.conn.execute("DELETE FROM child_profiles WHERE entity_id=?", (entity_id,))
        return cur.rowcount > 0

    # ---------------------------------------------------------------- regras
    def _row_to_rule(self, r) -> ParentalRule:
        return ParentalRule(id=int(r["id"]), text=r["text"], kind=r["kind"], child_id=r["child_id"], params=json.loads(r["params"] or "{}"),
                            active=bool(r["active"]), created_by=r["created_by"], created_at=_parse(r["created_at"]))

    def add_rule(self, text: str, *, kind: str = "tema", child_id: int | None = None, params: dict | None = None, created_by: str = "painel") -> ParentalRule:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO parental_rules(child_id, kind, text, params, active, created_by, created_at) VALUES(?,?,?,?,1,?,?)",
                (child_id, kind, text.strip(), json.dumps(params or {}, ensure_ascii=False), created_by, _now().isoformat()))
        return self.get_rule(int(cur.lastrowid))  # type: ignore[return-value]

    def get_rule(self, rule_id: int) -> ParentalRule | None:
        r = self.conn.execute("SELECT * FROM parental_rules WHERE id=?", (rule_id,)).fetchone()
        return self._row_to_rule(r) if r else None

    def list_rules(self, child_id: int | None = None, active_only: bool = False, include_global: bool = True) -> list[ParentalRule]:
        sql, args = "SELECT * FROM parental_rules WHERE 1=1", []
        if child_id is not None:
            sql += " AND (child_id=?" + (" OR child_id IS NULL)" if include_global else ")")
            args.append(child_id)
        if active_only:
            sql += " AND active=1"
        sql += " ORDER BY id"
        return [self._row_to_rule(r) for r in self.conn.execute(sql, args).fetchall()]

    def update_rule(self, rule_id: int, *, text: str | None = None, active: bool | None = None, params: dict | None = None, kind: str | None = None) -> ParentalRule | None:
        rule = self.get_rule(rule_id)
        if rule is None:
            return None
        with self.conn:
            self.conn.execute("UPDATE parental_rules SET text=?, active=?, params=?, kind=? WHERE id=?",
                              (text if text is not None else rule.text, int(rule.active if active is None else active),
                               json.dumps(params if params is not None else rule.params, ensure_ascii=False), kind or rule.kind, rule_id))
        return self.get_rule(rule_id)

    def delete_rule(self, rule_id: int) -> bool:
        with self.conn:
            cur = self.conn.execute("DELETE FROM parental_rules WHERE id=?", (rule_id,))
        return cur.rowcount > 0

    # ------------------------------------------------------------ avaliações
    def _row_to_assessment(self, r) -> Assessment:
        return Assessment(id=int(r["id"]), child_id=int(r["child_id"]), ts=_parse(r["ts"]), areas=json.loads(r["areas"] or "{}"),  # type: ignore[arg-type]
                          summary=r["summary"] or "", strengths=json.loads(r["strengths"] or "[]"), suggestions=json.loads(r["suggestions"] or "[]"),
                          episodes=int(r["episodes"] or 0), model=r["model"])

    def add_assessment(self, a: Assessment) -> Assessment:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO child_assessments(child_id, ts, areas, summary, strengths, suggestions, episodes, model) VALUES(?,?,?,?,?,?,?,?)",
                (a.child_id, a.ts.isoformat(), json.dumps(a.areas, ensure_ascii=False), a.summary, json.dumps(a.strengths, ensure_ascii=False),
                 json.dumps(a.suggestions, ensure_ascii=False), a.episodes, a.model))
        a.id = int(cur.lastrowid)
        return a

    def latest_assessment(self, child_id: int) -> Assessment | None:
        r = self.conn.execute("SELECT * FROM child_assessments WHERE child_id=? ORDER BY id DESC LIMIT 1", (child_id,)).fetchone()
        return self._row_to_assessment(r) if r else None

    def list_assessments(self, child_id: int, limit: int = 30) -> list[Assessment]:
        rows = self.conn.execute("SELECT * FROM child_assessments WHERE child_id=? ORDER BY id DESC LIMIT ?", (child_id, limit)).fetchall()
        return [self._row_to_assessment(r) for r in reversed(rows)]

    # ------------------------------------------------------- pontos de atenção
    def _row_to_attention(self, r) -> AttentionPoint:
        return AttentionPoint(id=int(r["id"]), child_id=int(r["child_id"]), ts=_parse(r["ts"]), text=r["text"], severity=r["severity"],  # type: ignore[arg-type]
                              evidence=json.loads(r["evidence"] or "[]"), resolved=bool(r["resolved"]))

    def add_attention(self, child_id: int, text: str, *, severity: str = "atencao", evidence: list[str] | None = None) -> AttentionPoint:
        text = text.strip()
        # não repete o mesmo ponto em aberto
        r = self.conn.execute("SELECT * FROM attention_points WHERE child_id=? AND resolved=0 AND lower(text)=lower(?)", (child_id, text)).fetchone()
        if r:
            return self._row_to_attention(r)
        with self.conn:
            cur = self.conn.execute("INSERT INTO attention_points(child_id, ts, severity, text, evidence, resolved) VALUES(?,?,?,?,?,0)",
                                    (child_id, _now().isoformat(), severity, text, json.dumps(evidence or [], ensure_ascii=False)))
        return self._row_to_attention(self.conn.execute("SELECT * FROM attention_points WHERE id=?", (cur.lastrowid,)).fetchone())

    def list_attention(self, child_id: int | None = None, include_resolved: bool = True, limit: int = 100) -> list[AttentionPoint]:
        sql, args = "SELECT * FROM attention_points WHERE 1=1", []
        if child_id is not None:
            sql += " AND child_id=?"
            args.append(child_id)
        if not include_resolved:
            sql += " AND resolved=0"
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [self._row_to_attention(r) for r in self.conn.execute(sql, args).fetchall()]

    def resolve_attention(self, point_id: int, resolved: bool = True) -> bool:
        with self.conn:
            cur = self.conn.execute("UPDATE attention_points SET resolved=? WHERE id=?", (int(resolved), point_id))
        return cur.rowcount > 0

    # -------------------------------------------------------------- episódios
    def child_episodes(self, child_id: int, limit: int = 120, after_id: int | None = None) -> list:
        """Falas da criança e as respostas do robô logo depois (para avaliação)."""
        sql = "SELECT id, session_id FROM episodes WHERE speaker_id=? AND role='user'"
        args: list = [child_id]
        if after_id is not None:
            sql += " AND id>?"
            args.append(after_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        rows = self.conn.execute(sql, args).fetchall()
        ids = [int(r["id"]) for r in rows]
        if not ids:
            return []
        # inclui a resposta do robô imediatamente posterior a cada fala
        q = ",".join("?" for _ in ids)
        reply_rows = self.conn.execute(
            f"""SELECT e.id FROM episodes e WHERE e.role='robot' AND e.id IN (
                   SELECT MIN(r.id) FROM episodes r JOIN episodes u ON r.session_id=u.session_id AND r.id>u.id AND r.role='robot'
                   WHERE u.id IN ({q}) GROUP BY u.id)""", ids).fetchall()
        all_ids = sorted({*ids, *[int(r["id"]) for r in reply_rows]})
        return self.memory.get_episodes(all_ids)

    def count_child_turns(self, child_id: int, after_id: int | None = None) -> int:
        if after_id is None:
            return self.conn.execute("SELECT COUNT(*) FROM episodes WHERE speaker_id=? AND role='user'", (child_id,)).fetchone()[0]
        return self.conn.execute("SELECT COUNT(*) FROM episodes WHERE speaker_id=? AND role='user' AND id>?", (child_id, after_id)).fetchone()[0]

    def last_child_episode_id(self, child_id: int) -> int | None:
        r = self.conn.execute("SELECT MAX(id) AS m FROM episodes WHERE speaker_id=? AND role='user'", (child_id,)).fetchone()
        return int(r["m"]) if r and r["m"] is not None else None
