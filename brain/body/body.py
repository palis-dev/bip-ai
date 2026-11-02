"""`Body`: o corpo do robô visto pelo cérebro e pelo simulador.

Recebe intenções de alto nível (emoção, gesto, falar, olhar) e manda os comandos do protocolo para o
transporte escolhido — e SEMPRE também para o emulador em processo, que é o que a janela desenha.
Assim, com o ESP ligado, a janela mostra o que o hardware recebeu; sem ESP, mostra o que ele receberia.

Nada aqui bloqueia: `tick()` roda uma vez por quadro (passo dos servos, gestos agendados, ritmo da fala,
olhar para quem está na câmera, telemetria para o painel) em poucas centenas de microssegundos.
"""

from __future__ import annotations

import json
import math
import time
from collections import deque
from typing import Callable

from .choreographer import Plan, plan_reply
from .controller import ServoController
from .drivers import BodyDriver, SimBodyDriver
from .poses import EMOTION_POSES, GESTURES, gesture_duration_ms
from .protocol import JOINT_ORDER, JOINTS, make


class Body:
    def __init__(self, driver: BodyDriver | None = None, *, mirror: SimBodyDriver | None = None, telemetry_hz: float = 5.0) -> None:
        self.mirror = mirror or SimBodyDriver(ServoController())
        self.driver: BodyDriver | None = driver if (driver is not None and not isinstance(driver, SimBodyDriver)) else None
        self.emotion = "neutro"
        self.intensity = 0.6
        self.energy = 0.5
        self.plan: Plan | None = None
        self.gesture_until = 0.0
        self.current_gesture: str | None = None
        self._scheduled: list[tuple[float, str, float]] = []
        self._talk_on = False
        self._talk_level = 0.0
        self._last_talk_sent = 0.0
        self._look = (0.0, 0.0)
        self._look_filtered: tuple[float, float] | None = None  # posição do rosto suavizada (a câmera treme)
        self._last_look_sent = 0.0
        self._mode: str | None = None
        self._next_beat = 0.0
        self._last_telemetry = 0.0
        self.telemetry_hz = telemetry_hz
        self.log: deque[dict] = deque(maxlen=60)
        self.on_command: list[Callable[[dict], None]] = []
        self.on_telemetry: list[Callable[[dict], None]] = []
        self.on_face: list[Callable[[dict], None]] = []  # eventos da tela (toque no botão, conectou/desconectou)
        self.face = None  # FaceLink: o rosto de verdade (ESP32 com a tela redonda), quando ligado
        self.commands = 0

    # ------------------------------------------------------------ transporte
    def send(self, cmd: dict, *, quiet: bool = False) -> dict | None:
        """Manda para o emulador (janela) e para o hardware, se houver. `quiet` = não entra no log (fala/olhar a 10 Hz)."""
        self.commands += 1
        resp = self.mirror.send(cmd)
        if self.driver is not None:
            self.driver.send(cmd)
        if not quiet:
            entry = {"ts": time.time(), "cmd": cmd, "line": json.dumps(cmd, ensure_ascii=False, separators=(",", ":")), "resp": resp}
            self.log.append(entry)
            for cb in list(self.on_command):
                try:
                    cb(entry)
                except Exception:  # noqa: BLE001
                    pass
        return resp

    def _to_face(self, method: str, *args) -> None:
        """O rosto recebe as mesmas intenções; um problema na tela nunca derruba o corpo."""
        if self.face is not None:
            try:
                getattr(self.face, method)(*args)
            except Exception:  # noqa: BLE001
                pass

    # -------------------------------------------------------------- intenções
    def express(self, emotion: str, intensity: float | None = None, *, ms: int = 600) -> dict:
        """Postura de fundo da emoção. Intensidade: quão forte o robô está sentindo (0..1)."""
        from .choreographer import EMOTION_ENERGY, emotion_pose

        if emotion not in EMOTION_POSES:
            emotion = "neutro"
        if intensity is not None:
            self.intensity = max(0.0, min(1.0, intensity))
        self.emotion = emotion
        self.energy = EMOTION_ENERGY.get(emotion, 0.5) * (0.6 + 0.4 * self.intensity)
        pose = emotion_pose(emotion, self.intensity)
        self.send(make("base", joints=pose, ms=ms, ease="inout"))
        self.send(make("idle", on=True) | {"energy": round(self.energy, 2)}, quiet=True)
        self._to_face("expression", emotion, self.intensity)
        return pose

    def gesture(self, name: str, scale: float = 1.0, *, face: bool = True) -> int:
        """Dispara um gesto da biblioteca. Devolve a duração em ms (0 se não existe). `face=False`: o rosto já reagiu sozinho."""
        g = GESTURES.get(name)
        if not g:
            return 0
        cmd = make("seq", name=name, keys=g["keys"], loop=g.get("loop", 0), scale=scale)
        cmd["release_ms"] = g.get("release_ms", 400)
        self.send(cmd)
        dur = gesture_duration_ms(name)
        self.current_gesture = name
        self.gesture_until = time.time() + dur / 1000.0
        if face:
            self._to_face("gesture", name)
        return dur

    def talk(self, on: bool, level: float = 0.5, *, measured: bool = True) -> None:
        """Fala ligada/desligada com o volume do áudio (0..1). Reenvia no máximo ~10×/s e só quando muda.
        `measured=False`: volume inventado (sem envelope do áudio) — o servo usa, a boca do rosto fala sozinha."""
        now = time.time()
        level = max(0.0, min(1.0, level))
        changed = on != self._talk_on or abs(level - self._talk_level) > 0.08
        if not changed and (now - self._last_talk_sent) < 0.5:
            return
        if changed and on and (now - self._last_talk_sent) < 0.1 and self._talk_on:
            return
        self._talk_on, self._talk_level, self._last_talk_sent = on, level, now
        self.send(make("talk", on=on, level=level), quiet=True)
        self._to_face("talk", on, level if measured else None)

    def look_at(self, nx: float, ny: float, *, ms: int = 450) -> None:
        """Olhar para um ponto da imagem da câmera: nx, ny em −1..1 (0,0 = centro). Positivo em x = pessoa à direita da imagem.
        A posição é suavizada (a caixa do rosto treme) e só vira comando quando muda de verdade — a cabeça não fica tremendo."""
        if self._look_filtered is None:
            self._look_filtered = (nx, ny)
        else:
            fx, fy = self._look_filtered
            self._look_filtered = (fx + (nx - fx) * 0.25, fy + (ny - fy) * 0.25)
        sx, sy = self._look_filtered
        if abs(sx) < 0.12:
            sx = 0.0  # rosto quase no centro: cabeça reta
        yaw = max(-32.0, min(32.0, -sx * 34.0))
        pitch = max(-14.0, min(14.0, -sy * 14.0))
        now = time.time()
        if abs(yaw - self._look[0]) < 4.0 and abs(pitch - self._look[1]) < 3.0:
            return
        if now - self._last_look_sent < 0.3:
            return
        self._look, self._last_look_sent = (yaw, pitch), now
        self.send(make("look", yaw=yaw, pitch=pitch, ms=ms), quiet=True)
        self._to_face("look", yaw, pitch)

    def look_center(self) -> None:
        self._look_filtered = None
        if self._look != (0.0, 0.0):
            self._look = (0.0, 0.0)
            self.send(make("look", yaw=0.0, pitch=0.0, ms=700), quiet=True)
            self._to_face("look", 0.0, 0.0)

    # posturas por modo: ouvindo (inclina para a frente, orelhas em pé), pensando (mão no queixo), senão a da emoção
    _MODE_BLEND = {"listening": ("ouvindo", 0.7), "thinking": ("pensativo", 0.8)}

    def _apply_mode(self, mode: str) -> None:
        from .choreographer import emotion_pose

        if mode in self._MODE_BLEND:
            name, w = self._MODE_BLEND[mode]
            emo = emotion_pose(self.emotion, self.intensity)
            over = emotion_pose(name, 1.0)
            pose = {j: emo[j] + (over[j] - emo[j]) * w for j in emo}
            self.send(make("base", joints=pose, ms=500, ease="inout"), quiet=True)
        else:
            self.send(make("base", joints=emotion_pose(self.emotion, self.intensity), ms=600, ease="inout"), quiet=True)

    def home(self) -> None:
        self._scheduled.clear()
        self.emotion, self.current_gesture = "neutro", None
        self.send(make("home", ms=800))

    def stop(self) -> None:
        self._scheduled.clear()
        self.current_gesture = None
        self.send(make("stop"))

    # -------------------------------------------------------------- coreografia
    def perform(self, text: str, emotion: str, *, intensity: float | None = None, directions: list[str] | None = None,
                reactions: list[str] | None = None) -> Plan:
        """Resposta do cérebro → postura + gestos agendados ao longo da fala. Devolve o plano (e o texto limpo em `plan.text`)."""
        if intensity is None:
            intensity = self.intensity
        plan = plan_reply(text, emotion, intensity=intensity, directions=directions, reactions=reactions)
        self.plan = plan
        self.express(emotion, intensity)
        self._to_face("say", plan.text or text)  # a boca da tela fala estas sílabas
        now = time.time()
        self._scheduled = [(now + at, name, scale) for at, name, scale in plan.gestures]
        return plan

    def react(self, kind: str) -> int:
        """Reação imediata a um evento emocional (ofensa, elogio, piada…)."""
        from .poses import REACTIONS

        if kind not in REACTIONS:
            return 0
        name, scale = REACTIONS[kind]
        return self.gesture(name, scale)

    def sleep(self, on: bool) -> None:
        """Dormir de verdade (o rosto apaga a luz e ronca); acorda com `sleep(False)`, com o botão ou se falar."""
        if on:
            self.express("sono", self.intensity)
        self._to_face("sleep", on)

    # ------------------------------------------------------------------- tick
    def tick(self, now: float | None = None, *, mode: str | None = None, level: float = 0.0, face: tuple[float, float] | None = None) -> dict[str, float]:
        """Um quadro: gestos agendados, fala, olhar, passo dos servos emulados, telemetria. Devolve a pose para desenhar."""
        now = now or time.time()
        due = [g for g in self._scheduled if g[0] <= now]
        if due:
            self._scheduled = [g for g in self._scheduled if g[0] > now]
            for _, name, scale in due:
                if now < self.gesture_until - 0.2:  # já tem gesto rolando: deixa este para quando acabar
                    self._scheduled.append((self.gesture_until, name, scale))
                    continue
                self.gesture(name, scale)
        if mode is not None and mode != self._mode:  # mudou de modo: a postura acompanha (ouvindo → inclina; pensando → mão no queixo)
            self._mode = mode
            self._apply_mode(mode)
            self._to_face("mode", mode)
            if mode == "speaking":
                self._next_beat = now + 3.5
        if mode is not None:
            if mode == "speaking":
                # sem envelope de áudio (fala por `say`), um volume sintético que respira entre 0.25 e 0.55
                synth = 0.3 + 0.25 * (0.5 + 0.5 * math.sin(now * 2.1) * math.sin(now * 0.7))
                self.talk(True, level if level > 0 else synth, measured=level > 0)
                # uma "batida" de vez em quando enquanto fala, se não há gesto rolando: inclinar a cabeça, concordar
                if now >= self._next_beat and self.current_gesture is None and not self._scheduled:
                    self.gesture("inclinar" if int(now) % 2 else "concordar", 0.45)
                    self._next_beat = now + 4.0 + (int(now * 7) % 4)
            elif self._talk_on:
                self.talk(False, 0.0)
        self._to_face("seen", face is not None)
        if face is not None:
            self.look_at(*face)
        elif now - self._last_look_sent > 4.0 and self._look != (0.0, 0.0):
            self.look_center()
        if now >= self.gesture_until:
            self.current_gesture = None
        self.mirror.step(now)
        for ev in self.mirror.events():
            if ev.get("ev") == "seq_done" and self.current_gesture == ev.get("name"):
                self.current_gesture = None
        if self.driver is not None:
            self.driver.step(now)
        if self.face is not None:
            for ev in self.face.events():
                for cb in list(self.on_face):
                    try:
                        cb(ev)
                    except Exception:  # noqa: BLE001
                        pass
        if self.telemetry_hz and now - self._last_telemetry >= 1.0 / self.telemetry_hz and self.on_telemetry:
            self._last_telemetry = now
            data = self.telemetry()
            for cb in list(self.on_telemetry):
                try:
                    cb(data)
                except Exception:  # noqa: BLE001
                    pass
        return self.pose()

    # ---------------------------------------------------------------- leitura
    def pose(self) -> dict[str, float]:
        """Ângulos reais: telemetria do hardware quando há, senão o emulador."""
        if self.driver is not None:
            p = self.driver.pose()
            if p:
                return {j: p.get(j, self.mirror.controller.out[j]) for j in JOINT_ORDER}
        return self.mirror.pose()

    def telemetry(self) -> dict:
        return {"pose": self.pose(), "emotion": self.emotion, "intensity": round(self.intensity, 2), "energy": round(self.energy, 2),
                "gesture": self.current_gesture, "talk": self._talk_on, "level": round(self._talk_level, 2), "look": [round(v, 1) for v in self._look]}

    def to_dict(self) -> dict:
        return {
            **self.telemetry(), "commands": self.commands,
            "driver": self.driver.status() if self.driver is not None else {"driver": "sim", "connected": True},
            "face": self.face.status() if self.face is not None else None,
            "mirror": self.mirror.status(),
            "joints": [{"name": j.name, "channel": j.channel, "lo": j.lo, "hi": j.hi, "vmax": j.vmax, "label": j.label, "group": j.group} for j in JOINTS.values()],
            "gestures": [{"name": n, "label": g.get("label", n), "ms": gesture_duration_ms(n)} for n, g in GESTURES.items()],
            "emotions": list(EMOTION_POSES),
            "plan": self.plan.to_dict() if self.plan else None,
            "log": [{"ts": e["ts"], "line": e["line"], "resp": e.get("resp")} for e in list(self.log)[-30:]],
        }

    def close(self) -> None:
        if self.driver is not None:
            self.driver.close()
        if self.face is not None:
            self.face.close()
