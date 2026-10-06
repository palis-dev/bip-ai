"""O ambiente do robô — o que a casa está "dizendo" agora, sem pedir nada ao modelo.

Hora do dia, quem está na sala (e se há criança), luz (brilho médio da câmera), ruído de fundo
(piso de ruído do microfone, em dBFS) e agitação (diferença entre quadros). Tudo barato: médias
móveis atualizadas pelo simulador a cada poucos quadros/blocos de áudio.

A auto-evolução (`core/evolution.py`) usa duas coisas daqui:
- `snapshot()` — o estado de agora, que entra no prompt ("noite, sala escura e silenciosa, só Leo")
  e que as regras contextuais aprendidas (`ContextRule`) consultam para ajustar o jeito do robô;
- `routine` — um resumo por hora do dia (quantas conversas, quantas pessoas, criança, escuro, silêncio),
  persistido em `meta.env_routine`, que serve de evidência para propor regras ("à noite só o Leo
  conversa, quase sempre com a casa quieta → à noite, voz baixa e respostas curtas").
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from brain.core.agent import Agent

META_KEY = "env_routine"
WEEKDAYS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


def period_of(hour: int) -> str:
    if hour < 6:
        return "madrugada"
    if hour < 12:
        return "manhã"
    if hour < 18:
        return "tarde"
    return "noite"


@dataclass
class EnvironmentState:
    ts: float
    hour: int
    weekday: str
    period: str
    people: int = 0  # pessoas na frente (conhecidas + desconhecidas)
    known: list[str] = field(default_factory=list)
    unknown: int = 0
    children: int = 0
    brightness: float | None = None  # 0..1 (média da câmera)
    noise_db: float | None = None  # piso de ruído do microfone, em dBFS
    motion: float | None = None  # 0..1 agitação na cena
    last_speech_s: float | None = None  # há quanto tempo alguém falou

    # ------------------------------------------------------------ leituras
    @property
    def dark(self) -> bool:
        return self.brightness is not None and self.brightness < 0.22

    @property
    def bright(self) -> bool:
        return self.brightness is not None and self.brightness > 0.6

    @property
    def quiet(self) -> bool:
        return self.noise_db is not None and self.noise_db < -48.0

    @property
    def noisy(self) -> bool:
        return self.noise_db is not None and self.noise_db > -30.0

    @property
    def alone(self) -> bool:
        return self.people == 1

    @property
    def busy(self) -> bool:
        return self.people >= 3

    @property
    def late(self) -> bool:
        return self.hour >= 22 or self.hour < 6

    def tags(self) -> list[str]:
        t = [self.period]
        if self.late:
            t.append("tarde-da-noite")
        if self.dark:
            t.append("escuro")
        elif self.bright:
            t.append("claro")
        if self.quiet:
            t.append("silêncio")
        elif self.noisy:
            t.append("barulho")
        if self.people == 0:
            t.append("ninguém")
        elif self.alone:
            t.append("sozinho")
        elif self.busy:
            t.append("grupo")
        else:
            t.append("dupla")
        if self.children:
            t.append("criança")
        if self.motion is not None and self.motion > 0.35:
            t.append("agitação")
        if self.weekday in ("sábado", "domingo"):
            t.append("fim-de-semana")
        return t

    def describe(self, *, names: bool = True) -> str:
        bits = [f"{self.period} ({self.hour}h, {self.weekday})"]
        room: list[str] = []
        if self.dark:
            room.append("escura")
        elif self.bright:
            room.append("clara")
        if self.quiet:
            room.append("silenciosa")
        elif self.noisy:
            room.append("barulhenta")
        if self.motion is not None and self.motion > 0.35:
            room.append("agitada")
        if room:
            bits.append("sala " + " e ".join(room))
        if self.people == 0:
            bits.append("ninguém na frente")
        else:
            who = ", ".join(self.known) if (names and self.known) else (f"{len(self.known)} conhecido(s)" if self.known else "")
            if self.unknown:
                who = (who + " + " if who else "") + f"{self.unknown} desconhecido(s)"
            if self.alone:
                bits.append(f"só {who}" if who else "uma pessoa")
            else:
                bits.append(f"{self.people} pessoas" + (f" ({who})" if who else ""))
            if self.children:
                bits.append("com criança" if self.children == 1 else f"com {self.children} crianças")
        return ", ".join(bits)

    def to_dict(self) -> dict:
        return {
            "ts": self.ts, "hour": self.hour, "weekday": self.weekday, "period": self.period, "people": self.people, "known": self.known,
            "unknown": self.unknown, "children": self.children, "brightness": self.brightness, "noise_db": self.noise_db, "motion": self.motion,
            "last_speech_s": self.last_speech_s, "tags": self.tags(), "description": self.describe(),
            "flags": {"dark": self.dark, "bright": self.bright, "quiet": self.quiet, "noisy": self.noisy, "alone": self.alone, "busy": self.busy, "late": self.late},
        }


class EnvironmentModel:
    """Sensores baratos + rotina por hora. Seguro para ser atualizado pelo loop da câmera/microfone e lido pelo cérebro."""

    def __init__(self, agent: "Agent") -> None:
        self.agent = agent
        self.brightness: float | None = None
        self.noise_db: float | None = None
        self.motion: float | None = None
        self._prev_small: np.ndarray | None = None
        self._sensor_ts = 0.0
        self.last_speech_ts: float = 0.0
        self.routine: dict[str, dict[str, float]] = {}  # "hora" -> acumulados
        self._last_note = 0.0
        self._load()

    # ------------------------------------------------------------- sensores
    def update_frame(self, frame: np.ndarray, now: float | None = None) -> None:
        """Brilho médio e agitação (diferença entre quadros) numa miniatura; chamada a cada N quadros."""
        try:
            small = frame[::16, ::16]
            gray = small.mean(axis=2) if small.ndim == 3 else small.astype(np.float32)
            gray = gray.astype(np.float32)
            b = float(gray.mean() / 255.0)
            self.brightness = b if self.brightness is None else 0.8 * self.brightness + 0.2 * b
            if self._prev_small is not None and self._prev_small.shape == gray.shape:
                diff = float(np.mean(np.abs(gray - self._prev_small)) / 255.0)
                m = min(1.0, diff * 6.0)
                self.motion = m if self.motion is None else 0.7 * self.motion + 0.3 * m
            self._prev_small = gray
            self._sensor_ts = now or time.time()
        except Exception:  # noqa: BLE001 - sensor nunca derruba o loop
            pass

    def update_noise(self, rms: float | None = None, *, dbfs: float | None = None, now: float | None = None) -> None:
        """Piso de ruído do microfone (fora da fala). Aceita RMS linear (0..1) ou dBFS direto."""
        if dbfs is None:
            if rms is None or rms <= 0:
                return
            dbfs = 20.0 * math.log10(max(rms, 1e-6))
        dbfs = max(-90.0, min(0.0, float(dbfs)))
        self.noise_db = dbfs if self.noise_db is None else 0.85 * self.noise_db + 0.15 * dbfs
        self._sensor_ts = now or time.time()

    def note_speech(self, now: float | None = None) -> None:
        self.last_speech_ts = now or time.time()

    # -------------------------------------------------------------- estado
    def snapshot(self, now: float | None = None) -> EnvironmentState:
        now = now or time.time()
        dt = datetime.fromtimestamp(now)
        agent = self.agent
        known = [p.entity.label for p in agent.presence if p.entity is not None]
        unknown = sum(1 for p in agent.presence if p.entity is None)
        children = 0
        if getattr(agent.s, "parental_enabled", False):
            children = sum(1 for p in agent.presence if p.entity is not None and agent.parental.is_child(p.entity))
        fresh = (now - self._sensor_ts) < 600.0  # sensores valem por 10 min (sem câmera/microfone, não inventa)
        st = EnvironmentState(
            ts=now, hour=dt.hour, weekday=WEEKDAYS[dt.weekday()], period=period_of(dt.hour),
            people=len(known) + unknown, known=known, unknown=unknown, children=children,
            brightness=round(self.brightness, 3) if (fresh and self.brightness is not None) else None,
            noise_db=round(self.noise_db, 1) if (fresh and self.noise_db is not None) else None,
            motion=round(self.motion, 3) if (fresh and self.motion is not None) else None,
            last_speech_s=round(now - self.last_speech_ts, 1) if self.last_speech_ts else None,
        )
        if now - self._last_note >= 60.0:
            self._note(st)
        return st

    def voice_hint(self, st: EnvironmentState | None = None) -> str:
        """Dica de entrega vocal pelo ambiente (voz em tempo real)."""
        st = st or self.snapshot()
        hints: list[str] = []
        if st.late or (st.dark and st.quiet):
            hints.append("é tarde/escuro e a casa está quieta: voz mais baixa e lenta, sem exclamações")
        elif st.noisy:
            hints.append("ambiente barulhento: fale um pouco mais alto e articulado, frases curtas")
        if st.busy:
            hints.append("há várias pessoas: respostas curtas e dirija-se às pessoas pelo nome")
        return ("Ambiente: " + "; ".join(hints) + ".") if hints else ""

    # -------------------------------------------------------------- rotina
    def _note(self, st: EnvironmentState) -> None:
        self._last_note = st.ts
        h = self.routine.setdefault(str(st.hour), {"n": 0, "people": 0.0, "children": 0, "dark": 0, "quiet": 0, "noisy": 0, "alone": 0})
        h["n"] += 1
        h["people"] += st.people
        h["children"] += 1 if st.children else 0
        h["dark"] += 1 if st.dark else 0
        h["quiet"] += 1 if st.quiet else 0
        h["noisy"] += 1 if st.noisy else 0
        h["alone"] += 1 if st.alone else 0
        self._save()

    def routine_summary(self) -> list[dict]:
        out = []
        for hour in range(24):
            h = self.routine.get(str(hour))
            if not h or not h["n"]:
                out.append({"hour": hour, "n": 0})
                continue
            n = h["n"]
            out.append({"hour": hour, "n": n, "people": round(h["people"] / n, 2), "children": round(h["children"] / n, 2),
                        "dark": round(h["dark"] / n, 2), "quiet": round(h["quiet"] / n, 2), "noisy": round(h["noisy"] / n, 2), "alone": round(h["alone"] / n, 2)})
        return out

    def reset_routine(self) -> None:
        self.routine = {}
        self._save()

    def _load(self) -> None:
        raw = self.agent.store.get_meta(META_KEY)
        if raw:
            try:
                self.routine = {str(k): dict(v) for k, v in json.loads(raw).items()}
            except (json.JSONDecodeError, TypeError, AttributeError):
                self.routine = {}

    def _save(self) -> None:
        try:
            self.agent.store.set_meta(META_KEY, json.dumps(self.routine))
        except Exception:  # noqa: BLE001
            pass

    def to_dict(self) -> dict:
        return {"now": self.snapshot().to_dict(), "routine": self.routine_summary(), "voice_hint": self.voice_hint()}
