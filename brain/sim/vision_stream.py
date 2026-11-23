"""Visão contínua: a câmera como sentido, não como ferramenta.

Uma thread observa a câmera o tempo todo e, sempre que a cena muda (ou de tempos em tempos), pede ao
modelo multimodal LOCAL uma descrição curta em JSON — quem/o que está na frente, fazendo o quê, animais,
objetos, expressões, luz, o que mudou. O resultado vira a `Scene` do agente, que entra no bloco
"## Agora" do prompt (local, nuvem pseudonimizada e voz em tempo real), alimenta o sentimento
(expressões vistas), os sentidos e a memória (observações notáveis viram episódios para a consolidação).

Custo sob controle: só descreve quando a imagem mudou de verdade (diferença de quadros + presença) e
respeita um intervalo mínimo; parado e sem ninguém, espaça muito; nunca roda enquanto o cérebro está
respondendo (o Ollama atende um pedido por vez — a conversa tem prioridade). Estas imagens (os olhos do Bip) nunca saem de casa: `cena` é uma decisão trancada no roteador de modelos.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

import numpy as np

from brain.core.scheduler import Priority
from brain.llm.client import image_message

if TYPE_CHECKING:
    from brain.config import Settings
    from brain.core.agent import Agent

    from .perception import Perception

SCENE_PROMPT = (
    "Você é os olhos de um mini robô de estimação que mora numa casa. Descreva a imagem da câmera em JSON, curto e concreto, "
    "em português do Brasil, sem inventar nada que não esteja visível:\n"
    '{"cena": "1 ou 2 frases do que está acontecendo (quem ou o que está na frente, fazendo o quê, onde)", '
    '"pessoas": <número de pessoas visíveis>, "animais": ["ex.: gato laranja"], "objetos": ["até 4 objetos em destaque"], '
    '"expressoes": ["ex.: sorrindo", "cansado"], "luz": "clara" | "normal" | "escura", '
    '"mudanca": "o que mudou em relação à cena anterior, ou \'\' se nada relevante"}\n'
    "Cena anterior: {previous}\n"
    "Pessoas que o robô já reconheceu na frente: {known}."
)

# perguntas em que a pessoa quer que o robô use a visão agora (vão com a imagem para o modelo local)
VISUAL_QUESTION_RE = re.compile(
    r"\b(o que (voc[eê] )?(est[aá]|t[aá]) vendo|o que (voc[eê] )?v[eê]\b|(t[aá]|est[aá]) vendo (isso|isto|aqui|ele|ela|o que)|"
    r"que (é|e) isso|o que (é|e) (isso|isto|aquilo)|olha (isso|isto|aqui|pra c[aá]|pra isso|pra ele|pra ela|s[oó])|consegue ver|"
    r"o que tem (aqui|na minha m[aã]o|atr[aá]s de mim)|quem (é|e) (esse|essa|este|esta|ele|ela) aqui|que bicho|que animal|"
    r"que cor (é|e) (isso|essa|esse)|o que eu (t[oô]|estou) (segurando|mostrando|vestindo)|(me )?descreve (a cena|o que|a sala|o ambiente)|"
    r"como (eu )?(t[oô]|estou) (hoje|agora|vestid)|reconhece (isso|isto)|l[eê] (isso|isto|aqui|pra mim)|quantos? (\w+ )?(tem|h[aá]) (aqui|na|no|ali))",
    re.IGNORECASE,
)


@dataclass
class Scene:
    ts: float
    text: str
    people: int = 0
    animals: list[str] = field(default_factory=list)
    objects: list[str] = field(default_factory=list)
    expressions: list[str] = field(default_factory=list)
    light: str = ""
    change: str = ""
    latency_s: float = 0.0
    model: str = ""

    def age(self, now: float | None = None) -> float:
        return max(0.0, (now or time.time()) - self.ts)

    def line(self, now: float | None = None) -> str:
        """Linha do bloco 'Agora'."""
        age = self.age(now)
        when = "agora" if age < 8 else (f"há {int(age)} s" if age < 90 else f"há {int(age // 60)} min")
        return f"{self.text.rstrip('.')}. ({when})"

    def to_dict(self) -> dict:
        return {"ts": self.ts, "text": self.text, "people": self.people, "animals": self.animals, "objects": self.objects, "expressions": self.expressions,
                "light": self.light, "change": self.change, "latency_s": round(self.latency_s, 2), "model": self.model, "age_s": round(self.age(), 1)}


def parse_scene(raw: str, *, ts: float, latency_s: float = 0.0, model: str = "") -> Scene | None:
    """JSON do modelo → Scene. Tolerante: cercas de código, texto solto (vira só a frase da cena)."""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    data: dict | None = None
    try:
        obj = json.loads(text)
        data = obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                obj = json.loads(m.group(0))
                data = obj if isinstance(obj, dict) else None
            except json.JSONDecodeError:
                data = None
    if data is None:
        plain = re.sub(r"^\[[^\]]*\]\s*", "", text).strip()
        if 6 <= len(plain) <= 300:
            return Scene(ts=ts, text=plain, latency_s=latency_s, model=model)
        return None
    cena = str(data.get("cena") or data.get("scene") or "").strip()
    if not cena:
        return None

    def _list(key: str) -> list[str]:
        v = data.get(key)
        if isinstance(v, str):
            v = [v] if v.strip() else []
        return [str(x).strip() for x in (v or []) if str(x).strip()][:6]

    try:
        people = int(data.get("pessoas", 0) or 0)
    except (TypeError, ValueError):
        people = 0
    return Scene(ts=ts, text=cena[:300], people=max(0, people), animals=_list("animais"), objects=_list("objetos"), expressions=_list("expressoes"),
                 light=str(data.get("luz") or "").strip()[:12], change=str(data.get("mudanca") or "").strip()[:200], latency_s=latency_s, model=model)


def frame_signature(frame: np.ndarray) -> np.ndarray:
    """Miniatura em cinza (24×32) para medir mudança entre quadros."""
    small = frame[::max(1, frame.shape[0] // 24), ::max(1, frame.shape[1] // 32)]
    gray = small.mean(axis=2) if small.ndim == 3 else small
    return gray.astype(np.float32)[:24, :32]


class VisionStream:
    """Observa a câmera e mantém `agent.scene` atualizada com o modelo multimodal local."""

    def __init__(self, agent: "Agent", perception: "Perception", settings: "Settings", *, jpeg: Callable[[np.ndarray], str] | None = None,
                 is_busy: Callable[[], bool] | None = None) -> None:
        self.agent = agent
        self.perception = perception
        self.s = settings
        self._jpeg = jpeg
        self._is_busy = is_busy or (lambda: False)
        self.enabled = bool(settings.vision_stream_enabled)
        self.last_sig: np.ndarray | None = None
        self.last_ts = 0.0
        self.last_presence: tuple[int, int] = (0, 0)  # (conhecidos, desconhecidos) na última descrição
        self.force = threading.Event()
        self.history: deque[Scene] = deque(maxlen=12)
        self.stats = {"descricoes": 0, "puladas_ocupado": 0, "erros": 0, "ultima_latencia_s": 0.0}
        self.on_scene: list[Callable[[Scene], None]] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.running = False
        self._last_obs_ts = 0.0

    # ------------------------------------------------------------ decisão
    def change_score(self, frame: np.ndarray) -> float:
        sig = frame_signature(frame)
        if self.last_sig is None or self.last_sig.shape != sig.shape:
            return 1.0
        return float(np.mean(np.abs(sig - self.last_sig)) / 255.0)

    def should_describe(self, frame: np.ndarray | None, now: float) -> tuple[bool, str]:
        if frame is None or not self.enabled:
            return False, "sem quadro"
        if self.force.is_set():
            return True, "pedido"
        since = now - self.last_ts
        if since < self.s.vision_min_interval_s:
            return False, "intervalo mínimo"
        known = sum(1 for eid, _ in self.perception.present() if eid is not None)
        unknown = sum(1 for eid, _ in self.perception.present() if eid is None)
        presence_changed = (known, unknown) != self.last_presence
        change = self.change_score(frame)
        if presence_changed:
            return True, f"presença mudou ({known} conhecidos, {unknown} desconhecidos)"
        if change >= self.s.vision_change_threshold:
            return True, f"cena mudou ({change:.2f})"
        anyone = (known + unknown) > 0
        if since >= (self.s.vision_max_interval_s if anyone else self.s.vision_idle_interval_s):
            return True, "revisão periódica"
        return False, "parado"

    # ------------------------------------------------------------ descrição
    def describe(self, frame: np.ndarray, now: float | None = None, *, reason: str = "") -> Scene | None:
        """Pede ao modelo local uma descrição do quadro e atualiza o agente. Síncrono (1–4 s na CPU/GPU local)."""
        now = now or time.time()
        agent = self.agent
        known_names = [n for eid, n in self.perception.present() if eid is not None and n]
        prev = self.history[-1].text if self.history else "(nenhuma)"
        prompt = SCENE_PROMPT.replace("{previous}", prev).replace("{known}", ", ".join(known_names) or "ninguém")
        jpeg = self._jpeg(frame) if self._jpeg else None
        if jpeg is None:
            from .camera import to_jpeg_b64

            jpeg = to_jpeg_b64(frame, min(self.s.vision_max_side, 512))
        t0 = time.perf_counter()
        agent.inflight += 1  # a evolução e outros trabalhos de fundo esperam; a conversa não (ela só fica atrás na fila do modelo)
        try:
            res = agent.models.chat("cena", [{"role": "system", "content": "Você responde apenas JSON válido."}, image_message(prompt, jpeg)],
                                   thinking=False, json_mode=True, max_tokens=self.s.vision_max_tokens, timeout_s=30.0)
        except Exception as exc:  # noqa: BLE001
            self.stats["erros"] += 1
            self.stats["ultimo_erro"] = str(exc)[:160]
            self.last_ts = now  # não martela um backend fora do ar
            return None
        finally:
            agent.inflight -= 1
        latency = time.perf_counter() - t0
        scene = parse_scene(res.text, ts=now, latency_s=latency, model=getattr(res, "model", ""))
        self.last_sig = frame_signature(frame)
        self.last_ts = now
        self.last_presence = (sum(1 for eid, _ in self.perception.present() if eid is not None), sum(1 for eid, _ in self.perception.present() if eid is None))
        self.stats["ultima_latencia_s"] = round(latency, 2)
        self.force.clear()
        if scene is None:
            self.stats["erros"] += 1
            return None
        self.stats["descricoes"] += 1
        self.history.append(scene)
        with agent.lock:
            agent.set_scene(scene, reason=reason)
            self._note_observation(scene, now)
        for cb in list(self.on_scene):
            try:
                cb(scene)
            except Exception:  # noqa: BLE001
                pass
        return scene

    def _note_observation(self, scene: Scene, now: float) -> None:
        """Mudanças notáveis viram observações (episódios) para a memória consolidar depois.
        Algo novo de verdade (um animal, alguém chegou/saiu, objeto novo) pode entrar logo; o resto, no máximo 1/min."""
        prev = self.history[-2] if len(self.history) >= 2 else None
        new_animals = set(scene.animals) - (set(prev.animals) if prev else set())
        new_objects = set(scene.objects) - (set(prev.objects) if prev else set())
        people_changed = prev is not None and scene.people != prev.people
        notable = bool(scene.change) and len(scene.change) > 8 and (new_animals or people_changed or new_objects)
        first = prev is None and (scene.animals or scene.people)
        if not (notable or first):
            return
        if now - self._last_obs_ts < (3.0 if notable else 60.0):
            return
        text = f"vi pela câmera: {scene.text}" + (f" (mudou: {scene.change})" if scene.change else "")
        self.agent.observe(text[:240])
        self._last_obs_ts = now

    # ------------------------------------------------------------ loop
    def step(self, now: float | None = None) -> Scene | None:
        """Um passo do laço (também usado pelos testes): decide e, se for o caso, descreve."""
        now = now or time.time()
        frame, _ = self.perception.snapshot()
        ok, reason = self.should_describe(frame, now)
        if not ok:
            return None
        if self._is_busy():  # o cérebro está respondendo: a conversa tem prioridade no modelo local
            self.stats["puladas_ocupado"] += 1
            return None
        assert frame is not None
        return self.describe(frame, now, reason=reason)

    def request(self) -> None:
        """Pede uma descrição nova assim que possível (alguém apontou a câmera para algo)."""
        self.force.set()

    def refresh_now(self, timeout_s: float = 6.0) -> Scene | None:
        """Descrição síncrona do quadro atual (antes de responder a uma pergunta visual)."""
        frame, _ = self.perception.snapshot()
        if frame is None or not self.enabled:
            return None
        return self.describe(frame, time.time(), reason="pergunta visual")

    def start(self) -> None:
        if not self.enabled or (self._thread is not None and self._thread.is_alive()):
            return
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._loop, name="visao-continua", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.running = False

    def _loop(self) -> None:
        loop = getattr(self.agent, "loop", None)
        if loop is not None:  # tudo que esta thread pedir ao modelo entra na faixa como trabalho de fundo
            loop.priority(Priority.BACKGROUND, "visão").__enter__()
        while not self._stop.is_set():
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001 - a visão nunca derruba o robô
                self.stats["erros"] += 1
                self.stats["ultimo_erro"] = str(exc)[:160]
            self._stop.wait(0.5)
        self.running = False

    def to_dict(self) -> dict:
        scene = self.agent.scene
        return {"enabled": self.enabled, "running": self.running, "scene": scene.to_dict() if scene else None,
                "history": [s.to_dict() for s in list(self.history)[-6:]], "stats": dict(self.stats),
                "settings": {"min_interval_s": self.s.vision_min_interval_s, "max_interval_s": self.s.vision_max_interval_s,
                             "idle_interval_s": self.s.vision_idle_interval_s, "change_threshold": self.s.vision_change_threshold}}
