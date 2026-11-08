"""O rosto do robô numa janela — o "display" do hardware final.

Desenha olhos e boca por emoção, pisca, deixa o olhar vagar, anima a boca enquanto fala,
mostra um medidor quando está ouvindo e, opcionalmente, a câmera em miniatura com os rostos
reconhecidos e um painel de depuração.

`FaceRenderer` só desenha (testável sem GUI); `FaceWindow` mostra com OpenCV.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    Image = ImageDraw = ImageFont = None  # type: ignore[assignment]

from .perception import Face

BASE_W, BASE_H = 960, 540  # as coordenadas abaixo são neste sistema; `scale` redimensiona tudo
BG = (34, 30, 28)  # BGR
EYE = (240, 200, 70)
PUPIL = (60, 40, 20)
MOUTH = (240, 200, 70)
ALERT = (48, 48, 255)  # BGR: vermelho do alarme (toque contínuo no metal)
BLUSH = (120, 110, 230)
TEXT = (235, 235, 235)
DIM = (150, 150, 150)
KNOWN = (120, 220, 120)
UNKNOWN_C = (80, 200, 240)
LISTEN = (120, 220, 120)
SPEAK = (240, 200, 70)

STYLE: dict[str, dict] = {
    "neutro": dict(eye_w=1.0, eye_h=1.0, lid=0.0, tilt=0.0, mouth=0.15, open=0.0),
    "feliz": dict(eye_w=1.0, eye_h=0.8, lid=0.1, tilt=0.0, mouth=0.9, open=0.15),
    "carinhoso": dict(eye_w=1.0, eye_h=0.5, lid=0.0, tilt=0.0, mouth=0.8, open=0.0, arc=True, blush=True),
    "curioso": dict(eye_w=1.0, eye_h=1.0, lid=0.0, tilt=0.0, mouth=0.25, open=0.3, asym=0.3),
    "surpreso": dict(eye_w=1.15, eye_h=1.25, lid=0.0, tilt=0.0, mouth=0.0, open=0.9),
    "triste": dict(eye_w=1.0, eye_h=0.85, lid=0.15, tilt=-0.4, mouth=-0.8, open=0.0),
    "sono": dict(eye_w=1.0, eye_h=0.22, lid=0.0, tilt=0.0, mouth=0.1, open=0.1, zzz=True),
    "animado": dict(eye_w=1.15, eye_h=1.2, lid=0.0, tilt=0.0, mouth=1.0, open=0.5, sparkle=True),
    "pensativo": dict(eye_w=1.0, eye_h=0.95, lid=0.28, tilt=-0.08, mouth=0.05, open=0.0, gaze=(0.5, -0.45)),
    "ouvindo": dict(eye_w=1.05, eye_h=1.1, lid=0.0, tilt=0.0, mouth=0.2, open=0.0, gaze=(0.0, 0.0)),
    "irritado": dict(eye_w=1.0, eye_h=0.85, lid=0.25, tilt=0.35, mouth=-0.35, open=0.0),
    "ironico": dict(eye_w=1.0, eye_h=0.9, lid=0.2, tilt=0.0, mouth=0.35, open=0.0, asym=0.35, smirk=1.0, gaze=(0.35, -0.2)),
    "confuso": dict(eye_w=1.0, eye_h=1.05, lid=0.0, tilt=0.0, mouth=0.0, open=0.15, asym=0.5, gaze=(0.4, -0.3)),
    "envergonhado": dict(eye_w=1.0, eye_h=0.8, lid=0.15, tilt=0.0, mouth=0.3, open=0.0, blush=True, gaze=(0.3, 0.4)),
    "alerta": dict(eye_w=1.1, eye_h=1.1, lid=0.2, tilt=0.3, mouth=-0.3, open=0.25, color=ALERT),
}

MODES = ("idle", "listening", "thinking", "speaking")

_FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
]


def _font(size: int):
    if ImageFont is None:
        return None
    for p in _FONT_CANDIDATES:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow antigo
        return ImageFont.load_default()


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        cur = ""
        for w in paragraph.split():
            trial = f"{cur} {w}".strip()
            if draw.textlength(trial, font=font) <= max_width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines


@dataclass
class FaceState:
    emotion: str = "neutro"
    expression: str = ""  # vazio mantém os chamadores antigos; desconhecido vira neutro
    reduced_motion: bool = False
    mode: str = "idle"  # idle | listening | thinking | speaking
    subtitle: str = ""  # o que o robô disse
    caption: str = ""  # o que a pessoa disse (transcrição)
    status: list[str] = field(default_factory=list)
    present: list[str] = field(default_factory=list)
    level: float = 0.0  # nível do microfone 0..1
    debug: bool = True
    show_camera: bool = True
    hint: str = ""
    badge: str = ""  # ex.: "mudo", "sem conexão"
    # corpo (16 servos emulados ou telemetria do ESP): quando há pose, a janela desenha o robô inteiro
    show_body: bool = True
    scene: str = ""  # o que a visão contínua está vendo (resumo para o painel de depuração)
    body_pose: dict | None = None
    body_info: dict = field(default_factory=dict)  # gesture, driver, last_cmd

    # compat com código antigo
    @property
    def busy(self) -> bool:
        return self.mode == "thinking"


class FaceRenderer:
    def __init__(self, robot_name: str = "Bip", seed: int | None = None, scale: float = 1.0) -> None:
        if cv2 is None:
            raise RuntimeError("opencv não instalado: pip install -e '.[sim]'")
        self.robot_name = robot_name
        self.k = float(scale)
        self.W, self.H = int(BASE_W * self.k), int(BASE_H * self.k)
        self.rng = random.Random(seed)
        self.font_big = _font(self._i(26))
        self.font_small = _font(self._i(18))
        self.font_caption = _font(self._i(22))
        self.next_blink = time.time() + self.rng.uniform(2, 5)
        self.blink_until = 0.0
        self.gaze = (0.0, 0.0)
        self.gaze_target = (0.0, 0.0)
        self.next_gaze = time.time() + self.rng.uniform(1, 3)
        self._style: dict[str, float] | None = None
        self._style_at: float | None = None
        self._body = None  # BodyRenderer, criado na primeira vez que há pose

    def _i(self, v: float) -> int:
        return int(round(v * self.k))

    def _th(self, v: float) -> int:
        return max(1, int(round(v * self.k)))

    # ------------------------------------------------------------ animação
    def _tick(self, now: float) -> None:
        if now >= self.next_blink and now >= self.blink_until:
            self.blink_until = now + 0.12
            self.next_blink = now + self.rng.uniform(2.5, 6.0)
        if now >= self.next_gaze:
            self.gaze_target = (self.rng.uniform(-0.5, 0.5), self.rng.uniform(-0.3, 0.3))
            self.next_gaze = now + self.rng.uniform(1.5, 4.0)
        gx, gy = self.gaze
        tx, ty = self.gaze_target
        self.gaze = (gx + (tx - gx) * 0.15, gy + (ty - gy) * 0.15)

    # -------------------------------------------------------------- partes
    def _eye(self, img, cx: int, cy: int, st: dict, blink: bool, side: int, gaze: tuple[float, float]) -> None:
        ew, eh = self._i(62), self._i(78)
        w = int(ew * st["eye_w"] * (1 + st.get("asym", 0.0) * (0.5 if side > 0 else -0.5)))
        h = int(eh * st["eye_h"])
        if blink:
            h = self._i(6)
        if st.get("arc") and not blink:
            cv2.ellipse(img, (cx, cy + self._i(10)), (w, h), 0, 180, 360, st.get("color", EYE), self._th(14), cv2.LINE_AA)
            return
        cv2.ellipse(img, (cx, cy), (w, max(h, self._i(4))), 0, 0, 360, st.get("color", EYE), -1, cv2.LINE_AA)
        if h > self._i(20):
            px = int(cx + gaze[0] * w * 0.45)
            py = int(cy + gaze[1] * h * 0.45)
            cv2.circle(img, (px, py), max(self._i(6), int(min(w, h) * 0.28)), PUPIL, -1, cv2.LINE_AA)
            cv2.circle(img, (px - self._i(6), py - self._i(8)), self._i(5), (255, 255, 255), -1, cv2.LINE_AA)
        lid = st.get("lid", 0.0)
        tilt = st.get("tilt", 0.0) * side * -1
        if lid > 0 or tilt != 0:
            top = cy - h
            cut = int(h * 2 * lid)
            dy = int(w * tilt)
            pad = self._i(4)
            pts = np.array([
                [cx - w - pad, top - self._i(60)], [cx + w + pad, top - self._i(60)],
                [cx + w + pad, top + cut + dy], [cx - w - pad, top + cut - dy],
            ], dtype=np.int32)
            cv2.fillPoly(img, [pts], BG, cv2.LINE_AA)

    def _mouth(self, img, cx: int, cy: int, st: dict, talk: float) -> None:
        curve = st.get("mouth", 0.0)
        opening = max(st.get("open", 0.0), talk)
        if opening > 0.2:
            cv2.ellipse(img, (cx, cy), (self._i(22 + 18 * opening), self._i(10 + 30 * opening)), 0, 0, 360, st.get("color", MOUTH), -1, cv2.LINE_AA)
            if talk > 0.2 and curve > 0.3:  # sorriso por baixo da boca aberta
                cv2.ellipse(img, (cx, cy - self._i(4)), (self._i(55), self._i(18 + 14 * opening)), 0, 20, 160, st.get("color", MOUTH), self._th(6), cv2.LINE_AA)
            return
        smirk = st.get("smirk", 0.0)
        if smirk and opening <= 0.2:  # sorrisinho de canto (ironia)
            cv2.ellipse(img, (cx + self._i(12), cy - self._i(6)), (self._i(44), self._i(14)), -14 * smirk, 20, 150, st.get("color", MOUTH), self._th(8), cv2.LINE_AA)
            return
        if abs(curve) < 0.05:
            cv2.line(img, (cx - self._i(40), cy), (cx + self._i(40), cy), st.get("color", MOUTH), self._th(8), cv2.LINE_AA)
            return
        axes = (self._i(50 + 20 * abs(curve)), self._i(10 + 28 * abs(curve)))
        if curve > 0:
            cv2.ellipse(img, (cx, cy - self._i(10)), axes, 0, 15, 165, st.get("color", MOUTH), self._th(8), cv2.LINE_AA)
        else:
            cv2.ellipse(img, (cx, cy + self._i(25)), axes, 0, 195, 345, st.get("color", MOUTH), self._th(8), cv2.LINE_AA)

    def _text(self, img, lines) -> np.ndarray:
        if Image is None:
            for text, (x, y), _, color in lines:
                cv2.putText(img, text, (x, y + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 1, cv2.LINE_AA)
            return img
        pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil)
        for text, (x, y), font, color in lines:
            draw.text((x, y), text, font=font, fill=(color[2], color[1], color[0]))
        return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)

    def _wrapped(self, text: str, font, max_width: int, max_lines: int) -> list[str]:
        if Image is None:
            return [text[:90]]
        draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        return _wrap(draw, text, font, max_width)[-max_lines:]

    def _expression_style(self, emotion: str, now: float, reduced: bool) -> dict:
        """Interpola só a geometria; limita sobrancelhas, sorriso e abertura da boca."""
        target = STYLE.get(emotion, STYLE["neutro"])
        neutral = STYLE["neutro"]
        limits = {"eye_w": (0.85, 1.1), "eye_h": (0.65, 1.15), "lid": (0.0, 0.2),
                  "tilt": (-0.18, 0.18), "mouth": (-0.65, 0.7), "open": (0.0, 0.45)}
        bounded = {key: max(lo, min(hi, neutral[key] + (target[key] - neutral[key]) * 0.7))
                   for key, (lo, hi) in limits.items()}
        if self._style is None or reduced:
            self._style = bounded
        else:
            dt = max(0.0, min(0.1, now - (self._style_at or now)))
            weight = 1.0 - math.exp(-dt * 6.0)
            self._style = {key: value + (bounded[key] - value) * weight for key, value in self._style.items()}
        self._style_at = now
        return {**target, **self._style, "arc": False, "sparkle": False,
                "blush": bool(target.get("blush")) and not reduced,
                "zzz": bool(target.get("zzz")) and not reduced}

    # ------------------------------------------------------------- render
    def render(self, state: FaceState, frame: np.ndarray | None = None, faces: list[Face] | None = None, now: float | None = None) -> np.ndarray:
        now = time.time() if now is None else now
        if not state.reduced_motion:
            self._tick(now)
        img = np.full((self.H, self.W, 3), BG, dtype=np.uint8)
        emotion = state.expression if state.expression else state.emotion
        if emotion not in STYLE:
            emotion = "neutro"
        if state.mode == "thinking":
            emotion = "pensativo"
        elif state.mode == "listening":
            emotion = "ouvindo"
        st = self._expression_style(emotion, now, state.reduced_motion)
        blink = not state.reduced_motion and now < self.blink_until and state.mode != "listening"
        gaze = (0.0, 0.0) if state.reduced_motion else st.get("gaze", self.gaze)
        talk = 0.0
        if state.mode == "speaking" and state.reduced_motion:
            talk = 0.12  # boca discreta e estática; a legenda continua disponível
        elif state.mode == "speaking":
            if state.level > 0.0:  # envelope real do áudio (voz em tempo real)
                talk = 0.15 + 0.75 * min(1.0, state.level * 1.5)
            else:  # fala por subprocesso (`say`): animação sintética
                talk = 0.25 + 0.45 * abs(math.sin(now * 11.0)) * (0.6 + 0.4 * abs(math.sin(now * 3.1)))

        # rosto centralizado quando não há câmera/painel; deslocado à esquerda quando há
        panel = state.show_camera or state.debug
        body_mode = bool(state.show_body and state.body_pose)
        text_lines: list = []
        if body_mode:
            if self._body is None:
                from .body_view import BodyRenderer

                self._body = BodyRenderer(self)
            cx0 = self._i(300) if panel else self.W // 2
            floor_y = self.H - self._i(112)
            anchors = self._body.draw(img, state.body_pose, st, blink=blink, gaze=gaze, talk=talk, cx=cx0, floor_y=floor_y, now=now)
            fx, fy = cx0, anchors["head"][1]
            if st.get("zzz"):
                text_lines.append(("z z Z", (fx + self._i(110), fy - self._i(120)), self.font_big, DIM))
            if state.body_info.get("gesture"):
                text_lines.append((f"✦ {state.body_info['gesture']}", (fx - self._i(170), self._i(18)), self.font_small, EYE))
        else:
            fx = self._i(320) if panel else self.W // 2
            fy = self._i(215)
            self._eye(img, fx - self._i(95), fy, st, blink, -1, gaze)
            self._eye(img, fx + self._i(95), fy, st, blink, +1, gaze)
            if st.get("blush"):
                cv2.circle(img, (fx - self._i(150), fy + self._i(70)), self._i(18), BLUSH, -1, cv2.LINE_AA)
                cv2.circle(img, (fx + self._i(150), fy + self._i(70)), self._i(18), BLUSH, -1, cv2.LINE_AA)
            if st.get("sparkle"):
                for dx, dy in ((-190, -90), (190, -100), (-170, 60)):
                    cv2.drawMarker(img, (fx + self._i(dx), fy + self._i(dy)), EYE, cv2.MARKER_STAR, self._i(18), self._th(2), cv2.LINE_AA)
            self._mouth(img, fx, fy + self._i(125), st, talk)
            if st.get("zzz"):
                text_lines.append(("z z Z", (fx + self._i(150), fy - self._i(150)), self.font_big, DIM))

        # indicador de escuta: anel + barras de nível abaixo da boca (no modo corpo, no alto, acima da cabeça)
        if state.mode == "listening":
            cx, cy = (fx, self._i(40)) if body_mode else (fx, fy + self._i(200))
            cv2.circle(img, (cx, cy), self._i(14), LISTEN, -1, cv2.LINE_AA)
            cv2.rectangle(img, (cx - self._i(5), cy - self._i(9)), (cx + self._i(5), cy + self._i(2)), BG, -1)
            cv2.circle(img, (cx, cy - self._i(4)), self._i(4), BG, -1, cv2.LINE_AA)
            n = 9
            for i in range(n):
                hgt = self._i(6 + 26 * state.level * (0.5 + 0.5 * abs(math.sin(now * 9 + i))))
                x = cx + self._i(30) + i * self._i(12)
                cv2.rectangle(img, (x, cy - hgt // 2), (x + self._i(7), cy + hgt // 2), LISTEN, -1)
            text_lines.append(("ouvindo…", (cx - self._i(165), cy - self._i(12)), self.font_small, LISTEN))
        elif state.mode == "thinking":
            dots = "." * (1 + int(now * 2) % 3)
            text_lines.append((f"pensando{dots}", (fx - self._i(45), self._i(28) if body_mode else fy + self._i(160)), self.font_small, DIM))

        # câmera em miniatura
        px, py, pw, ph = self._i(660), self._i(24), self._i(280), self._i(210)
        if state.show_camera:
            if frame is not None:
                thumb = cv2.resize(frame, (pw, ph), interpolation=cv2.INTER_AREA)
                sx, sy = pw / frame.shape[1], ph / frame.shape[0]
                for f in faces or []:
                    x, y, w, h = f.box
                    color = KNOWN if f.entity_id is not None else UNKNOWN_C
                    cv2.rectangle(thumb, (int(x * sx), int(y * sy)), (int((x + w) * sx), int((y + h) * sy)), color, self._th(2))
                    if f.name:
                        text_lines.append((f.name, (px + int(x * sx), py + int(y * sy) - self._i(22)), self.font_small, color))
                img[py : py + ph, px : px + pw] = thumb
                cv2.rectangle(img, (px - 1, py - 1), (px + pw, py + ph), (90, 90, 90), 1)
            else:
                cv2.rectangle(img, (px, py), (px + pw, py + ph), (60, 60, 60), 1)
                text_lines.append(("sem câmera", (px + self._i(90), py + self._i(95)), self.font_small, DIM))

        # painel (quem está na frente + depuração)
        if panel:
            y = py + ph + self._i(16) if state.show_camera else py
            who = ", ".join(state.present) if state.present else "ninguém"
            text_lines.append((f"na frente: {who}", (px, y), self.font_small, TEXT if state.present else DIM))
            y += self._i(26)
            if state.scene:
                for line in self._wrapped("vejo: " + state.scene, self.font_small, pw, 2):
                    text_lines.append((line, (px, y), self.font_small, (170, 200, 170)))
                    y += self._i(22)
            if state.debug:
                head = f"{self.robot_name} · {emotion} · {state.mode}"
                text_lines.append((head, (px, y), self.font_small, DIM))
                y += self._i(24)
                for line in state.status[: (1 if body_mode else 4)]:
                    text_lines.append((line, (px, y), self.font_small, DIM))
                    y += self._i(24)
                if body_mode and self._body is not None:  # os 16 servos como o ESP os vê + a última linha enviada
                    y = self._body.servo_panel(img, state.body_pose, px, y + self._i(6), pw, text_lines, self.font_small)
                    last = state.body_info.get("last_cmd")
                    if last:
                        text_lines.append(("→ esp " + last[: int(38 / max(0.5, self.k))], (px, y), self.font_small, (120, 150, 120)))

        # legendas: o que a pessoa disse (em cima, discreto) e o que o robô disse
        cv2.rectangle(img, (0, self.H - self._i(96)), (self.W, self.H), (24, 22, 20), -1)
        if state.caption:
            cap = self._wrapped(state.caption, self.font_caption, self.W - self._i(60), 1)
            text_lines.append((cap[0], (self._i(30), self.H - self._i(126)), self.font_caption, DIM))
        if state.subtitle:
            ty = self.H - self._i(88)
            for line in self._wrapped(state.subtitle, self.font_big, self.W - self._i(60), 3):
                text_lines.append((line, (self._i(30), ty), self.font_big, TEXT))
                ty += self._i(30)
        if state.hint:
            tw = self._text_width(state.hint, self.font_small)
            text_lines.append((state.hint, (self.W - self._i(24) - tw, self.H - self._i(24)), self.font_small, (90, 90, 90)))
        if state.badge:
            text_lines.append((state.badge, (self._i(24), self._i(18)), self.font_small, (90, 160, 240)))
        return self._text(img, text_lines)

    def _text_width(self, text: str, font) -> int:
        if Image is None or font is None:
            return int(len(text) * 10 * self.k)
        return int(ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(text, font=font))


class FaceWindow:
    def __init__(self, name: str = "robo", fullscreen: bool = False) -> None:
        if cv2 is None or not hasattr(cv2, "imshow"):
            raise RuntimeError("janela indisponível: instale opencv-python (não o headless)")
        self.name = name
        self.fullscreen = fullscreen
        cv2.namedWindow(name, cv2.WINDOW_NORMAL)
        self._shown = False
        if fullscreen:
            self.set_fullscreen(True)

    def set_fullscreen(self, on: bool) -> None:
        self.fullscreen = on
        cv2.setWindowProperty(self.name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN if on else cv2.WINDOW_NORMAL)

    def toggle_fullscreen(self) -> None:
        self.set_fullscreen(not self.fullscreen)

    def show(self, img: np.ndarray) -> int:
        if not self._shown and not self.fullscreen:
            cv2.resizeWindow(self.name, img.shape[1], img.shape[0])
        cv2.imshow(self.name, img)
        self._shown = True
        return cv2.waitKey(1) & 0xFF

    def closed(self) -> bool:
        if not self._shown:
            return False
        try:
            return cv2.getWindowProperty(self.name, cv2.WND_PROP_VISIBLE) < 1
        except cv2.error:
            return True

    def close(self) -> None:
        try:
            cv2.destroyWindow(self.name)
        except cv2.error:
            pass
