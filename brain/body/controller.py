"""Emulador do firmware do corpo: recebe os comandos do protocolo e move 16 "servos" com física simples.

É o mesmo papel que o ESP8266/ESP32 fará no robô de verdade (ver `firmware/esp_body`): ele não sabe
nada de emoção nem de linguagem — só interpola alvos com *easing*, soma camadas (postura de fundo
← gesto em keyframes ← olhar ← ritmo da fala ← respiração) e respeita a velocidade máxima de cada
servo. Toda a inteligência (que postura, que gesto, quando) fica no cérebro (`choreographer.py`).

`step(now)` deve ser chamado a cada quadro (30–60 Hz); `pose()` devolve os ângulos reais.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field

from .poses import GESTURES, NEUTRAL
from .protocol import JOINT_ORDER, JOINTS, clamp_joints

FW_NAME = "bip-body-sim/0.1"


def ease(kind: str, x: float) -> float:
    x = max(0.0, min(1.0, x))
    if kind == "linear":
        return x
    if kind == "in":
        return x * x
    if kind == "out":
        return 1 - (1 - x) * (1 - x)
    if kind == "bounce":
        return 1 - abs(math.cos(x * math.pi * 1.5)) * (1 - x) if x < 1 else 1.0
    return 0.5 - 0.5 * math.cos(math.pi * x)  # inout


@dataclass
class Tween:
    start: float
    target: float
    t0: float
    ms: float
    ease: str = "inout"

    def value(self, now: float) -> float:
        if self.ms <= 0:
            return self.target
        x = (now - self.t0) * 1000.0 / self.ms
        return self.start + (self.target - self.start) * ease(self.ease, x)

    def done(self, now: float) -> bool:
        return (now - self.t0) * 1000.0 >= self.ms


@dataclass
class Sequence:
    name: str
    keys: list[dict]
    t0: float
    loop: int = 0
    scale: float = 1.0
    release_ms: float = 400.0
    joints: tuple[str, ...] = ()
    base_at_start: dict[str, float] = field(default_factory=dict)

    @property
    def period_ms(self) -> float:
        return float(self.keys[-1]["t"]) if self.keys else 0.0

    @property
    def total_ms(self) -> float:
        return self.period_ms * (self.loop + 1) + self.release_ms

    def value(self, joint: str, base: float, now: float) -> float | None:
        """Alvo da junta neste instante, ou None quando o gesto não a mexe mais (terminou)."""
        el = (now - self.t0) * 1000.0
        if el >= self.total_ms:
            return None
        active_ms = self.period_ms * (self.loop + 1)
        if el >= active_ms:  # soltando: do último keyframe para a postura de fundo
            last = self._key_value(joint, self.period_ms)
            if last is None:
                return None
            x = (el - active_ms) / max(1.0, self.release_ms)
            tgt = base + (last - base) * self.scale
            return tgt + (base - tgt) * ease("inout", x)
        t = el % self.period_ms if self.period_ms > 0 else 0.0
        v = self._key_value(joint, t)
        if v is None:
            return None
        return base + (v - base) * self.scale

    def _key_value(self, joint: str, t: float) -> float | None:
        prev: dict | None = None
        prev_t = 0.0
        for k in self.keys:
            if joint in k["joints"]:
                if k["t"] >= t:
                    if prev is None:  # antes do primeiro keyframe da junta: parte da postura em que estava
                        start = self.base_at_start.get(joint)
                        if start is None:
                            return float(k["joints"][joint])
                        x = t / max(1.0, float(k["t"])) if k["t"] > 0 else 1.0
                        return start + (float(k["joints"][joint]) - start) * ease(k.get("ease", "inout"), x)
                    span = max(1.0, float(k["t"]) - prev_t)
                    x = (t - prev_t) / span
                    return float(prev["joints"][joint]) + (float(k["joints"][joint]) - float(prev["joints"][joint])) * ease(k.get("ease", "inout"), x)
                prev, prev_t = k, float(k["t"])
        if prev is not None:
            return float(prev["joints"][joint])
        return None


class ServoController:
    """16 servos virtuais. Camadas: base (postura) ← seq (gesto) ← look (olhar) ← talk (fala) ← idle (respiração)."""

    def __init__(self, now: float | None = None, seed: int | None = 7) -> None:
        now = now or time.time()
        self.out: dict[str, float] = dict(NEUTRAL)  # ângulo real (depois do limite de velocidade)
        self.base: dict[str, Tween] = {j: Tween(NEUTRAL[j], NEUTRAL[j], now, 0) for j in JOINT_ORDER}
        self.seq: Sequence | None = None
        self.look: dict[str, Tween] = {}
        self.talk_on = False
        self.talk_level = 0.0
        self._lvl = 0.0
        self.idle_on = True
        self.energy = 0.5
        self.last_t = now
        self.events: list[dict] = [{"ev": "hello", "fw": FW_NAME, "servos": len(JOINT_ORDER)}]
        self.rng = random.Random(seed)
        self._phase = {j: self.rng.uniform(0, 6.28) for j in JOINT_ORDER}
        self._glance = (0.0, 0.0, now - 10.0)
        self._glance_next = now + self.rng.uniform(3.0, 8.0)
        self._talk_t0 = now
        self.commands = 0
        self.last_seq_name: str | None = None

    # ------------------------------------------------------------ comandos
    def handle(self, cmd: dict, now: float | None = None) -> dict:
        now = now or time.time()
        self.commands += 1
        c = cmd.get("cmd")
        if c in ("pose", "base"):
            ms = float(cmd.get("ms", 400))
            ez = cmd.get("ease", "inout")
            for j, v in clamp_joints(cmd.get("joints", {})).items():
                self.base[j] = Tween(self._base_value(j, now), v, now, ms, ez)
            return {"ok": True, "cmd": c}
        if c == "seq":
            keys = cmd.get("keys") or []
            if not keys:
                return {"ok": False, "cmd": c, "error": "sem keyframes"}
            joints = tuple(sorted({j for k in keys for j in k.get("joints", {})}))
            rel = float(cmd.get("release_ms", GESTURES.get(cmd.get("name", ""), {}).get("release_ms", 400)))
            self.seq = Sequence(str(cmd.get("name", "gesto")), [{"t": float(k.get("t", 0)), "joints": clamp_joints(k.get("joints", {})), **({"ease": k["ease"]} if k.get("ease") else {})} for k in keys],
                                now, int(cmd.get("loop", 0)), float(cmd.get("scale", 1.0)), rel, joints, {j: self.out[j] for j in joints})
            self.last_seq_name = self.seq.name
            return {"ok": True, "cmd": c, "name": self.seq.name, "ms": int(self.seq.total_ms)}
        if c == "look":
            ms = float(cmd.get("ms", 300))
            for j, v in (("head_yaw", cmd.get("yaw")), ("head_pitch", cmd.get("pitch"))):
                if v is None:
                    continue
                cur = self.look[j].value(now) if j in self.look else 0.0
                self.look[j] = Tween(cur, float(v), now, ms, "out")
            return {"ok": True, "cmd": c}
        if c == "talk":
            on = bool(cmd.get("on", True))
            if on and not self.talk_on:
                self._talk_t0 = now
            self.talk_on = on
            self.talk_level = float(max(0.0, min(1.0, cmd.get("level", 0.5)))) if on else 0.0
            return {"ok": True, "cmd": c}
        if c == "idle":
            self.idle_on = bool(cmd.get("on", True))
            if "energy" in cmd:
                self.energy = float(max(0.0, min(1.0, cmd["energy"])))
            return {"ok": True, "cmd": c}
        if c == "stop":
            self.seq = None
            self.talk_on, self.talk_level = False, 0.0
            self.look = {}
            for j in JOINT_ORDER:
                self.base[j] = Tween(self.out[j], self.out[j], now, 0)
            return {"ok": True, "cmd": c}
        if c == "home":
            ms = float(cmd.get("ms", 800))
            self.seq, self.look = None, {}
            self.talk_on, self.talk_level = False, 0.0
            for j in JOINT_ORDER:
                self.base[j] = Tween(self._base_value(j, now), NEUTRAL[j], now, ms, "inout")
            return {"ok": True, "cmd": c}
        if c == "ping":
            return {"ok": True, "cmd": c, "fw": FW_NAME, "t": int(now * 1000)}
        return {"ok": False, "cmd": c, "error": "comando desconhecido"}

    def _base_value(self, j: str, now: float) -> float:
        return self.base[j].value(now)

    # ------------------------------------------------------------- camadas
    def _idle_offsets(self, now: float) -> dict[str, float]:
        """Vivo, mas quieto: respiração suave e, de vez em quando, uma olhadela curta — nada de balançar sem parar."""
        if not self.idle_on:
            return {}
        e = 0.5 + self.energy  # 0.5..1.5
        ph = self._phase
        breath = math.sin(2 * math.pi * 0.2 * now + ph["torso_pitch"])
        off = {"torso_pitch": 0.8 * breath, "l_shoulder": 0.7 * breath, "r_shoulder": 0.7 * breath, "head_pitch": 0.5 * breath}
        # olhadela: a cada 6–15 s a cabeça vai a um ponto próximo (±6°), segura ~1 s e volta
        if now >= self._glance_next:
            self._glance = (self.rng.uniform(-6.0, 6.0) * e, self.rng.uniform(-3.0, 2.5) * e, now)
            self._glance_next = now + self.rng.uniform(6.0, 15.0) / max(0.5, e)
        gy, gp, gt = self._glance
        el = now - gt
        if el < 2.4:
            k = ease("inout", el / 0.6) if el < 0.6 else (1.0 if el < 1.6 else 1.0 - ease("inout", (el - 1.6) / 0.8))
            off["head_yaw"] = gy * k
            off["head_pitch"] = off["head_pitch"] + gp * k
        # orelhas: uma tremidinha rara
        flick = math.sin(2 * math.pi * 0.09 * now + ph["ears"])
        if flick > 0.96:
            off["ears"] = 4.0 * e * (flick - 0.96) / 0.04 * math.sin(2 * math.pi * 7.0 * now)
        return off

    def _talk_offsets(self, now: float) -> dict[str, float]:
        """Fala: a cabeça acompanha as frases (devagar, pequeno) e os braços só marcam as ênfases (volume alto)."""
        if not self.talk_on and self._lvl < 0.02:
            return {}
        lvl = self._lvl
        t = now - self._talk_t0
        a = 0.8 + 3.2 * lvl
        head = a * (0.65 * math.sin(2 * math.pi * 1.7 * t) + 0.35 * math.sin(2 * math.pi * 0.55 * t + 0.7))
        yaw = (0.6 + 1.6 * lvl) * math.sin(2 * math.pi * 0.9 * t + 2.1)
        emphasis = max(0.0, lvl - 0.35) / 0.65  # 0 até volume médio; 1 bem alto
        beat = max(0.0, math.sin(2 * math.pi * 1.15 * t)) * emphasis
        beat2 = max(0.0, math.sin(2 * math.pi * 1.15 * t + math.pi)) * emphasis
        return {
            "head_pitch": head, "head_yaw": yaw, "head_roll": 0.6 * lvl * math.sin(2 * math.pi * 0.45 * t),
            "l_shoulder": 7.0 * beat, "r_shoulder": 7.0 * beat2, "l_elbow": 9.0 * beat, "r_elbow": 9.0 * beat2,
            "ears": 4.0 * lvl * math.sin(2 * math.pi * 3.1 * t),
            "torso_pitch": 1.0 * lvl * math.sin(2 * math.pi * 0.85 * t),
        }

    # ------------------------------------------------------------- passo
    def step(self, now: float | None = None) -> dict[str, float]:
        now = now or time.time()
        dt = max(0.0, min(0.1, now - self.last_t))
        self.last_t = now
        # envelope da fala com ataque rápido e queda suave
        target_lvl = self.talk_level if self.talk_on else 0.0
        k = 0.45 if target_lvl > self._lvl else 0.12
        self._lvl += (target_lvl - self._lvl) * k
        idle = self._idle_offsets(now)
        talk = self._talk_offsets(now)
        seq = self.seq
        seq_alive = False
        for j in JOINT_ORDER:
            base = self.base[j].value(now)
            target = base
            if seq is not None and j in seq.joints:
                v = seq.value(j, base, now)
                if v is not None:
                    target = v
                    seq_alive = True
            if j in self.look:
                target += self.look[j].value(now)
            target += talk.get(j, 0.0) + idle.get(j, 0.0)
            spec = JOINTS[j]
            target = max(spec.lo, min(spec.hi, target))
            # servo: velocidade limitada + resposta de primeira ordem
            step_max = spec.vmax * dt if dt > 0 else abs(target - self.out[j])
            delta = max(-step_max, min(step_max, target - self.out[j]))
            self.out[j] += delta * (1.0 if dt == 0 else min(1.0, 0.35 + dt * 14.0))
        if seq is not None and not seq_alive and (now - seq.t0) * 1000.0 >= seq.total_ms:
            self.events.append({"ev": "seq_done", "name": seq.name})
            self.seq = None
        return dict(self.out)

    # ------------------------------------------------------------ leitura
    def pose(self) -> dict[str, float]:
        return {j: round(v, 1) for j, v in self.out.items()}

    def drain_events(self) -> list[dict]:
        ev, self.events = self.events, []
        return ev

    def status(self) -> dict:
        return {"fw": FW_NAME, "talk": self.talk_on, "level": round(self._lvl, 2), "idle": self.idle_on, "energy": self.energy,
                "gesture": self.seq.name if self.seq else None, "commands": self.commands,
                "base": {j: round(t.target, 1) for j, t in self.base.items()}}
