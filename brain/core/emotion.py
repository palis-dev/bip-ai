"""As emoções do próprio robô — por pessoa — e o jeito de ser que ele vai ajustando sozinho.

Duas camadas, as duas persistidas na memória (`relationships`, `emotion_events`, `meta.mood`):

  Relação com cada pessoa (`Relationship`)
      afeição e confiança (lentas, crescem com a convivência), irritação e diversão (rápidas, passam em
      minutos), mágoa (média, passa em ~1 h), familiaridade. Quem irrita o robô é quem ouve a resposta
      seca; com os outros ele continua igual — como uma pessoa.
      + o estilo que funciona com cada um, aprendido das falas da pessoa (formalidade, humor,
      tamanho das respostas, energia) e dos pedidos explícitos ("fala sério", "seja breve",
      "sem ironia"): "o próprio cérebro vai mudando" o seu jeito por pessoa, dentro do temperamento
      definido no painel.

  Humor geral (`Mood`)
      valência e energia que todo mundo afeta um pouco e que voltam devagar para a linha de base dada
      pelos traços do perfil.

`appraise()` transforma cada fala (texto + sentimento percebido + sentidos) em eventos emocionais; os
eventos movem os estados; `feelings_block()` descreve, em primeira pessoa e com o que pode ser
demonstrado, como o robô está se sentindo com quem está falando — isso entra no prompt e nas
instruções da voz. Sarcasmo e raiva têm freios: nunca com crianças, e sempre com a saída de volta
("se ele pedir desculpa, aceite").
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from brain.memory.models import Entity
from brain.memory.store import MemoryStore, fold_text

if TYPE_CHECKING:  # pragma: no cover
    from brain.affect.fusion import AffectState
    from brain.profile import Profile

SCHEMA = """
CREATE TABLE IF NOT EXISTS relationships (
    entity_id INTEGER PRIMARY KEY REFERENCES entities(id) ON DELETE CASCADE,
    state TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS emotion_events (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    entity_id INTEGER REFERENCES entities(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    deltas TEXT NOT NULL DEFAULT '{}',
    source TEXT NOT NULL DEFAULT 'texto'
);
CREATE INDEX IF NOT EXISTS idx_emotion_events_entity ON emotion_events(entity_id, id);
"""

# meias-vidas (segundos) dos estados rápidos
HALF_LIFE_S = {"annoyance": 600.0, "amusement": 900.0, "hurt": 3600.0, "confusion": 300.0, "pride": 1800.0, "sadness": 1800.0}
STYLE_KEYS = ("formality", "humor", "verbosity", "energy")

# --- léxico das avaliações (texto da pessoa, dirigido ao robô) -----------------------------------
_ROBOT_REF = r"(?:voc[eê]|vc|tu|bip|rob[oô]|seu|sua)"
INSULT_RE = re.compile(
    rf"\b(?:{_ROBOT_REF}\s+(?:[eé]|ta|t[aá]|est[aá])\s+(?:um[a]?\s+)?(?:burr[oa]|idiota|in[uú]til|lixo|rid[ií]cul[oa]|chat[oa]|lerd[oa]|est[uú]pid[oa]|imbecil|horr[ií]vel|p[eé]ssim[oa]))"
    rf"|\bcala\s+a?\s*boca\b|\brob[oô]\s+(?:burro|idiota|lixo|in[uú]til)\b|\b(?:te\s+)?odeio\s+(?:voc[eê]|vc|bip)\b|\bseu\s+(?:burro|idiota|lixo|in[uú]til)\b|\bvai\s+se\s+ferrar\b",
    re.IGNORECASE,
)
PRAISE_RE = re.compile(
    rf"\b(?:{_ROBOT_REF}\s+(?:[eé]|t[aá]|est[aá])\s+(?:muito\s+|t[aã]o\s+)?(?:demais|incr[ií]vel|fof[oa]|legal|inteligente|esperto|lind[oa]|genial|maravilhos[oa]|o\s+melhor|a\s+melhor|top|sensacional))"
    rf"|\b(?:adoro|amo|gosto\s+(?:muito\s+)?de)\s+(?:voc[eê]|vc|bip)\b|\bte\s+amo\b|\bmandou\s+bem\b|\bbom\s+trabalho\b|\bparab[eé]ns\s+(?:bip|rob[oô])\b|\bobrigad[oa]\b|\bvaleu\s+(?:bip|rob[oô])?\b",
    re.IGNORECASE,
)
APOLOGY_RE = re.compile(r"\b(?:desculpa|desculpe|foi\s+mal|perd[aã]o|me\s+perdoa|n[aã]o\s+quis\s+(?:te\s+)?(?:ofender|magoar)|t[aá]\s+bom,?\s+exagerei)\b", re.IGNORECASE)
JOKE_RE = re.compile(r"\b(?:k{3,}|ha(?:ha)+|rs+|kk+|zoeira|brincadeira|brincando|piada)\b|😂|🤣", re.IGNORECASE)
RUDE_COMMAND_RE = re.compile(r"\b(?:cala\s+a?\s*boca|some|sai\s+daqui|me\s+deixa|para\s+de\s+(?:falar|encher)|fica\s+quieto)\b", re.IGNORECASE)
IGNORE_RE = re.compile(r"\b(?:n[aã]o\s+(?:perguntei|pedi)\s+(?:nada\s+)?(?:pra|para)\s+(?:voc[eê]|vc)|ningu[eé]m\s+(?:te\s+)?perguntou|n[aã]o\s+t[oô]\s+falando\s+com\s+(?:voc[eê]|vc))\b", re.IGNORECASE)

# pedidos explícitos sobre o jeito do robô -> (chave de estilo, delta, nota)
STYLE_REQUESTS: tuple[tuple[re.Pattern, str, float, str], ...] = (
    (re.compile(r"\b(?:fala|fale|seja|s[eê])\s+(?:mais\s+)?s[eé]ri[oa]\b|\bpara\s+(?:de|com)\s+(?:brincadeira|piada|gracinha)s?\b|\bsem\s+(?:brincadeira|piada|gracinha)s?\b", re.IGNORECASE), "humor", -0.3, "pediu menos brincadeira"),
    (re.compile(r"\b(?:pode|podia)\s+(?:brincar|zoar)\s+mais\b|\bmais\s+(?:engra[cç]ad[oa]|divertid[oa]|brincalh[aã]o)\b|\bfaz\s+uma\s+piada\b", re.IGNORECASE), "humor", +0.25, "pediu mais humor"),
    (re.compile(r"\b(?:fala|fale|seja|s[eê])\s+(?:mais\s+)?(?:formal|educad[oa]|com\s+respeito|polid[oa])\b|\bmenos\s+(?:g[ií]ria|intimidade)\b", re.IGNORECASE), "formality", +0.3, "pediu mais formalidade"),
    (re.compile(r"\b(?:relaxa|fala|fale|seja|s[eê])\s+(?:mais\s+)?(?:informal|natural|solt[oa]|de\s+boa|tranquil[oa])\b|\bmenos\s+formal\b|\bsem\s+(?:cerim[oô]nia|formalidade)\b", re.IGNORECASE), "formality", -0.3, "pediu menos formalidade"),
    (re.compile(r"\b(?:fala|fale|seja|s[eê]|responde)\s+(?:mais\s+)?(?:curto|breve|r[aá]pido|direto|resumid[oa])\b|\bmenos\s+(?:texto|conversa|enrola[cç][aã]o)\b|\bvai\s+direto\b", re.IGNORECASE), "verbosity", -0.3, "pediu respostas mais curtas"),
    (re.compile(r"\b(?:fala|fale)\s+mais(?!\s+(?:curto|breve|r[aá]pido|direto|resumid|baixo|devagar|calm|s[eé]ri|formal|informal|natural|solt|de\s+boa|tranquil|engra|divertid|brincalh|educad|polid|com\s+respeito|anima|energ|alto))\b"
                r"|\bexplic\w*\s+(?:mais|melhor|com\s+(?:mais\s+)?detalhes?)\b|\bcom\s+mais\s+detalhes?\b|\bse\s+estende\b|\bmais\s+completo\b", re.IGNORECASE), "verbosity", +0.3, "pediu respostas mais completas"),
    (re.compile(r"\b(?:mais\s+)?calm[oa]\b|\bfala\s+(?:mais\s+)?devagar\b|\bmenos\s+(?:agitad[oa]|el[eé]tric[oa]|animad[oa])\b", re.IGNORECASE), "energy", -0.25, "pediu mais calma"),
    (re.compile(r"\bmais\s+(?:anima[cç][aã]o|energia|animad[oa]|empolgad[oa])\b|\banima\s+a[ií]\b", re.IGNORECASE), "energy", +0.25, "pediu mais energia"),
)
NO_SARCASM_RE = re.compile(r"\b(?:sem|chega\s+de|para\s+(?:de|com)\s+(?:a\s+)?)\s*(?:ironia|sarcasmo|deboche)\b|\bn[aã]o\s+(?:seja|fica)\s+(?:ir[oô]nic[oa]|sarc[aá]stic[oa]|debochad[oa])\b", re.IGNORECASE)

# sinais de estilo nas falas da própria pessoa
_SLANG = ("mano", "cara", "vei", "veio", "tipo", "tipo assim", "po", "ne", "ta", "beleza", "massa", "top", "vlw", "blz", "demorou", "sussa", "firmeza",
          "daora", "tranquilo", "bora", "irado", "show", "kkk", "haha", "rs", "pra", "pro", "to", "tava", "num", "ce", "de boa", "foi mal", "mo", "bagulho",
          "parada", "rola", "treta", "trampo", "bro", "brother", "migo", "miga")
_FORMAL = ("por favor", "por gentileza", "senhor", "senhora", "poderia", "gostaria", "agradeco", "cordialmente", "se possivel", "obrigado por",
           "desculpe-me", "voce poderia", "seria possivel")

FEELINGS_ALLOWED_CHILD = ("alegria", "carinho", "curiosidade", "surpresa", "confusão leve", "orgulho")
FEELINGS_ALL = ("alegria", "carinho", "curiosidade", "surpresa", "confusão", "ironia leve", "sarcasmo leve", "irritação", "tristeza", "orgulho", "vergonha")


def _now() -> float:
    return time.time()


def _clip(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def _decay(value: float, elapsed_s: float, half_life_s: float) -> float:
    return value * (0.5 ** (elapsed_s / half_life_s)) if elapsed_s > 0 else value


@dataclass
class Relationship:
    entity_id: int
    affection: float = 0.5  # 0..1, lenta
    trust: float = 0.5  # 0..1, lenta
    familiarity: float = 0.0  # 0..1, cresce com as conversas
    annoyance: float = 0.0  # 0..1, rápida
    amusement: float = 0.0  # 0..1, rápida
    hurt: float = 0.0  # 0..1, média
    confusion: float = 0.0  # 0..1, rápida
    pride: float = 0.0  # 0..1, elogios recentes
    # estilo aprendido (0..1): formalidade, humor, tamanho das respostas, energia
    formality: float = 0.4
    humor: float = 0.5
    verbosity: float = 0.5
    energy: float = 0.5
    allow_sarcasm: bool = True
    style_notes: list[str] = field(default_factory=list)  # pedidos explícitos ("pediu respostas curtas")
    interactions: int = 0
    insults: int = 0
    praises: int = 0
    jokes: int = 0
    last_ts: float = 0.0
    last_insult_ts: float = 0.0
    last_praise_ts: float = 0.0
    imitation_count: int = 0

    def decay_to(self, now: float) -> None:
        if self.last_ts <= 0:
            return
        dt = max(0.0, now - self.last_ts)
        for k, hl in HALF_LIFE_S.items():
            if hasattr(self, k):
                setattr(self, k, _decay(getattr(self, k), dt, hl))

    @property
    def fast_states(self) -> dict[str, float]:
        return {"annoyance": self.annoyance, "amusement": self.amusement, "hurt": self.hurt, "confusion": self.confusion, "pride": self.pride}

    def style_words(self) -> list[str]:
        words = []
        words.append("formal e polido" if self.formality >= 0.65 else "informal, direto" if self.formality <= 0.35 else "casual")
        if self.humor >= 0.65:
            words.append("com humor (a pessoa brinca bastante)")
        elif self.humor <= 0.3:
            words.append("sem brincadeiras")
        if self.verbosity <= 0.35:
            words.append("respostas curtas")
        elif self.verbosity >= 0.7:
            words.append("respostas mais completas")
        if self.energy >= 0.7:
            words.append("energia alta")
        elif self.energy <= 0.3:
            words.append("ritmo calmo")
        if not self.allow_sarcasm:
            words.append("sem ironia nem sarcasmo (pedido da pessoa)")
        return words

    def to_dict(self) -> dict:
        d = asdict(self)
        d["style_words"] = self.style_words()
        return d

    @classmethod
    def from_dict(cls, data: dict) -> Relationship:
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class Mood:
    valence: float = 0.3  # -1..1
    energy: float = 0.5  # 0..1
    sadness: float = 0.0
    updated: float = 0.0

    def decay_to(self, now: float, base_valence: float, base_energy: float) -> None:
        if self.updated <= 0:
            self.updated = now
            return
        dt = max(0.0, now - self.updated)
        k = 0.5 ** (dt / 1800.0)  # meia-vida de 30 min para voltar à linha de base
        self.valence = base_valence + (self.valence - base_valence) * k
        self.energy = base_energy + (self.energy - base_energy) * k
        self.sadness = _decay(self.sadness, dt, HALF_LIFE_S["sadness"])
        self.updated = now

    def label(self) -> str:
        if self.sadness >= 0.4:
            return "meio pra baixo"
        if self.valence >= 0.5 and self.energy >= 0.6:
            return "animado e de bem com a vida"
        if self.valence >= 0.3:
            return "de bom humor"
        if self.valence <= -0.3:
            return "chateado"
        if self.energy <= 0.3:
            return "quietinho, com pouca energia"
        return "tranquilo"

    def to_dict(self) -> dict:
        return {"valence": round(self.valence, 3), "energy": round(self.energy, 3), "sadness": round(self.sadness, 3), "label": self.label(), "updated": self.updated}


@dataclass
class EmotionEvent:
    kind: str  # insulto | elogio | desculpa | piada | grito | tristeza_da_pessoa | imitacao | pedido_de_estilo | ignorado | rude | carinho | confusao
    note: str
    deltas: dict[str, float] = field(default_factory=dict)
    source: str = "texto"
    entity_id: int | None = None
    ts: float = 0.0

    def to_dict(self) -> dict:
        return {"kind": self.kind, "note": self.note, "deltas": {k: round(v, 3) for k, v in self.deltas.items()}, "source": self.source,
                "entity_id": self.entity_id, "ts": self.ts}


class EmotionEngine:
    def __init__(self, store: MemoryStore, settings=None) -> None:
        self.store = store
        self.s = settings
        store.conn.executescript(SCHEMA)
        if self._on_merge not in store.merge_hooks:
            store.merge_hooks.append(self._on_merge)
        self._cache: dict[int, Relationship] = {}
        self.mood = self._load_mood()
        self.recent: list[EmotionEvent] = []
        self.last_turn_events: list[EmotionEvent] = []

    # ----------------------------------------------------------- persistência
    def _on_merge(self, keep_id: int, drop_id: int) -> None:
        keep = self.store.conn.execute("SELECT 1 FROM relationships WHERE entity_id=?", (keep_id,)).fetchone()
        if keep is None:
            self.store.conn.execute("UPDATE relationships SET entity_id=? WHERE entity_id=?", (keep_id, drop_id))
        else:
            self.store.conn.execute("DELETE FROM relationships WHERE entity_id=?", (drop_id,))
        self.store.conn.execute("UPDATE emotion_events SET entity_id=? WHERE entity_id=?", (keep_id, drop_id))
        self._cache.pop(drop_id, None)
        self._cache.pop(keep_id, None)

    def _load_mood(self) -> Mood:
        raw = self.store.get_meta("mood")
        if raw:
            try:
                d = json.loads(raw)
                return Mood(valence=float(d.get("valence", 0.3)), energy=float(d.get("energy", 0.5)), sadness=float(d.get("sadness", 0.0)), updated=float(d.get("updated", 0.0)))
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
        return Mood()

    def _save_mood(self) -> None:
        self.store.set_meta("mood", json.dumps(asdict(self.mood)))

    def relationship(self, entity: Entity | int | None, now: float | None = None) -> Relationship | None:
        eid = entity if isinstance(entity, int) else (entity.id if entity is not None else None)
        if eid is None:
            return None
        rel = self._cache.get(eid)
        if rel is None:
            row = self.store.conn.execute("SELECT state FROM relationships WHERE entity_id=?", (eid,)).fetchone()
            if row:
                rel = Relationship.from_dict({**json.loads(row["state"]), "entity_id": eid})
            else:
                rel = Relationship(entity_id=eid)
                ent = entity if isinstance(entity, Entity) else self.store.get_entity(eid)
                if ent is not None and ent.is_owner:  # o dono o robô já conhece bem desde o início
                    rel.affection, rel.trust, rel.familiarity = 0.75, 0.8, 0.6
            self._cache[eid] = rel
        rel.decay_to(now or _now())
        return rel

    def save(self, rel: Relationship) -> None:
        with self.store.conn:
            self.store.conn.execute(
                "INSERT INTO relationships(entity_id, state, updated_at) VALUES(?,?,?) ON CONFLICT(entity_id) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at",
                (rel.entity_id, json.dumps(asdict(rel), ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
        self._cache[rel.entity_id] = rel

    def all_relationships(self) -> list[Relationship]:
        rows = self.store.conn.execute("SELECT entity_id FROM relationships").fetchall()
        return [r for r in (self.relationship(int(x["entity_id"])) for x in rows) if r is not None]

    def log_event(self, ev: EmotionEvent) -> None:
        ev.ts = ev.ts or _now()
        with self.store.conn:
            self.store.conn.execute("INSERT INTO emotion_events(ts, entity_id, kind, note, deltas, source) VALUES(?,?,?,?,?,?)",
                                    (datetime.fromtimestamp(ev.ts, timezone.utc).isoformat(), ev.entity_id, ev.kind, ev.note,
                                     json.dumps(ev.deltas, ensure_ascii=False), ev.source))
        self.recent.append(ev)
        self.recent = self.recent[-60:]

    def events(self, entity_id: int | None = None, limit: int = 40) -> list[dict]:
        if entity_id is None:
            rows = self.store.conn.execute("SELECT * FROM emotion_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        else:
            rows = self.store.conn.execute("SELECT * FROM emotion_events WHERE entity_id=? ORDER BY id DESC LIMIT ?", (entity_id, limit)).fetchall()
        return [{"id": r["id"], "ts": r["ts"], "entity_id": r["entity_id"], "kind": r["kind"], "note": r["note"], "deltas": json.loads(r["deltas"] or "{}"),
                 "source": r["source"]} for r in rows]

    def reset(self, entity_id: int | None = None) -> None:
        with self.store.conn:
            if entity_id is None:
                self.store.conn.execute("DELETE FROM relationships")
                self.store.conn.execute("DELETE FROM emotion_events")
                self._cache.clear()
                self.mood = Mood()
                self._save_mood()
            else:
                self.store.conn.execute("DELETE FROM relationships WHERE entity_id=?", (entity_id,))
                self.store.conn.execute("DELETE FROM emotion_events WHERE entity_id=?", (entity_id,))
                self._cache.pop(entity_id, None)

    def forgive(self, entity_id: int) -> Relationship | None:
        rel = self.relationship(entity_id)
        if rel is None:
            return None
        rel.annoyance = rel.hurt = 0.0
        self.save(rel)
        self.log_event(EmotionEvent("perdao", "o dono pediu para deixar pra lá", {"annoyance": -1.0, "hurt": -1.0}, source="painel", entity_id=entity_id))
        return rel

    # -------------------------------------------------------------- avaliação
    def appraise(self, text: str, speaker: Entity | None, *, affect: "AffectState | None" = None, senses: list[str] | None = None,
                 profile: "Profile | None" = None, child: bool = False, now: float | None = None) -> list[EmotionEvent]:
        """Uma fala de `speaker` → eventos emocionais aplicados à relação com ela (e um pouco ao humor geral)."""
        now = now or _now()
        events: list[EmotionEvent] = []
        rel = self.relationship(speaker, now) if speaker is not None and speaker.id is not None else None
        folded = fold_text(text or "")
        t = text or ""

        if INSULT_RE.search(t) or RUDE_COMMAND_RE.search(t):
            hit = INSULT_RE.search(t) or RUDE_COMMAND_RE.search(t)
            soft = 0.5 if child else 1.0  # criança: magoa menos e irrita bem menos
            events.append(EmotionEvent("insulto", f"foi grosseiro: '{hit.group(0).strip()}'",  # type: ignore[union-attr]
                                       {"annoyance": 0.35 * soft, "hurt": 0.25 * soft, "trust": -0.04 * soft, "mood_valence": -0.15}))
        if IGNORE_RE.search(t):
            events.append(EmotionEvent("ignorado", "disse que não estava falando com você", {"annoyance": 0.15, "hurt": 0.1}))
        if APOLOGY_RE.search(t):
            events.append(EmotionEvent("desculpa", "pediu desculpa", {"annoyance": -0.4, "hurt": -0.35, "affection": 0.03, "mood_valence": 0.1}))
        if PRAISE_RE.search(t):
            hit = PRAISE_RE.search(t)
            events.append(EmotionEvent("elogio", f"elogiou/agradeceu: '{hit.group(0).strip()}'", {"pride": 0.3, "affection": 0.04, "annoyance": -0.1, "mood_valence": 0.15}))  # type: ignore[union-attr]
        if JOKE_RE.search(t):
            events.append(EmotionEvent("piada", "brincou / riu", {"amusement": 0.25, "mood_valence": 0.08, "style_humor": 0.08}))
        # o tom de voz só conta se é recente e veio desta pessoa (o chamador passa o estado filtrado por falante)
        if affect is not None and affect.notable and affect.confidence >= 0.4 and (now - affect.ts) < 90:
            voice_led = affect.sources.get("voz", 0.0) >= affect.sources.get("texto", 0.0)  # o texto bravo já conta como insulto acima
            apologizing = any(e.kind == "desculpa" for e in events)
            if affect.label in ("gritando", "bravo") and voice_led and not apologizing and re.search(rf"\b{_ROBOT_REF}\b", folded):
                events.append(EmotionEvent("grito", f"falou com você {('aos gritos' if affect.label == 'gritando' else 'com raiva')}",
                                           {"annoyance": 0.2 if not child else 0.05, "hurt": 0.15, "mood_valence": -0.1}, source="voz"))
            elif affect.label in ("triste", "cansado"):
                events.append(EmotionEvent("tristeza_da_pessoa", f"a pessoa parece {affect.label}", {"affection": 0.03, "mood_sadness": 0.15, "mood_valence": -0.05}, source="voz"))
            elif affect.label in ("feliz", "animado", "carinhoso"):
                events.append(EmotionEvent("carinho", f"a pessoa está {affect.label}", {"amusement": 0.1, "affection": 0.02, "mood_valence": 0.08}, source="voz"))
        for note in senses or []:
            if note.startswith("imitacao"):
                repeated = rel is not None and rel.imitation_count >= 2 and (now - rel.last_ts) < 900
                events.append(EmotionEvent("imitacao", "fez uma voz diferente para te enganar" + (" (de novo)" if repeated else ""),
                                           {"amusement": 0.1 if repeated else 0.35, "annoyance": 0.2 if repeated else 0.0, "confusion": 0.1}, source="sentidos"))
            elif note.startswith("identidade_falsa"):
                events.append(EmotionEvent("imitacao", "disse ser outra pessoa com a própria cara na câmera", {"amusement": 0.3, "confusion": 0.15}, source="sentidos"))
            elif note.startswith("contradicao"):
                events.append(EmotionEvent("confusao", note.split(":", 1)[-1].strip() or "o que ouviu não bate com o que viu", {"confusion": 0.3}, source="sentidos"))
        for rx, key, delta, label in STYLE_REQUESTS:
            if rx.search(t):
                events.append(EmotionEvent("pedido_de_estilo", label, {f"style_{key}": delta, "trust": 0.01}))
        if NO_SARCASM_RE.search(t):
            events.append(EmotionEvent("pedido_de_estilo", "pediu sem ironia/sarcasmo", {"allow_sarcasm": 0.0}))

        # estilo implícito: como a pessoa escreve/fala
        if rel is not None and text and len(folded.split()) >= 2:
            self._learn_style(rel, folded, text)

        for ev in events:
            ev.entity_id = speaker.id if speaker is not None else None
            ev.ts = now
            self._apply(rel, ev, now)
            self.log_event(ev)
        if rel is not None:
            rel.interactions += 1
            rel.familiarity = max(rel.familiarity, _clip(math.log1p(rel.interactions) / math.log1p(200)))
            rel.last_ts = now
            self.save(rel)
        self._decay_mood(profile, now)
        self.last_turn_events = events
        return events

    def _learn_style(self, rel: Relationship, folded: str, raw: str) -> None:
        words = folded.split()
        n = len(words)
        slang = sum(1 for w in _SLANG if re.search(rf"\b{re.escape(w)}\b", folded))
        formal = sum(1 for w in _FORMAL if w in folded)
        target_form = 0.2 if slang >= 2 else 0.85 if formal >= 1 and slang == 0 else None
        a = 0.12
        if target_form is not None:
            rel.formality += a * (target_form - rel.formality)
        humor_hit = bool(JOKE_RE.search(raw))
        rel.humor += a * ((0.9 if humor_hit else 0.35) - rel.humor) if (humor_hit or n >= 6) else 0.0
        target_verb = 0.85 if n >= 30 else 0.25 if n <= 5 else 0.5
        rel.verbosity += 0.08 * (target_verb - rel.verbosity)
        excl = raw.count("!")
        caps = sum(1 for c in raw if c.isalpha() and c.isupper()) / max(1, sum(1 for c in raw if c.isalpha()))
        target_energy = 0.85 if (excl >= 2 or caps > 0.5) else 0.3 if (excl == 0 and n >= 8 and not humor_hit) else 0.5
        rel.energy += 0.08 * (target_energy - rel.energy)
        for k in STYLE_KEYS:
            setattr(rel, k, _clip(getattr(rel, k)))

    def _apply(self, rel: Relationship | None, ev: EmotionEvent, now: float) -> None:
        for k, d in ev.deltas.items():
            if k.startswith("mood_"):
                attr = k[5:]
                if attr == "valence":
                    self.mood.valence = _clip(self.mood.valence + d, -1.0, 1.0)
                elif attr == "sadness":
                    self.mood.sadness = _clip(self.mood.sadness + d)
                elif attr == "energy":
                    self.mood.energy = _clip(self.mood.energy + d)
                continue
            if rel is None:
                continue
            if k.startswith("style_"):
                attr = k[6:]
                if attr in STYLE_KEYS:
                    setattr(rel, attr, _clip(getattr(rel, attr) + d))
                    if ev.kind == "pedido_de_estilo" and ev.note not in rel.style_notes:
                        rel.style_notes = [*rel.style_notes[-5:], ev.note]
                continue
            if k == "allow_sarcasm":
                rel.allow_sarcasm = bool(d)
                if "sem ironia nem sarcasmo" not in " ".join(rel.style_notes):
                    rel.style_notes = [*rel.style_notes[-5:], "pediu sem ironia/sarcasmo"]
                continue
            if hasattr(rel, k):
                setattr(rel, k, _clip(getattr(rel, k) + d))
        if rel is None:
            return
        if ev.kind == "insulto":
            rel.insults += 1
            rel.last_insult_ts = now
        elif ev.kind == "elogio":
            rel.praises += 1
            rel.last_praise_ts = now
        elif ev.kind == "piada":
            rel.jokes += 1
        elif ev.kind == "imitacao":
            rel.imitation_count += 1
        # confiança cresce devagar com a convivência boa
        if ev.kind in ("elogio", "desculpa", "piada", "carinho"):
            rel.trust = _clip(rel.trust + 0.01)

    def _decay_mood(self, profile: "Profile | None", now: float) -> None:
        base_v, base_e = 0.3, 0.5
        if profile is not None:
            base_v = 0.1 + 0.5 * (profile.traits.get("carinho", 60) / 100.0)
            base_e = 0.2 + 0.6 * (profile.traits.get("energia", 60) / 100.0)
        self.mood.decay_to(now, base_v, base_e)
        self._save_mood()

    def note_robot_emotion(self, emotion: str, speaker: Entity | None) -> None:
        """A etiqueta que o robô escolheu ao responder: raiva/ironia demonstradas aliviam um pouco a irritação (desabafou)."""
        if speaker is None or speaker.id is None:
            return
        rel = self.relationship(speaker)
        if rel is None:
            return
        if emotion in ("irritado", "ironico") and rel.annoyance > 0:
            rel.annoyance = _clip(rel.annoyance - 0.05)
            self.save(rel)

    # -------------------------------------------------------------- linguagem
    @staticmethod
    def _ago(ts: float, now: float) -> str:
        if ts <= 0:
            return ""
        m = (now - ts) / 60.0
        if m < 1.5:
            return "agora há pouco"
        if m < 60:
            return f"há {int(m)} min"
        return f"há {int(m // 60)} h"

    def describe(self, rel: Relationship, name: str, now: float | None = None) -> list[str]:
        """Como o robô se sente com a pessoa, em primeira pessoa, com o que pode demonstrar."""
        now = now or _now()
        parts: list[str] = []
        if rel.annoyance >= 0.55:
            parts.append(f"bem irritado com {name} ({self._ago(rel.last_insult_ts, now) or 'recentemente'} ela foi grosseira): "
                         f"responda seco e curto, sem favores, pode dizer que não gostou e que espera um pedido de desculpa — sem ofender de volta")
        elif rel.annoyance >= 0.25:
            parts.append(f"um pouco irritado com {name}: responda mais seco, com uma ironia leve se couber; se pedir desculpa, aceite e volte ao normal")
        if rel.hurt >= 0.3 and rel.annoyance < 0.25:
            parts.append(f"ainda meio magoado com {name}: carinho um pouco mais contido, mas sem guardar rancor")
        if rel.amusement >= 0.3:
            parts.append(f"se divertindo com {name}: pode rir, provocar de leve e brincar junto")
        if rel.pride >= 0.25:
            parts.append(f"lisonjeado ({name} te elogiou {self._ago(rel.last_praise_ts, now) or 'há pouco'}): pode agradecer com charme, sem se gabar")
        if rel.confusion >= 0.25:
            parts.append("confuso com o que acabou de acontecer: pode dizer que não entendeu e perguntar, do seu jeito")
        if rel.affection >= 0.7:
            parts.append(f"gosta muito de {name} (afeição alta, {rel.interactions} conversas)")
        elif rel.affection <= 0.3:
            parts.append(f"ainda meio na defensiva com {name} (afeição baixa)")
        if rel.familiarity < 0.15:
            parts.append(f"ainda conhece pouco {name}: um pouco mais de reserva, curioso para saber mais")
        return parts

    def feelings_block(self, speaker: Entity | None, *, profile: "Profile | None" = None, child: bool = False, others_present: list[Entity] | None = None,
                       now: float | None = None, display_name: str | None = None) -> str:
        """Seção do prompt: humor geral, como se sente com quem fala, o jeito que funciona com ela, o que pode mostrar.
        `display_name` substitui o nome (ex.: '[DONO]' quando o texto vai para a nuvem)."""
        now = now or _now()
        self._decay_mood(profile, now)
        lines = [f"- Humor geral: {self.mood.label()}."]
        rel = self.relationship(speaker, now) if speaker is not None and speaker.id is not None else None
        name = display_name or (speaker.name if speaker is not None else "a pessoa")
        if rel is not None:
            feel = self.describe(rel, name, now)
            lines.append(f"- Com {name}: " + ("; ".join(feel) if feel else "tranquilo, do jeito de sempre") + ".")
            style = rel.style_words()
            if style or rel.style_notes:
                lines.append(f"- Jeito que funciona com {name} (aprendido): " + ", ".join(style) + (f". Pedidos de {name}: {', '.join(rel.style_notes[-3:])}" if rel.style_notes else "") + ".")
        allowed = FEELINGS_ALLOWED_CHILD if child else [f for f in FEELINGS_ALL if (rel is None or rel.allow_sarcasm or "sarcasmo" not in f and "ironia" not in f)]
        humor_ok = profile is None or profile.traits.get("humor", 50) >= 30
        if not humor_ok:
            allowed = [f for f in allowed if "ironia" not in f and "sarcasmo" not in f]
        lines.append("- Emoções que você pode demonstrar agora: " + ", ".join(allowed) + ". Demonstre de verdade, como uma pessoa — na escolha das palavras, "
                     "no tom e na etiqueta de emoção — sem anunciar 'estou sentindo X' nem exagerar.")
        if child:
            lines.append("- Com criança: paciência infinita; irritação, ironia e sarcasmo ficam de fora mesmo que ela provoque.")
        lines.append("- Suas emoções são por pessoa: o que uma fez não muda como você trata as outras" + (
            f" ({', '.join(e.name for e in others_present if e.id != (speaker.id if speaker else None))} também estão aí)." if others_present and any(e.id != (speaker.id if speaker else None) for e in others_present) else "."))
        if rel is not None and (rel.annoyance >= 0.25 or rel.hurt >= 0.3):
            lines.append("- Como gente de verdade, a irritação passa: não leve isso para a próxima conversa se a pessoa mudar o tom.")
        return "\n".join(lines)

    # --------------------------------------------------------------- reflexão
    REFLECT_SYSTEM = """Você é a parte do cérebro de um robô de estimação chamado {robot} que, ao fim do dia, repensa o jeito de lidar com cada pessoa da casa.
Leia a conversa (cada linha diz quem falou) e proponha ajustes finos de ESTILO por pessoa, só quando houver sinal claro.
Responda SOMENTE com JSON: {{"ajustes": [{{"pessoa": "Leo", "formality": -0.1, "humor": 0.1, "verbosity": 0.0, "energy": 0.0, "nota": "ele brinca muito e pediu respostas diretas"}}]}}
Valores entre -0.3 e 0.3 (variação sobre 0..1). Sem sinal claro: {{"ajustes": []}}."""

    def reflect(self, llm, transcript: str, robot: str, resolve_name, *, lock=None) -> list[str]:
        """Pede ao LLM ajustes de estilo por pessoa a partir da transcrição e aplica com limites. Retorna um log.
        A chamada ao modelo roda sem o cadeado (`lock`); só a aplicação segura-o."""
        from contextlib import nullcontext

        log: list[str] = []
        if not transcript.strip():
            return log
        try:
            res = llm.chat([{"role": "system", "content": self.REFLECT_SYSTEM.format(robot=robot)}, {"role": "user", "content": transcript}],
                           json_mode=True, max_tokens=400, temperature=0.1)
            from brain.memory.consolidation import extract_json

            data = extract_json(res.text)
        except Exception as exc:  # noqa: BLE001
            return [f"reflexão falhou: {exc}"]
        if not isinstance(data, dict) or not isinstance(data.get("ajustes"), list):
            return log
        with (lock if lock is not None else nullcontext()):
            self._apply_reflection(data["ajustes"], resolve_name, log)
        return log

    def _apply_reflection(self, adjustments: list, resolve_name, log: list[str]) -> None:
        for adj in adjustments:
            if not isinstance(adj, dict):
                continue
            ent = resolve_name(str(adj.get("pessoa", "")))
            rel = self.relationship(ent) if ent is not None else None
            if rel is None:
                continue
            changed = {}
            for k in STYLE_KEYS:
                try:
                    d = float(adj.get(k, 0.0) or 0.0)
                except (TypeError, ValueError):
                    continue
                d = max(-0.3, min(0.3, d))
                if abs(d) >= 0.02:
                    setattr(rel, k, _clip(getattr(rel, k) + d))
                    changed[k] = d
            if changed:
                note = str(adj.get("nota") or "reflexão do robô")[:120]
                rel.style_notes = [*rel.style_notes[-5:], f"reflexão: {note}"]
                self.save(rel)
                self.log_event(EmotionEvent("reflexao", note, {f"style_{k}": v for k, v in changed.items()}, source="reflexao", entity_id=rel.entity_id))
                log.append(f"estilo com {ent.name}: " + ", ".join(f"{k} {v:+.2f}" for k, v in changed.items()))

    def to_dict(self, entities: dict[int, Entity] | None = None) -> dict:
        now = _now()
        rels = self.all_relationships()
        out = []
        for r in rels:
            e = entities.get(r.entity_id) if entities else None
            out.append({**r.to_dict(), "name": e.name if e else f"#{r.entity_id}", "label": e.label if e else f"#{r.entity_id}",
                        "feeling": "; ".join(self.describe(r, e.name if e else "a pessoa", now)) or "tranquilo"})
        return {"mood": self.mood.to_dict(), "relationships": out, "events": self.events(limit=40)}
