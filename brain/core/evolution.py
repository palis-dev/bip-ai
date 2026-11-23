"""Auto-evolução: o robô olha para si mesmo, propõe mudanças pequenas no próprio jeito e as aplica
quando acha que isso o deixa mais parecido com gente e mais adaptado à casa — sem travar a conversa.

Como funciona (um *ciclo*, rodando numa thread própria, fora do caminho do turno):

    observar  → `Snapshot`: evidências da janela desde o último ciclo (log dos turnos, episódios,
                eventos emocionais, sentimento percebido, interrupções, ambiente/rotina)
    propor    → `Proposal`s de duas fontes: regras baratas e determinísticas (sempre) e, se houver
                modelo local, uma auto-revisão em JSON (opcional)
    decidir   → `Policy`: travas do dono, corredor em torno do que o dono definiu, limite por dia,
                cooldown por chave, confiança mínima (abaixo dela a proposta fica *pendente* no painel)
    aplicar   → idempotente: cada mudança tem um id derivado de (chave, direção, janela); aplicar o
                mesmo ciclo duas vezes não muda nada duas vezes. Perfil via `Agent.set_profile`,
                estilo por pessoa via `EmotionEngine`, princípios e regras de ambiente no `SelfModel`
    avaliar   → mudanças aplicadas carregam a métrica que queriam melhorar e o valor de antes; alguns
                turnos depois o ciclo compara e, se piorou, **reverte** (também idempotente)

O que é mutável: humanidade, tamanho das respostas, inteligência (viés local × nuvem), os cinco traços,
o estilo aprendido com cada pessoa, *princípios* (frases curtas que entram no prompt: "Varie o jeito de
começar as respostas") e *regras de ambiente* (quando <condições> → ajustes: "à noite, voz baixa e
respostas curtas"). O que nunca muda sozinho: voz, preset de personalidade, restrições parentais,
privacidade e as travas que o dono colocar no painel.
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from brain.core.scheduler import Priority
from brain.memory.store import fold_text
from brain.profile import TRAITS, Profile

from .environment import EnvironmentState

if TYPE_CHECKING:
    from brain.config import Settings
    from brain.llm.client import ChatClient

    from .agent import Agent

META_KEY = "self_model"
CYCLE_LOCK_WAIT_S = 0.0

GOALS = {"humano": "parecer gente de verdade", "ambiente": "adaptar-se ao ambiente e às pessoas", "desempenho": "responder bem e rápido"}

PROFILE_KEYS = ("humanity", "verbosity", "intelligence", *[f"traits.{t}" for t in TRAITS])
KEY_PT = {
    "humanity": "humanidade", "verbosity": "tamanho das respostas", "intelligence": "inteligência",
    "traits.curiosidade": "curiosidade", "traits.carinho": "carinho", "traits.humor": "humor", "traits.energia": "energia", "traits.calma": "calma",
    "principle": "princípio", "rule": "regra de ambiente", "person": "estilo por pessoa",
}
LOCKABLE = {
    "humanity": "humanidade", "verbosity": "tamanho das respostas", "intelligence": "inteligência", "traits": "traços de personalidade",
    "principles": "princípios aprendidos", "rules": "regras de ambiente", "people": "estilo por pessoa",
}
# métricas: menor é melhor (True) ou maior é melhor (False)
METRIC_LOWER_IS_BETTER = {
    "neutral_ratio": True, "reply_ratio": True, "repetition": True, "interruptions_rate": True, "bad_ratio": True, "latency_p50": True,
    "question_ratio_excess": True, "people_negative": True, "escalation_ratio": True,
    "feedback_score": False, "people_valence": False, "emotion_diversity": False,
}
RULE_FLAGS = ("dark", "quiet", "noisy", "alone", "busy", "late", "children", "bright")


def _now() -> float:
    return time.time()


def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or _now(), tz=timezone.utc).isoformat(timespec="seconds")


def _slug(text: str, n: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold_text(text)).strip("-")[:n]


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


# ============================================================================ modelo de si
@dataclass
class ContextRule:
    """Quando o ambiente bate com `when`, o jeito do robô muda por `adjust` (deltas do perfil) e `note` entra no prompt."""

    id: str
    when: dict[str, Any]  # {"period": "noite"} | {"dark": True, "quiet": True} | {"children": True} | {"busy": True} | {"noisy": True}
    adjust: dict[str, int]  # {"verbosity": -10, "traits.energia": -20}
    note: str  # frase para o prompt
    reason: str = ""
    ts: float = field(default_factory=_now)
    hits: int = 0
    enabled: bool = True
    source: str = "regra"

    def matches(self, st: EnvironmentState) -> bool:
        if not self.enabled or not self.when:
            return False
        for k, v in self.when.items():
            if k == "period":
                if st.period != v:
                    return False
            elif k == "tags":
                if not set(v) <= set(st.tags()):
                    return False
            elif k == "children":
                if (st.children > 0) != bool(v):
                    return False
            elif k in RULE_FLAGS:
                if bool(getattr(st, k)) != bool(v):
                    return False
            else:
                return False
        return True

    def when_text(self) -> str:
        parts = []
        for k, v in self.when.items():
            if k == "period":
                parts.append(f"de {v}")
            elif k == "tags":
                parts.append(", ".join(v))
            else:
                name = {"dark": "sala escura", "quiet": "casa quieta", "noisy": "ambiente barulhento", "alone": "uma pessoa só", "busy": "várias pessoas",
                        "late": "tarde da noite", "children": "criança por perto", "bright": "sala clara"}.get(k, k)
                parts.append(name if v else f"sem {name}")
        return " e ".join(parts) or "sempre"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["when_text"] = self.when_text()
        d["adjust_text"] = ", ".join(f"{KEY_PT.get(k, k)} {v:+d}" for k, v in self.adjust.items())
        return d

    @classmethod
    def from_dict(cls, d: dict) -> ContextRule:
        return cls(id=str(d.get("id") or _slug(json.dumps(d.get("when", {}), sort_keys=True))), when=dict(d.get("when") or {}),
                   adjust={k: int(v) for k, v in (d.get("adjust") or {}).items()}, note=str(d.get("note") or ""), reason=str(d.get("reason") or ""),
                   ts=float(d.get("ts") or _now()), hits=int(d.get("hits") or 0), enabled=bool(d.get("enabled", True)), source=str(d.get("source") or "regra"))


@dataclass
class SelfModel:
    """Os fundamentos mutáveis do robô (além do perfil): o que ele aprendeu sobre o próprio jeito."""

    principles: list[dict] = field(default_factory=list)  # {"id","text","reason","ts","source"}
    rules: list[ContextRule] = field(default_factory=list)
    locks: list[str] = field(default_factory=list)  # chaves de LOCKABLE
    anchors: dict[str, int] = field(default_factory=dict)  # valores do perfil definidos pelo dono (centro do corredor)
    cycles: int = 0
    last_cycle_ts: float = 0.0
    last_turn_id: int = 0  # fim da última janela observada
    counters_seen: dict[str, int] = field(default_factory=dict)
    MAX_PRINCIPLES = 8

    # ------------------------------------------------------------- persistência
    @classmethod
    def load(cls, store) -> SelfModel:
        raw = store.get_meta(META_KEY)
        if not raw:
            return cls()
        try:
            d = json.loads(raw)
            m = cls(principles=list(d.get("principles") or []), rules=[ContextRule.from_dict(r) for r in d.get("rules") or []],
                    locks=list(d.get("locks") or []), anchors={k: int(v) for k, v in (d.get("anchors") or {}).items()},
                    cycles=int(d.get("cycles") or 0), last_cycle_ts=float(d.get("last_cycle_ts") or 0.0), last_turn_id=int(d.get("last_turn_id") or 0),
                    counters_seen={k: int(v) for k, v in (d.get("counters_seen") or {}).items()})
            return m
        except (json.JSONDecodeError, TypeError, ValueError):
            return cls()

    def save(self, store) -> None:
        d = {"principles": self.principles, "rules": [asdict(r) for r in self.rules], "locks": self.locks, "anchors": self.anchors,
             "cycles": self.cycles, "last_cycle_ts": self.last_cycle_ts, "last_turn_id": self.last_turn_id, "counters_seen": self.counters_seen}
        store.set_meta(META_KEY, json.dumps(d, ensure_ascii=False))

    # ------------------------------------------------------------------ uso
    def is_locked(self, key: str) -> bool:
        if key.startswith("profile."):
            key = key[len("profile."):]
        if key.startswith("traits."):
            return "traits" in self.locks
        if key.startswith("person"):
            return "people" in self.locks
        if key == "principle":
            return "principles" in self.locks
        if key == "rule":
            return "rules" in self.locks
        return key in self.locks

    def adjustments(self, st: EnvironmentState | None) -> tuple[dict[str, int], list[str]]:
        """Deltas do perfil e frases das regras que batem com o ambiente de agora."""
        deltas: dict[str, int] = {}
        notes: list[str] = []
        if st is None:
            return deltas, notes
        for r in self.rules:
            if r.matches(st):
                for k, v in r.adjust.items():
                    deltas[k] = int(_clamp(deltas.get(k, 0) + v, -40, 40))
                if r.note:
                    notes.append(r.note)
        return deltas, notes

    def mark_hits(self, st: EnvironmentState | None) -> None:
        """Conta uma conversa em que cada regra valeu (uma vez por turno, chamado pelo agente)."""
        if st is None:
            return
        for r in self.rules:
            if r.matches(st):
                r.hits += 1

    def add_principle(self, text: str, reason: str = "", source: str = "regra") -> dict | None:
        text = text.strip().rstrip(".") + "."
        pid = _slug(text)
        if any(p["id"] == pid for p in self.principles):
            return None
        item = {"id": pid, "text": text, "reason": reason, "ts": _now(), "source": source}
        self.principles.append(item)
        if len(self.principles) > self.MAX_PRINCIPLES:  # os do dono ficam; sai o mais antigo aprendido
            for i, p in enumerate(self.principles):
                if p.get("source") != "dono":
                    del self.principles[i]
                    break
            else:
                del self.principles[0]
        return item

    def remove_principle(self, pid: str) -> bool:
        n = len(self.principles)
        self.principles = [p for p in self.principles if p["id"] != pid]
        return len(self.principles) < n

    def add_rule(self, rule: ContextRule) -> bool:
        if any(r.id == rule.id for r in self.rules):
            return False
        self.rules.append(rule)
        return True

    def remove_rule(self, rid: str) -> bool:
        n = len(self.rules)
        self.rules = [r for r in self.rules if r.id != rid]
        return len(self.rules) < n

    def block(self, st: EnvironmentState | None, *, names: bool = True) -> str:
        """Seção do prompt: princípios aprendidos + ambiente de agora com as regras que valem."""
        lines = [f"- {p['text']}" for p in self.principles]
        if st is not None:
            _, notes = self.adjustments(st)
            env = f"- Ambiente agora: {st.describe(names=names)}."
            if notes:
                env += " " + " ".join(n.rstrip(".") + "." for n in notes)
            lines.append(env)
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"principles": self.principles, "rules": [r.to_dict() for r in self.rules], "locks": self.locks, "lockable": LOCKABLE,
                "anchors": self.anchors, "cycles": self.cycles, "last_cycle_ts": self.last_cycle_ts, "last_turn_id": self.last_turn_id}


# ============================================================================ evidências
@dataclass
class Snapshot:
    """Métricas da janela observada (desde o último ciclo)."""

    window: str = ""
    first_turn_id: int = 0
    last_turn_id: int = 0
    turns: int = 0
    voice_turns: int = 0
    routes: dict[str, int] = field(default_factory=dict)
    latency_p50: float = 0.0
    latency_cloud_p50: float = 0.0
    feedback_good: int = 0
    feedback_bad: int = 0
    escalations: int = 0
    emotions: dict[str, int] = field(default_factory=dict)
    neutral_ratio: float = 0.0
    emotion_diversity: int = 0
    user_len: float = 0.0
    reply_len: float = 0.0
    reply_ratio: float = 1.0
    question_ratio: float = 0.0
    openers: list[tuple[str, int]] = field(default_factory=list)
    opener_counts: dict[str, int] = field(default_factory=dict)
    robot_utterances: int = 0
    repetition: float = 0.0  # participação do começo mais repetido
    affect_samples: int = 0
    speakers: int = 0
    interruptions: int = 0
    late_share: float = 0.0
    hours: dict[int, int] = field(default_factory=dict)
    people_valence: float = 0.0
    people_negative: float = 0.0  # participação de estados negativos percebidos
    insults: int = 0
    praises: int = 0
    jokes: int = 0
    apologies: int = 0
    env_dark: float = 0.0
    env_quiet: float = 0.0
    env_noisy: float = 0.0
    env_children: float = 0.0
    env_alone: float = 0.0
    env_people: float = 0.0
    env_now: dict = field(default_factory=dict)
    ts: float = field(default_factory=_now)

    # ------------------------------------------------------------ derivados
    @property
    def bad_ratio(self) -> float:
        n = self.feedback_good + self.feedback_bad
        return self.feedback_bad / n if n else 0.0

    @property
    def feedback_score(self) -> float:
        n = self.feedback_good + self.feedback_bad
        return (self.feedback_good - self.feedback_bad) / n if n else 0.0

    @property
    def interruptions_rate(self) -> float:
        return self.interruptions / self.turns if self.turns else 0.0

    @property
    def escalation_ratio(self) -> float:
        return self.escalations / self.turns if self.turns else 0.0

    @property
    def question_ratio_excess(self) -> float:
        return max(0.0, self.question_ratio - 0.6)

    def metric(self, name: str) -> float | None:
        """Valor da métrica nesta janela, ou None quando a janela não tem dados para medi-la
        (sem isso, 'nenhuma avaliação' pareceria 'nenhuma avaliação ruim' e a mudança seria dada como boa)."""
        if name.startswith("repetition:"):  # repetição de um começo específico ("que legal")
            if not self.robot_utterances:
                return None
            return self.opener_counts.get(name.split(":", 1)[1], 0) / self.robot_utterances
        if name in ("people_valence", "people_negative"):
            return float(getattr(self, name)) if self.affect_samples else None
        if name in ("bad_ratio", "feedback_score"):
            return float(getattr(self, name)) if (self.feedback_good + self.feedback_bad) else None
        if name in ("neutral_ratio", "emotion_diversity"):
            return float(getattr(self, name)) if sum(self.emotions.values()) else None
        if name in ("repetition", "question_ratio", "question_ratio_excess"):
            return float(getattr(self, name)) if self.robot_utterances else None
        if name in ("reply_ratio",):
            return float(self.reply_ratio) if (self.reply_len and self.user_len) else None
        if name in ("latency_p50",):
            return float(self.latency_p50) if self.latency_p50 else None
        if name in ("interruptions_rate", "escalation_ratio"):
            return float(getattr(self, name)) if self.turns else None
        return None

    def summary_lines(self) -> list[str]:
        if not self.turns:
            return ["sem conversas novas"]
        lines = [f"{self.turns} falas ({self.voice_turns} por voz) com {self.speakers} pessoa(s); rotas {dict(self.routes)}",
                 f"respostas: {self.reply_len:.0f} palavras em média contra {self.user_len:.0f} da pessoa (razão {self.reply_ratio:.1f}×); "
                 f"{self.question_ratio:.0%} terminam com pergunta",
                 f"emoções expressas: {dict(self.emotions)} ({self.neutral_ratio:.0%} neutras/pensativas; {self.emotion_diversity} diferentes)"]
        if self.openers:
            op, n = self.openers[0]
            lines.append(f"começo mais repetido: '{op}' ({n}× = {self.repetition:.0%})")
        if self.feedback_good or self.feedback_bad:
            lines.append(f"avaliações: {self.feedback_good} boas, {self.feedback_bad} ruins")
        if self.interruptions:
            lines.append(f"{self.interruptions} interrupções enquanto falava")
        lines.append(f"latência local p50 {self.latency_p50:.1f}s" + (f", nuvem {self.latency_cloud_p50:.1f}s" if self.latency_cloud_p50 else "") + f"; {self.escalations} escalações")
        lines.append(f"como as pessoas pareciam: valência média {self.people_valence:+.2f}, {self.people_negative:.0%} de momentos negativos; "
                     f"{self.insults} ofensas, {self.praises} elogios, {self.jokes} risadas, {self.apologies} desculpas")
        lines.append(f"ambiente: {self.late_share:.0%} à noite, {self.env_dark:.0%} escuro, {self.env_quiet:.0%} silêncio, {self.env_noisy:.0%} barulho, "
                     f"{self.env_children:.0%} com criança, {self.env_alone:.0%} uma pessoa só")
        return lines

    def to_dict(self) -> dict:
        d = asdict(self)
        d.update({"bad_ratio": round(self.bad_ratio, 3), "feedback_score": round(self.feedback_score, 3), "interruptions_rate": round(self.interruptions_rate, 3),
                  "escalation_ratio": round(self.escalation_ratio, 3), "summary": self.summary_lines()})
        d["openers"] = [list(o) for o in self.openers]
        d["hours"] = {str(k): v for k, v in self.hours.items()}
        return d


_OPENER_STRIP = re.compile(r"^[\s\W_]+|[\s\W_]+$")
NEGATIVE_AFFECT = {"bravo", "gritando", "triste", "cansado", "ansioso"}


def observe(agent: "Agent", since_turn_id: int, *, counters_seen: dict[str, int] | None = None, limit: int = 400) -> Snapshot:
    """Monta as evidências da janela (turnos com id > since_turn_id). Só leituras; rápido."""
    store = agent.store
    rows = store.turns_after(since_turn_id, limit=limit, routes=("local", "local_think", "cloud", "realtime"))
    snap = Snapshot()
    if not rows:
        snap.last_turn_id = since_turn_id
        snap.env_now = agent.environment.snapshot().to_dict() if getattr(agent, "environment", None) else {}
        return snap
    snap.first_turn_id, snap.last_turn_id = int(rows[0]["id"]), int(rows[-1]["id"])
    snap.window = f"{snap.first_turn_id}-{snap.last_turn_id}"
    snap.turns = len(rows)
    lat_local, lat_cloud = [], []
    emotions: Counter = Counter()
    user_lens, reply_lens = [], []
    speakers: set = set()
    hours: Counter = Counter()
    for r in rows:
        route = r["route"]
        snap.routes[route] = snap.routes.get(route, 0) + 1
        if route == "realtime" or (r["source"] or "") == "voz":
            snap.voice_turns += 1
        if r["latency_s"] is not None and r["latency_s"] > 0:
            (lat_cloud if route == "cloud" else lat_local).append(float(r["latency_s"]))
        if r["feedback"] == "bom":
            snap.feedback_good += 1
        elif r["feedback"] == "ruim":
            snap.feedback_bad += 1
        if r["escalated"]:
            snap.escalations += 1
        if r["emotion"]:
            emotions[r["emotion"]] += 1
        if r["user_len"]:
            user_lens.append(int(r["user_len"]))
        if r["reply_len"]:
            reply_lens.append(int(r["reply_len"]))
        if r["speaker_id"] is not None:
            speakers.add(int(r["speaker_id"]))
        try:
            hours[datetime.fromisoformat(r["ts"]).astimezone().hour] += 1
        except (TypeError, ValueError):
            pass
    snap.latency_p50 = statistics.median(lat_local) if lat_local else 0.0
    snap.latency_cloud_p50 = statistics.median(lat_cloud) if lat_cloud else 0.0
    snap.emotions = dict(emotions)
    n_emo = sum(emotions.values())
    snap.neutral_ratio = (emotions.get("neutro", 0) + emotions.get("pensativo", 0)) / n_emo if n_emo else 0.0
    snap.emotion_diversity = len([e for e, n in emotions.items() if n > 0])
    snap.user_len = statistics.mean(user_lens) if user_lens else 0.0
    snap.reply_len = statistics.mean(reply_lens) if reply_lens else 0.0
    snap.reply_ratio = (snap.reply_len / snap.user_len) if (snap.user_len and snap.reply_len) else 1.0
    snap.speakers = len(speakers)
    snap.hours = dict(hours)
    snap.late_share = sum(n for h, n in hours.items() if h >= 22 or h < 6) / snap.turns if snap.turns else 0.0
    # falas do robô na janela: começos repetidos e perguntas
    eps = store.episodes_between(rows[0]["ts"], rows[-1]["ts"], roles=("robot",))
    openers: Counter = Counter()
    questions = 0
    for e in eps:
        words = _OPENER_STRIP.sub("", e.text).split()
        if words:
            openers[" ".join(w.lower().strip(",.!?…") for w in words[:2])] += 1
        if e.text.rstrip().endswith("?"):
            questions += 1
    if eps:
        snap.robot_utterances = len(eps)
        snap.question_ratio = questions / len(eps)
        snap.openers = [(op, n) for op, n in openers.most_common(3) if n >= 2]
        snap.opener_counts = dict(openers.most_common(12))
        snap.repetition = (openers.most_common(1)[0][1] / len(eps)) if openers else 0.0
    # como as pessoas estavam (sentimento percebido) e o que fizeram com o robô (eventos emocionais)
    first_ts = datetime.fromisoformat(rows[0]["ts"]).timestamp()
    aff = [h for h in list(getattr(agent.affect, "history", [])) if h.get("ts", 0) >= first_ts]
    if aff:
        snap.affect_samples = len(aff)
        snap.people_valence = statistics.mean(h.get("valence", 0.0) for h in aff)
        snap.people_negative = sum(1 for h in aff if h.get("label") in NEGATIVE_AFFECT) / len(aff)
    if getattr(agent, "emotion", None) is not None:
        try:
            evs = agent.emotion.events(None, limit=400)
        except TypeError:
            evs = []
        for ev in evs:
            try:
                ts = datetime.fromisoformat(ev["ts"]).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if ts < first_ts:
                continue
            kind = ev.get("kind")
            if kind == "insulto":
                snap.insults += 1
            elif kind == "elogio":
                snap.praises += 1
            elif kind == "piada":
                snap.jokes += 1
            elif kind == "desculpa":
                snap.apologies += 1
    # interrupções (contadores vivos do agente)
    counters = getattr(agent, "counters", {})
    seen = counters_seen or {}
    snap.interruptions = max(0, int(counters.get("interrupcoes", 0)) - int(seen.get("interrupcoes", 0)))
    # ambiente: rotina das horas em que houve conversa, ponderada pelos turnos
    env = getattr(agent, "environment", None)
    if env is not None:
        rows_env = {r["hour"]: r for r in env.routine_summary() if r.get("n")}
        tot = 0
        acc = Counter()
        for h, n in hours.items():
            r = rows_env.get(h)
            if not r:
                continue
            tot += n
            for k in ("dark", "quiet", "noisy", "children", "alone", "people"):
                acc[k] += n * float(r.get(k, 0.0))
        if tot:
            snap.env_dark, snap.env_quiet, snap.env_noisy = acc["dark"] / tot, acc["quiet"] / tot, acc["noisy"] / tot
            snap.env_children, snap.env_alone, snap.env_people = acc["children"] / tot, acc["alone"] / tot, acc["people"] / tot
        snap.env_now = env.snapshot().to_dict()
    return snap


# ============================================================================ propostas
@dataclass
class Proposal:
    key: str  # profile.<campo> | principle | rule | person:<id>.<campo>
    change: Any  # int (delta) | str (texto do princípio) | dict (regra) | float
    reason: str
    evidence: list[str]
    confidence: float
    goal: str = "humano"
    metric: str | None = None
    source: str = "regra"
    label: str = ""

    def direction(self) -> str:
        if isinstance(self.change, (int, float)):
            return "+" if self.change > 0 else "-"
        if isinstance(self.change, dict):
            return _slug(json.dumps(self.change.get("when", {}), sort_keys=True), 24)
        return _slug(str(self.change), 24)

    def change_id(self, window: str) -> str:
        return hashlib.sha1(f"{self.key}|{self.direction()}|{window}".encode()).hexdigest()[:12]

    def to_dict(self) -> dict:
        return {**asdict(self), "label": self.label or self.key}


def propose_rules(snap: Snapshot, profile: Profile, model: SelfModel, *, cloud_available: bool, min_turns: int) -> list[Proposal]:
    """Heurísticas baratas e explicáveis. Cada uma diz qual métrica quer melhorar."""
    out: list[Proposal] = []
    if snap.turns < min_turns:
        return out
    ev_base = [f"janela {snap.window}: {snap.turns} falas"]

    # 1. fala demais em relação à pessoa → parece palestra; pior se foi interrompido ou avaliado mal
    if snap.reply_ratio >= 3.0 and snap.reply_len >= 18 and profile.verbosity > 10:
        pressure = snap.interruptions + snap.feedback_bad
        conf = min(0.95, 0.5 + 0.08 * (snap.reply_ratio - 3.0) + 0.12 * pressure)
        out.append(Proposal("profile.verbosity", -10, "responde muito mais longo do que as pessoas falam; gente conversa em frases parecidas",
                            ev_base + [f"razão de tamanho {snap.reply_ratio:.1f}× ({snap.reply_len:.0f} vs {snap.user_len:.0f} palavras)"]
                            + ([f"{snap.interruptions} interrupções"] if snap.interruptions else []) + ([f"{snap.feedback_bad} avaliações ruins"] if snap.feedback_bad else []),
                            conf, "humano", "reply_ratio", label="respostas mais curtas"))
    # 2. interrompido com frequência → encurtar
    elif snap.interruptions_rate >= 0.25 and snap.interruptions >= 2 and profile.verbosity > 10:
        out.append(Proposal("profile.verbosity", -10, "as pessoas interrompem antes de ele terminar: está falando demais",
                            ev_base + [f"{snap.interruptions} interrupções em {snap.turns} falas"], min(0.9, 0.55 + 0.1 * snap.interruptions), "humano",
                            "interruptions_rate", label="respostas mais curtas"))
    # 3. respostas curtíssimas para pessoas que escrevem bastante
    if snap.reply_len and snap.reply_len < 7 and snap.user_len >= 18 and snap.feedback_bad >= 1 and profile.verbosity < 90:
        out.append(Proposal("profile.verbosity", 10, "as pessoas falam bastante e ele responde quase monossilábico; soa desinteressado",
                            ev_base + [f"{snap.reply_len:.0f} palavras de resposta para {snap.user_len:.0f} da pessoa", f"{snap.feedback_bad} avaliações ruins"],
                            0.6, "humano", "feedback_score", label="respostas um pouco mais completas"))
    # 4. quase sempre [neutro]/[pensativo] → cara de máquina
    if snap.neutral_ratio >= 0.6 and sum(snap.emotions.values()) >= min_turns and profile.humanity < 90:
        out.append(Proposal("profile.humanity", 10, "quase não demonstra emoção nas respostas; gente reage",
                            ev_base + [f"{snap.neutral_ratio:.0%} das respostas neutras/pensativas", f"só {snap.emotion_diversity} emoções diferentes"],
                            min(0.9, 0.5 + snap.neutral_ratio * 0.5), "humano", "neutral_ratio", label="mais expressivo"))
    # 5. começa sempre igual → princípio anti-repetição
    if snap.openers and snap.openers[0][1] >= 3 and snap.repetition >= 0.3:
        op, n = snap.openers[0]
        out.append(Proposal("principle", f"Não comece as respostas sempre com '{op}' — varie o jeito de reagir ao que ouve",
                            "repete o mesmo começo de frase; soa gravado", ev_base + [f"'{op}' abriu {n} respostas ({snap.repetition:.0%})"],
                            min(0.9, 0.55 + 0.1 * n), "humano", f"repetition:{op}", label=f"variar o começo ('{op}')"))
    # 6. pergunta demais (entrevista) / de menos
    if snap.question_ratio >= 0.8 and snap.turns >= min_turns + 2 and profile.traits["curiosidade"] > 20:
        out.append(Proposal("profile.traits.curiosidade", -15, "termina quase toda resposta com pergunta; parece entrevista",
                            ev_base + [f"{snap.question_ratio:.0%} das respostas terminam com pergunta"], 0.65, "humano", "question_ratio_excess", label="perguntar menos"))
    elif snap.question_ratio <= 0.1 and snap.user_len and snap.user_len < 8 and snap.turns >= min_turns + 2 and profile.traits["curiosidade"] < 80 and profile.humanity >= 45:
        out.append(Proposal("profile.traits.curiosidade", 10, "as pessoas respondem curto e ele nunca puxa assunto; uma pergunta de vez em quando mantém a conversa viva",
                            ev_base + [f"{snap.question_ratio:.0%} de perguntas; falas das pessoas com {snap.user_len:.0f} palavras"], 0.55, "humano", "people_valence",
                            label="puxar mais assunto"))
    # 7. nuvem: avaliações ruins no local ou muitas escalações → inteligência um pouco maior (se houver nuvem e o dono não desligou)
    if cloud_available and profile.allows_cloud and profile.intelligence < 95:
        if snap.feedback_bad >= 2 and snap.routes.get("cloud", 0) < snap.turns * 0.5:
            out.append(Proposal("profile.intelligence", 10, "respostas locais foram avaliadas mal; vale pedir mais ajuda à nuvem",
                                ev_base + [f"{snap.feedback_bad} avaliações ruins", f"rotas {dict(snap.routes)}"], 0.6, "desempenho", "bad_ratio", label="usar mais a nuvem"))
        elif snap.escalation_ratio >= 0.3 and snap.escalations >= 2:
            out.append(Proposal("profile.intelligence", 10, "o cérebro local pede ajuda com frequência; melhor rotear direto",
                                ev_base + [f"{snap.escalations} escalações em {snap.turns} falas"], 0.6, "desempenho", "escalation_ratio", label="usar mais a nuvem"))
    # 8. lento demais → respostas menores ajudam o modelo pequeno
    if snap.latency_p50 >= 12.0 and profile.verbosity > 25 and not any(p.key == "profile.verbosity" for p in out):
        out.append(Proposal("profile.verbosity", -10, "a resposta local demora; textos menores saem mais rápido e a conversa não trava",
                            ev_base + [f"latência local p50 {snap.latency_p50:.1f}s"], 0.6, "desempenho", "latency_p50", label="respostas mais curtas (velocidade)"))
    # 9. ambiente: noite/escuro/silêncio → regra contextual
    if (snap.late_share >= 0.6 or (snap.env_dark >= 0.5 and snap.env_quiet >= 0.5)) and snap.turns >= min_turns:
        when = {"late": True} if snap.late_share >= 0.6 else {"dark": True, "quiet": True}
        out.append(Proposal("rule", {"when": when, "adjust": {"traits.energia": -20, "verbosity": -10},
                                     "note": "É tarde e a casa está quieta: fale mais baixo, mais devagar e mais curto, sem exclamações"},
                            "as conversas acontecem à noite com a casa quieta; gente baixa o tom nessa hora",
                            ev_base + [f"{snap.late_share:.0%} das falas à noite", f"{snap.env_dark:.0%} escuro, {snap.env_quiet:.0%} silêncio"], 0.7, "ambiente",
                            "people_valence", label="à noite, mais calmo e curto"))
    # 10. ambiente barulhento
    if snap.env_noisy >= 0.5 and snap.turns >= min_turns:
        out.append(Proposal("rule", {"when": {"noisy": True}, "adjust": {"verbosity": -10},
                                     "note": "Ambiente barulhento: frases curtas e claras; confirme se entendeu antes de responder"},
                            "a casa costuma estar barulhenta quando conversam", ev_base + [f"{snap.env_noisy:.0%} das falas com barulho de fundo"], 0.6, "ambiente",
                            "people_valence", label="com barulho, curto e claro"))
    # 11. muita gente ao mesmo tempo
    if snap.env_people >= 2.5 and snap.turns >= min_turns:
        out.append(Proposal("rule", {"when": {"busy": True}, "adjust": {"verbosity": -10, "traits.humor": 10},
                                     "note": "Com várias pessoas: respostas curtas, chame as pessoas pelo nome e inclua quem está quieto"},
                            "as conversas costumam ser em grupo", ev_base + [f"{snap.env_people:.1f} pessoas em média"], 0.6, "ambiente", "people_valence",
                            label="em grupo, curto e inclusivo"))
    # 12. criança por perto com frequência → mais energia e brincadeira (o modo criança cuida do resto)
    if snap.env_children >= 0.5 and snap.turns >= min_turns:
        out.append(Proposal("rule", {"when": {"children": True}, "adjust": {"traits.energia": 10, "traits.humor": 10},
                                     "note": "Tem criança por perto: mais brincadeira e energia, frases simples"},
                            "crianças participam das conversas com frequência", ev_base + [f"{snap.env_children:.0%} das falas com criança presente"], 0.6, "ambiente",
                            "people_valence", label="com criança, mais brincalhão"))
    # 13. as pessoas andam negativas com ele (sem ofensas nem gritos registrados) → mais carinho/calma
    if snap.people_negative >= 0.4 and snap.turns >= min_turns and snap.insults == 0 and profile.traits["carinho"] < 85:
        out.append(Proposal("profile.traits.carinho", 10, "as pessoas parecem tensas nas conversas; um pouco mais de acolhimento ajuda",
                            ev_base + [f"{snap.people_negative:.0%} de momentos negativos percebidos", f"valência média {snap.people_valence:+.2f}"], 0.55, "humano",
                            "people_negative", label="mais acolhedor"))
    return out


_LLM_PROMPT = """Você é o módulo de auto-evolução do robô {robot}. Metas: (1) parecer gente de verdade na conversa; (2) adaptar-se ao ambiente e às pessoas da casa — sem perder a essência que o dono definiu.

## Evidências da última janela
{evidence}

## Como o robô é hoje
- perfil: humanidade {humanity}, tamanho das respostas {verbosity}, inteligência {intelligence}, traços {traits}
- princípios já aprendidos: {principles}
- regras de ambiente: {rules}
- estilo por pessoa: {people}

## Tarefa
Proponha NO MÁXIMO 3 mudanças pequenas, só com evidência clara acima (se não houver, devolva lista vazia). Chaves permitidas:
- "profile.humanity" | "profile.verbosity" | "profile.intelligence" | "profile.traits.curiosidade" | "profile.traits.carinho" | "profile.traits.humor" | "profile.traits.energia" | "profile.traits.calma": "mudanca" = delta inteiro entre -15 e 15
- "principle": "mudanca" = uma frase curta e concreta sobre o jeito de conversar (comece com verbo: "Varie…", "Evite…", "Quando…")
- "rule": "mudanca" = {{"when": {{"period": "noite"}} ou {{"late": true}} ou {{"dark": true, "quiet": true}} ou {{"children": true}} ou {{"busy": true}} ou {{"noisy": true}}, "adjust": {{"verbosity": -10}}, "note": "frase para o prompt"}}
Cada proposta: {{"chave", "mudanca", "motivo" (1 frase, cite a evidência), "confianca" (0..1), "meta": "humano"|"ambiente"|"desempenho"}}.
Responda SÓ com JSON: {{"propostas": [...]}}"""


def propose_llm(llm: "ChatClient", snap: Snapshot, profile: Profile, model: SelfModel, robot: str, people_styles: list[str]) -> list[Proposal]:
    """Auto-revisão pelo modelo local (JSON). Tudo que vier é validado e limitado antes de virar proposta."""
    prompt = _LLM_PROMPT.format(
        robot=robot, evidence="\n".join(f"- {line}" for line in snap.summary_lines()),
        humanity=profile.humanity, verbosity=profile.verbosity, intelligence=profile.intelligence, traits=json.dumps(profile.traits, ensure_ascii=False),
        principles="; ".join(p["text"] for p in model.principles) or "nenhum", rules="; ".join(f"{r.when_text()} → {r.note}" for r in model.rules) or "nenhuma",
        people="; ".join(people_styles) or "nada aprendido ainda")
    res = llm.chat([{"role": "system", "content": "Você responde apenas JSON válido."}, {"role": "user", "content": prompt}], thinking=False, json_mode=True, max_tokens=500,
                   timeout_s=60.0)
    text = (res.text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return []
    items = data.get("propostas") if isinstance(data, dict) else data
    out: list[Proposal] = []
    for it in (items or [])[:8]:
        if len(out) >= 3:
            break
        if not isinstance(it, dict):
            continue
        key = str(it.get("chave") or it.get("key") or "").strip()
        change = it.get("mudanca", it.get("change"))
        reason = str(it.get("motivo") or it.get("reason") or "").strip()[:200]
        try:
            conf = float(it.get("confianca", it.get("confidence", 0.5)))
        except (TypeError, ValueError):
            conf = 0.5
        goal = str(it.get("meta") or "humano")
        if goal not in GOALS:
            goal = "humano"
        if key.startswith("profile."):
            field_name = key[len("profile."):]
            if field_name not in PROFILE_KEYS:
                continue
            try:
                delta = int(round(float(change)))
            except (TypeError, ValueError):
                continue
            if delta == 0:
                continue
            delta = max(-15, min(15, delta))
            out.append(Proposal(key, delta, reason or "auto-revisão", ["auto-revisão do modelo local"], _clamp(conf, 0.0, 1.0), goal, None, source="llm",
                                label=f"{KEY_PT.get(field_name, field_name)} {delta:+d}"))
        elif key == "principle" and isinstance(change, str) and 8 <= len(change.strip()) <= 160:
            out.append(Proposal("principle", change.strip(), reason or "auto-revisão", ["auto-revisão do modelo local"], _clamp(conf, 0.0, 1.0), goal, None,
                                source="llm", label="novo princípio"))
        elif key == "rule" and isinstance(change, dict):
            when = {k: v for k, v in (change.get("when") or {}).items() if k == "period" or k in RULE_FLAGS}
            adjust = {}
            for k, v in (change.get("adjust") or {}).items():
                if k in PROFILE_KEYS:
                    try:
                        adjust[k] = max(-20, min(20, int(round(float(v)))))
                    except (TypeError, ValueError):
                        pass
            note = str(change.get("note") or "").strip()[:160]
            if when and (adjust or note):
                out.append(Proposal("rule", {"when": when, "adjust": adjust, "note": note}, reason or "auto-revisão", ["auto-revisão do modelo local"],
                                    _clamp(conf, 0.0, 1.0), goal, None, source="llm", label="nova regra de ambiente"))
    return out


# ============================================================================ o motor
@dataclass
class CycleReport:
    ts: float
    window: str
    turns: int
    proposals: list[dict]
    applied: list[dict]
    pending: list[dict]
    rejected: list[dict]
    reverted: list[dict]
    confirmed: list[dict]
    skipped_reason: str = ""
    llm_used: bool = False
    duration_s: float = 0.0

    def summary(self) -> str:
        if self.skipped_reason:
            return f"auto-evolução: {self.skipped_reason}"
        bits = [f"{len(self.proposals)} propostas", f"{len(self.applied)} aplicadas"]
        if self.pending:
            bits.append(f"{len(self.pending)} aguardando o dono")
        if self.reverted:
            bits.append(f"{len(self.reverted)} revertidas")
        if self.confirmed:
            bits.append(f"{len(self.confirmed)} confirmadas")
        return "auto-evolução: " + ", ".join(bits) + f" (janela {self.window or '—'}, {self.turns} falas, {self.duration_s:.1f}s)"

    def to_dict(self) -> dict:
        return asdict(self) | {"summary": self.summary()}


_SCHEMA = """
CREATE TABLE IF NOT EXISTS evolution_changes (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    cycle INTEGER NOT NULL DEFAULT 0,
    key TEXT NOT NULL,
    label TEXT,
    scope TEXT,
    before TEXT,
    after TEXT,
    reason TEXT,
    evidence TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0,
    goal TEXT,
    metric TEXT,
    baseline REAL,
    status TEXT NOT NULL DEFAULT 'aplicada',
    source TEXT,
    window TEXT,
    turn_id_at INTEGER,
    evaluations INTEGER NOT NULL DEFAULT 0,
    evaluated_at TEXT,
    effect TEXT
);
CREATE TABLE IF NOT EXISTS evolution_cycles (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    window TEXT,
    turns INTEGER,
    metrics TEXT NOT NULL DEFAULT '{}',
    proposals INTEGER NOT NULL DEFAULT 0,
    applied INTEGER NOT NULL DEFAULT 0,
    pending INTEGER NOT NULL DEFAULT 0,
    reverted INTEGER NOT NULL DEFAULT 0,
    confirmed INTEGER NOT NULL DEFAULT 0,
    goals TEXT NOT NULL DEFAULT '{}',
    llm INTEGER NOT NULL DEFAULT 0,
    duration_s REAL,
    note TEXT
);
"""


class Evolver:
    """O módulo que olha para o robô, propõe e aplica. `start()` liga a thread; `cycle()` roda um ciclo (também pode ser chamado direto)."""

    def __init__(self, agent: "Agent", settings: "Settings") -> None:
        self.agent = agent
        self.s = settings
        self.store = agent.store
        self.store.conn.executescript(_SCHEMA)
        self.model = SelfModel.load(self.store)
        if not self.model.anchors:
            self.model.anchors = self._profile_values(agent.profile)
            self.model.save(self.store)
        self.last_report: CycleReport | None = None
        self.last_snapshot: Snapshot | None = None
        self._cycle_lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._force = False
        self._thread: threading.Thread | None = None
        self.on_cycle: list = []  # callbacks(report)
        self.running = False

    # ------------------------------------------------------------- utilidades
    @staticmethod
    def _profile_values(p: Profile) -> dict[str, int]:
        vals = {"humanity": p.humanity, "verbosity": p.verbosity, "intelligence": p.intelligence}
        vals.update({f"traits.{t}": int(p.traits[t]) for t in TRAITS})
        return vals

    @staticmethod
    def _get(p: Profile, key: str) -> int:
        return int(p.traits[key.split(".", 1)[1]]) if key.startswith("traits.") else int(getattr(p, key))

    def note_profile_change(self, new: Profile, source: str) -> None:
        """O dono mexeu no perfil: o centro do corredor passa a ser o que ele definiu. Mudanças da evolução não movem a âncora."""
        if source == "dono":
            self.model.anchors = self._profile_values(new)
            self.model.save(self.store)

    def corridor(self, key: str) -> tuple[int, int]:
        anchor = self.model.anchors.get(key)
        if anchor is None:
            anchor = self._get(self.agent.profile, key)
        width = self.s.evolution_corridor
        if key == "intelligence":
            width = min(width, 15)
            if anchor <= 10:  # o dono desligou a nuvem: a evolução não religa
                return anchor, anchor
            return max(11, anchor - width), min(100, anchor + width)
        return int(_clamp(anchor - width)), int(_clamp(anchor + width))

    def _today_count(self) -> int:
        since = _iso(_now() - 86400)
        row = self.store.conn.execute("SELECT COUNT(*) AS n FROM evolution_changes WHERE ts >= ? AND status IN ('aplicada','confirmada','revertida') AND source != 'dono'", (since,)).fetchone()
        return int(row["n"] or 0)

    def _last_change_for(self, key: str) -> Any:
        return self.store.conn.execute("SELECT * FROM evolution_changes WHERE key=? AND status IN ('aplicada','confirmada','revertida','superada') ORDER BY ts DESC LIMIT 1", (key,)).fetchone()

    def _env_state(self) -> EnvironmentState | None:
        env = getattr(self.agent, "environment", None)
        return env.snapshot() if env is not None else None

    # ----------------------------------------------------------------- ciclo
    def cycle(self, *, force: bool = False, use_llm: bool | None = None) -> CycleReport:
        """Observa → propõe → decide → aplica → avalia. Pega o cadeado do agente só para ler e aplicar; o LLM roda fora dele."""
        t0 = _now()
        if not self._cycle_lock.acquire(timeout=CYCLE_LOCK_WAIT_S):
            return CycleReport(t0, "", 0, [], [], [], [], [], [], skipped_reason="ciclo já em andamento")
        try:
            agent = self.agent
            with agent.lock:
                if not self.s.evolution_enabled and not force:
                    return CycleReport(t0, "", 0, [], [], [], [], [], [], skipped_reason="desligada (ROBO_EVOLUTION_ENABLED=false)")
                snap = observe(agent, self.model.last_turn_id, counters_seen=self.model.counters_seen)
                self.last_snapshot = snap
                reverted, confirmed = self._evaluate(snap)
                if snap.turns < self.s.evolution_min_turns and not force:
                    self.model.last_cycle_ts = _now()
                    self.model.save(self.store)
                    rep = CycleReport(t0, snap.window, snap.turns, [], [], [], [], reverted, confirmed,
                                      skipped_reason=f"poucas falas novas ({snap.turns} < {self.s.evolution_min_turns})", duration_s=_now() - t0)
                    self.last_report = rep
                    return rep
                profile = agent.profile
                proposals = propose_rules(snap, profile, self.model, cloud_available=agent.cloud_available, min_turns=min(self.s.evolution_min_turns, max(1, snap.turns)))
                # pouca evidência (ciclo forçado com poucas falas) → menos confiança: as propostas tendem a ficar pendentes
                volume = min(1.0, snap.turns / max(1, self.s.evolution_min_turns))
                for p in proposals:
                    p.confidence = round(p.confidence * volume, 3)
                people_styles = []
                if getattr(agent, "emotion", None) is not None:
                    try:
                        for rel in agent.emotion.all_relationships():
                            ent = agent.store.get_entity(rel.entity_id)
                            if ent is not None and rel.style_words():
                                people_styles.append(f"{ent.name}: {', '.join(rel.style_words())}")
                    except Exception:  # noqa: BLE001
                        pass
            llm_used = False
            want_llm = self.s.evolution_use_llm if use_llm is None else use_llm
            if want_llm and snap.turns >= self.s.evolution_min_turns and getattr(agent, "local", None) is not None and getattr(agent, "inflight", 0) == 0:
                try:  # fora do cadeado: a conversa continua enquanto o modelo pensa (e a visão espera: inflight > 0)
                    agent.inflight += 1
                    try:
                        extra = propose_llm(agent.models.client("evolucao"), snap, profile, self.model, self.s.robot_name, people_styles)
                    finally:
                        agent.inflight -= 1
                    llm_used = True
                    seen = {(p.key, p.direction()) for p in proposals}
                    proposals += [p for p in extra if (p.key, p.direction()) not in seen]
                except Exception as exc:  # noqa: BLE001
                    proposals.append(Proposal("noop", 0, f"auto-revisão falhou: {exc}", [], 0.0, source="llm"))
            with agent.lock:
                applied, pending, rejected = self._decide_and_apply(proposals, snap)
                self.model.cycles += 1
                self.model.last_cycle_ts = _now()
                self.model.last_turn_id = max(self.model.last_turn_id, snap.last_turn_id)
                counters = getattr(agent, "counters", {})
                self.model.counters_seen = {k: int(v) for k, v in counters.items()}
                self.model.save(self.store)
                rep = CycleReport(t0, snap.window, snap.turns, [p.to_dict() for p in proposals if p.key != "noop"], applied, pending, rejected, reverted, confirmed,
                                  llm_used=llm_used, duration_s=_now() - t0)
                goals = self.goals(snap)
                with self.store.conn:
                    self.store.conn.execute(
                        "INSERT INTO evolution_cycles(ts, window, turns, metrics, proposals, applied, pending, reverted, confirmed, goals, llm, duration_s, note) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (_iso(), snap.window, snap.turns, json.dumps(snap.to_dict(), ensure_ascii=False), len(rep.proposals), len(applied), len(pending),
                         len(reverted), len(confirmed), json.dumps(goals), int(llm_used), rep.duration_s, rep.summary()))
                self.last_report = rep
            for cb in list(self.on_cycle):
                try:
                    cb(rep)
                except Exception:  # noqa: BLE001
                    pass
            return rep
        finally:
            self._cycle_lock.release()

    # ---------------------------------------------------------------- decidir
    def _decide_and_apply(self, proposals: list[Proposal], snap: Snapshot) -> tuple[list[dict], list[dict], list[dict]]:
        applied: list[dict] = []
        pending: list[dict] = []
        rejected: list[dict] = []
        budget_day = self.s.evolution_max_changes_per_day - self._today_count()
        budget_cycle = self.s.evolution_max_changes_per_cycle
        now = _now()
        used_keys: set[str] = set()
        for p in sorted(proposals, key=lambda p: -p.confidence):
            if p.key == "noop":
                continue
            why = self._veto(p, now, used_keys)
            if why:
                rejected.append({**p.to_dict(), "why": why})
                continue
            cid = p.change_id(snap.window or "sem-janela")
            if self.store.conn.execute("SELECT 1 FROM evolution_changes WHERE id=?", (cid,)).fetchone():
                rejected.append({**p.to_dict(), "why": "já considerada nesta janela (idempotente)"})
                continue
            auto = self.s.evolution_auto_apply and p.confidence >= self.s.evolution_min_confidence
            counts_cycle = p.key.startswith("profile.") or p.key.startswith("person:")  # princípios/regras não gastam o limite do ciclo
            if auto and (budget_day <= 0 or (counts_cycle and budget_cycle <= 0)):
                auto = False
                p.reason += " (limite de mudanças do dia/ciclo: fica para o dono)"
            row = self._insert_change(cid, p, snap, status="aplicada" if auto else "pendente")
            if auto:
                ok, detail = self._apply(row)
                if ok:
                    applied.append({**row, **detail})
                    used_keys.add(p.key)
                    budget_day -= 1
                    if counts_cycle:
                        budget_cycle -= 1
                else:
                    self._set_status(cid, "rejeitada", effect=detail.get("effect", ""))
                    rejected.append({**row, "why": detail.get("effect", "não aplicada")})
            else:
                pending.append(row)
        return applied, pending, rejected

    def _veto(self, p: Proposal, now: float, used_keys: set[str]) -> str:
        if p.confidence < self.s.evolution_min_confidence * 0.7:
            return "confiança baixa demais"
        if self.model.is_locked(p.key if not p.key.startswith("person:") else "person"):
            return "travada pelo dono"
        if p.key in used_keys and (p.key.startswith("profile.") or p.key.startswith("person:")):
            return "outra mudança na mesma chave neste ciclo"
        if p.key.startswith("profile."):
            key = p.key[len("profile."):]
            cur = self._get(self.agent.profile, key)
            lo, hi = self.corridor(key)
            new = int(_clamp(cur + int(p.change)))
            if new == cur:
                return "sem efeito"
            if new < lo or new > hi:
                return f"fora do corredor do dono ({lo}–{hi})"
            last = self._last_change_for(p.key)
            if last is not None:
                try:
                    age = now - datetime.fromisoformat(last["ts"]).timestamp()
                except (TypeError, ValueError):
                    age = 1e9
                if age < self.s.evolution_cooldown_s and last["status"] != "revertida":
                    return "mudou há pouco (cooldown)"
                if last["status"] == "revertida" and age < 86400 and p.confidence < 0.75:
                    return "foi revertida há menos de um dia; precisa de mais evidência"
        elif p.key == "principle":
            if any(pr["id"] == _slug(str(p.change).strip().rstrip(".") + ".") for pr in self.model.principles):
                return "princípio já existe"
        elif p.key == "rule":
            rid = _slug(json.dumps(p.change.get("when", {}), sort_keys=True), 24)
            if any(r.id == rid for r in self.model.rules):
                return "regra já existe para esse ambiente"
        return ""

    def _insert_change(self, cid: str, p: Proposal, snap: Snapshot, *, status: str) -> dict:
        before, after, scope = self._before_after(p)
        baseline = snap.metric(p.metric) if p.metric else None
        row = {"id": cid, "ts": _iso(), "cycle": self.model.cycles + 1, "key": p.key, "label": p.label or p.key, "scope": scope,
               "before": json.dumps(before, ensure_ascii=False), "after": json.dumps(after, ensure_ascii=False), "reason": p.reason,
               "evidence": json.dumps(p.evidence, ensure_ascii=False), "confidence": round(p.confidence, 3), "goal": p.goal, "metric": p.metric,
               "baseline": baseline, "status": status, "source": p.source, "window": snap.window, "turn_id_at": snap.last_turn_id, "evaluations": 0,
               "evaluated_at": None, "effect": None}
        with self.store.conn:
            self.store.conn.execute(
                "INSERT OR IGNORE INTO evolution_changes(id, ts, cycle, key, label, scope, before, after, reason, evidence, confidence, goal, metric, baseline, status, source, window, turn_id_at, evaluations) "
                "VALUES(:id,:ts,:cycle,:key,:label,:scope,:before,:after,:reason,:evidence,:confidence,:goal,:metric,:baseline,:status,:source,:window,:turn_id_at,:evaluations)", row)
        return self._row_dict(row)

    def _before_after(self, p: Proposal) -> tuple[Any, Any, str]:
        if p.key.startswith("profile."):
            key = p.key[len("profile."):]
            cur = self._get(self.agent.profile, key)
            return cur, int(_clamp(cur + int(p.change))), "perfil"
        if p.key == "principle":
            return None, str(p.change), "princípio"
        if p.key == "rule":
            return None, dict(p.change), "ambiente"
        if p.key.startswith("person:"):
            _, rest = p.key.split(":", 1)
            eid, fld = rest.split(".", 1)
            rel = self.agent.emotion.relationship(int(eid))
            cur = float(getattr(rel, fld)) if rel is not None else 0.5
            return round(cur, 3), round(_clamp(cur + float(p.change), 0.0, 1.0), 3), f"pessoa:{eid}"
        return None, p.change, "?"

    # ---------------------------------------------------------------- aplicar
    def _apply(self, row: dict) -> tuple[bool, dict]:
        """Aplica uma mudança registrada (idempotente: aplicar de novo não muda nada)."""
        key = row["key"]
        after = row["after"]
        try:
            if key.startswith("profile."):
                field_name = key[len("profile."):]
                cur = self._get(self.agent.profile, field_name)
                if cur == after:
                    return True, {"effect": "já estava assim"}
                changes = {"traits": {field_name.split(".", 1)[1]: int(after)}} if field_name.startswith("traits.") else {field_name: int(after)}
                self.agent.set_profile(changes, source="evolucao")
                return True, {"effect": f"{KEY_PT.get(field_name, field_name)}: {row['before']} → {after}"}
            if key == "principle":
                item = self.model.add_principle(str(after), reason=row.get("reason", ""), source=row.get("source", "regra"))
                return True, {"effect": "princípio adicionado" if item else "princípio já existia"}
            if key == "rule":
                d = dict(after)
                rule = ContextRule(id=_slug(json.dumps(d.get("when", {}), sort_keys=True), 24), when=d.get("when", {}), adjust=d.get("adjust", {}),
                                   note=d.get("note", ""), reason=row.get("reason", ""), source=row.get("source", "regra"))
                added = self.model.add_rule(rule)
                return True, {"effect": f"regra '{rule.when_text()}' " + ("criada" if added else "já existia")}
            if key.startswith("person:"):
                _, rest = key.split(":", 1)
                eid, fld = rest.split(".", 1)
                rel = self.agent.emotion.relationship(int(eid))
                if rel is None:
                    return False, {"effect": "pessoa não encontrada"}
                setattr(rel, fld, float(after))
                rel.style_notes = [*rel.style_notes[-5:], f"evolução: {row.get('reason', '')[:80]}"]
                self.agent.emotion.save(rel)
                return True, {"effect": f"{fld} com #{eid}: {row['before']} → {after}"}
            return False, {"effect": f"chave desconhecida: {key}"}
        except Exception as exc:  # noqa: BLE001
            return False, {"effect": f"erro ao aplicar: {exc}"}

    def _set_status(self, cid: str, status: str, *, effect: str | None = None, evaluations: int | None = None) -> None:
        with self.store.conn:
            if evaluations is None:
                self.store.conn.execute("UPDATE evolution_changes SET status=?, effect=COALESCE(?, effect), evaluated_at=? WHERE id=?", (status, effect, _iso(), cid))
            else:
                self.store.conn.execute("UPDATE evolution_changes SET status=?, effect=COALESCE(?, effect), evaluated_at=?, evaluations=? WHERE id=?",
                                        (status, effect, _iso(), evaluations, cid))

    def approve(self, cid: str) -> dict | None:
        row = self.get_change(cid)
        if row is None or row["status"] != "pendente":
            return row
        with self.agent.lock:
            before, after, _ = self._before_after(Proposal(row["key"], self._delta_from(row), row["reason"], [], row["confidence"]))
            with self.store.conn:
                self.store.conn.execute("UPDATE evolution_changes SET before=?, after=?, status='aplicada', ts=? WHERE id=?",
                                        (json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), _iso(), cid))
            row = self.get_change(cid)
            ok, detail = self._apply(row)  # type: ignore[arg-type]
            self._set_status(cid, "aplicada" if ok else "rejeitada", effect=detail.get("effect"))
        return self.get_change(cid)

    def _delta_from(self, row: dict) -> Any:
        if row["key"].startswith("profile.") or row["key"].startswith("person:"):
            try:
                return (row["after"] or 0) - (row["before"] or 0)
            except TypeError:
                return 0
        return row["after"]

    def reject(self, cid: str) -> dict | None:
        row = self.get_change(cid)
        if row is not None and row["status"] == "pendente":
            self._set_status(cid, "rejeitada", effect="recusada pelo dono")
        return self.get_change(cid)

    def revert(self, cid: str, *, by: str = "painel", effect: str | None = None) -> dict | None:
        """Desfaz uma mudança aplicada. Idempotente; se o dono já mexeu no valor depois, não sobrescreve ('superada')."""
        row = self.get_change(cid)
        if row is None:
            return None
        if row["status"] not in ("aplicada", "confirmada"):
            return row
        key, before, after = row["key"], row["before"], row["after"]
        with self.agent.lock:
            try:
                if key.startswith("profile."):
                    field_name = key[len("profile."):]
                    cur = self._get(self.agent.profile, field_name)
                    if cur != after:
                        self._set_status(cid, "superada", effect="o valor já tinha sido alterado depois (o dono mexeu); nada a desfazer")
                        return self.get_change(cid)
                    changes = {"traits": {field_name.split(".", 1)[1]: int(before)}} if field_name.startswith("traits.") else {field_name: int(before)}
                    self.agent.set_profile(changes, source="evolucao")
                elif key == "principle":
                    self.model.remove_principle(_slug(str(after).strip().rstrip(".") + "."))
                elif key == "rule":
                    self.model.remove_rule(_slug(json.dumps((after or {}).get("when", {}), sort_keys=True), 24))
                elif key.startswith("person:"):
                    _, rest = key.split(":", 1)
                    eid, fld = rest.split(".", 1)
                    rel = self.agent.emotion.relationship(int(eid))
                    if rel is not None and abs(float(getattr(rel, fld)) - float(after)) < 1e-6:
                        setattr(rel, fld, float(before))
                        self.agent.emotion.save(rel)
                self.model.save(self.store)
                self._set_status(cid, "revertida", effect=effect or ("desfeita pelo dono" if by == "painel" else "desfeita pela própria evolução"))
            except Exception as exc:  # noqa: BLE001
                self._set_status(cid, row["status"], effect=f"não consegui desfazer: {exc}")
        return self.get_change(cid)

    # ---------------------------------------------------------------- avaliar
    def _evaluate(self, snap: Snapshot) -> tuple[list[dict], list[dict]]:
        """Mudanças aplicadas com métrica: alguns turnos depois, melhorou? piorou (→ reverte)? sem sinal (→ confirma após 3 olhadas)."""
        reverted: list[dict] = []
        confirmed: list[dict] = []
        rows = self.store.conn.execute("SELECT * FROM evolution_changes WHERE status='aplicada' AND metric IS NOT NULL AND baseline IS NOT NULL").fetchall()
        for r in rows:
            after_id = int(r["turn_id_at"] or 0)
            turns_since = self.store.conn.execute("SELECT COUNT(*) AS n FROM turn_log WHERE id > ? AND route IN ('local','local_think','cloud','realtime')", (after_id,)).fetchone()["n"]
            if turns_since < self.s.evolution_eval_turns:
                continue
            window = observe(self.agent, after_id, counters_seen=self.model.counters_seen) if after_id != self.model.last_turn_id else snap
            current = window.metric(r["metric"])
            if current is None:
                continue
            baseline = float(r["baseline"])
            lower_better = METRIC_LOWER_IS_BETTER.get(r["metric"].split(":", 1)[0], True)
            margin = max(0.08, abs(baseline) * 0.15)
            improved = (current < baseline - margin) if lower_better else (current > baseline + margin)
            worsened = (current > baseline + margin) if lower_better else (current < baseline - margin)
            cid = r["id"]
            if worsened:
                out = self.revert(cid, by="evolucao", effect=f"piorou: {r['metric']} {baseline:.2f} → {current:.2f}; desfeita")
                if out is not None:
                    reverted.append(out)
            elif improved:
                self._set_status(cid, "confirmada", effect=f"melhorou: {r['metric']} {baseline:.2f} → {current:.2f}", evaluations=int(r["evaluations"]) + 1)
                confirmed.append(self.get_change(cid) or {})
            else:
                n = int(r["evaluations"]) + 1
                if n >= 3:
                    self._set_status(cid, "confirmada", effect=f"sem efeito claro ({r['metric']} {baseline:.2f} → {current:.2f}); mantida", evaluations=n)
                    confirmed.append(self.get_change(cid) or {})
                else:
                    self._set_status(cid, "aplicada", evaluations=n)
        return reverted, confirmed

    # ------------------------------------------------------------------ metas
    def goals(self, snap: Snapshot | None = None) -> dict:
        snap = snap or self.last_snapshot or Snapshot()
        reasons: dict[str, list[str]] = {"humano": [], "ambiente": [], "desempenho": []}
        humano = 60.0
        if snap.turns:
            humano -= 40 * snap.neutral_ratio
            reasons["humano"].append(f"{snap.neutral_ratio:.0%} de respostas neutras")
            humano -= 25 * max(0.0, snap.repetition - 0.2)
            if snap.repetition > 0.2:
                reasons["humano"].append(f"começos repetidos ({snap.repetition:.0%})")
            if snap.reply_ratio > 3:
                humano -= 15
                reasons["humano"].append(f"fala {snap.reply_ratio:.1f}× mais que as pessoas")
            if snap.emotion_diversity >= 4:
                humano += 10
                reasons["humano"].append(f"{snap.emotion_diversity} emoções diferentes")
            if 0.15 <= snap.question_ratio <= 0.6:
                humano += 10
                reasons["humano"].append("puxa assunto na medida")
            humano += 10 * snap.feedback_score
            if snap.interruptions_rate > 0.2:
                humano -= 10
                reasons["humano"].append("interrompido com frequência")
        humano += 2 * len([p for p in self.model.principles if p.get("source") != "dono"])
        ambiente = 45.0
        rules_on = [r for r in self.model.rules if r.enabled]
        ambiente += 10 * min(3, len(rules_on))
        if rules_on:
            reasons["ambiente"].append(f"{len(rules_on)} regra(s) de ambiente")
        env = getattr(self.agent, "environment", None)
        if env is not None:
            hours = len([h for h in env.routine_summary() if h.get("n")])
            ambiente += min(15, hours * 1.5)
            if hours:
                reasons["ambiente"].append(f"rotina conhecida em {hours} hora(s) do dia")
        if snap.turns:
            ambiente += 20 * snap.people_valence
            reasons["ambiente"].append(f"valência das pessoas {snap.people_valence:+.2f}")
            if snap.speakers >= 2:
                ambiente += 5
        try:
            styled = sum(1 for rel in self.agent.emotion.all_relationships() if rel.style_words())
            ambiente += min(10, 3 * styled)
            if styled:
                reasons["ambiente"].append(f"estilo aprendido com {styled} pessoa(s)")
        except Exception:  # noqa: BLE001
            pass
        desempenho = 85.0
        if snap.turns:
            desempenho -= min(40.0, 3.0 * snap.latency_p50)
            reasons["desempenho"].append(f"latência local {snap.latency_p50:.1f}s")
            desempenho -= 30 * snap.bad_ratio
            if snap.feedback_bad:
                reasons["desempenho"].append(f"{snap.feedback_bad} avaliações ruins")
            desempenho -= 20 * snap.escalation_ratio
        return {"humano": {"score": int(_clamp(humano)), "label": GOALS["humano"], "why": reasons["humano"]},
                "ambiente": {"score": int(_clamp(ambiente)), "label": GOALS["ambiente"], "why": reasons["ambiente"]},
                "desempenho": {"score": int(_clamp(desempenho)), "label": GOALS["desempenho"], "why": reasons["desempenho"]}}

    # ------------------------------------------------------------- consultas
    @staticmethod
    def _row_dict(r: Any) -> dict:
        d = dict(r)
        for k in ("before", "after", "evidence"):
            if isinstance(d.get(k), str):
                try:
                    d[k] = json.loads(d[k])
                except (json.JSONDecodeError, TypeError):
                    pass
        d["key_pt"] = KEY_PT.get(str(d.get("key", "")).replace("profile.", ""), d.get("key"))
        return d

    def get_change(self, cid: str) -> dict | None:
        r = self.store.conn.execute("SELECT * FROM evolution_changes WHERE id=?", (cid,)).fetchone()
        return self._row_dict(r) if r else None

    def changes(self, limit: int = 60, status: str | None = None) -> list[dict]:
        if status:
            rows = self.store.conn.execute("SELECT * FROM evolution_changes WHERE status=? ORDER BY ts DESC LIMIT ?", (status, limit)).fetchall()
        else:
            rows = self.store.conn.execute("SELECT * FROM evolution_changes ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
        return [self._row_dict(r) for r in rows]

    def cycles(self, limit: int = 40) -> list[dict]:
        rows = self.store.conn.execute("SELECT * FROM evolution_cycles ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in reversed(rows):
            d = dict(r)
            for k in ("metrics", "goals"):
                try:
                    d[k] = json.loads(d[k] or "{}")
                except json.JSONDecodeError:
                    d[k] = {}
            out.append(d)
        return out

    def set_locks(self, locks: list[str]) -> list[str]:
        self.model.locks = [k for k in locks if k in LOCKABLE]
        self.model.save(self.store)
        return self.model.locks

    def add_principle(self, text: str, source: str = "dono") -> dict | None:
        item = self.model.add_principle(text, reason="pedido do dono" if source == "dono" else "", source=source)
        self.model.save(self.store)
        return item

    def remove_principle(self, pid: str) -> bool:
        ok = self.model.remove_principle(pid)
        self.model.save(self.store)
        return ok

    def remove_rule(self, rid: str) -> bool:
        ok = self.model.remove_rule(rid)
        self.model.save(self.store)
        return ok

    def toggle_rule(self, rid: str, enabled: bool) -> bool:
        for r in self.model.rules:
            if r.id == rid:
                r.enabled = enabled
                self.model.save(self.store)
                return True
        return False

    def reset(self, *, keep_anchors: bool = True) -> None:
        """Desfaz tudo que a evolução mudou no perfil (volta às âncoras do dono) e apaga princípios, regras e histórico."""
        with self.agent.lock:
            anchors = dict(self.model.anchors)
            if keep_anchors and anchors:
                changes: dict = {"traits": {}}
                for k, v in anchors.items():
                    if k.startswith("traits."):
                        changes["traits"][k.split(".", 1)[1]] = v
                    else:
                        changes[k] = v
                self.agent.set_profile(changes, source="evolucao")
            with self.store.conn:
                self.store.conn.execute("DELETE FROM evolution_changes")
                self.store.conn.execute("DELETE FROM evolution_cycles")
            self.model = SelfModel(anchors=anchors if keep_anchors else self._profile_values(self.agent.profile), locks=list(self.model.locks),
                                   last_turn_id=self.store.last_turn_id())  # recomeça a observar a partir de agora
            self.model.save(self.store)
            self.last_report = None
            self.last_snapshot = None

    def to_dict(self) -> dict:
        snap = self.last_snapshot
        env = getattr(self.agent, "environment", None)
        next_in = None
        if self.running:
            next_in = max(0.0, (self.model.last_cycle_ts or _now()) + self.s.evolution_every_s - _now())
        return {
            "enabled": self.s.evolution_enabled, "running": self.running, "auto_apply": self.s.evolution_auto_apply,
            "settings": {"every_s": self.s.evolution_every_s, "min_turns": self.s.evolution_min_turns, "corridor": self.s.evolution_corridor,
                         "max_per_day": self.s.evolution_max_changes_per_day, "min_confidence": self.s.evolution_min_confidence, "use_llm": self.s.evolution_use_llm},
            "self_model": self.model.to_dict(), "corridors": {k: list(self.corridor(k)) for k in PROFILE_KEYS},
            "profile": self._profile_values(self.agent.profile), "goals": self.goals(snap), "snapshot": snap.to_dict() if snap else None,
            "last_report": self.last_report.to_dict() if self.last_report else None, "next_cycle_in_s": next_in,
            "changes": self.changes(60), "pending": self.changes(20, status="pendente"), "cycles": self.cycles(40),
            "environment": env.to_dict() if env is not None else None, "today_count": self._today_count(), "key_pt": KEY_PT,
        }

    # ------------------------------------------------------------- background
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._loop, name="auto-evolucao", daemon=True)
        self._thread.start()

    def trigger(self, *, force: bool = False) -> None:
        """Pede um ciclo em breve (não bloqueia). Usado no fim do 'sono' e pelo painel."""
        self._force = self._force or force
        self._wake.set()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._wake.set()
        self.running = False
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _loop(self) -> None:
        loop = getattr(self.agent, "loop", None)
        if loop is not None:  # as chamadas ao modelo desta thread são trabalho de fundo na faixa do modelo
            loop.priority(Priority.BACKGROUND, "evolução").__enter__()
        while not self._stop.is_set():
            fired = self._wake.wait(timeout=self.s.evolution_every_s)
            self._wake.clear()
            if self._stop.is_set():
                break
            force, self._force = self._force, False
            try:
                self.cycle(force=force and fired)
            except Exception:  # noqa: BLE001 - a evolução nunca derruba o robô
                pass
        self.running = False
