"""Desenho do corpo do robô na janela (vista frontal, 2D, estilo "mini robô de estimação").

Recebe a pose real dos 16 servos (`Body.pose()`) e desenha cabeça com a tela do rosto, tronco, braços
(ombro → cotovelo → mão) e pernas (quadril → joelho → pé) com cinemática direta simples:

- ângulo do ombro: 0 = braço caído, 90 = horizontal, 170 = para cima (plano frontal);
- "à frente" (`*_shoulder_fwd`): encurta o braço na vista frontal e gira o antebraço para dentro
  (mão à frente do corpo: abraço, braços cruzados, mão no queixo);
- cotovelo: dobra o antebraço para cima (braço alto) ou para dentro (braço à frente);
- joelhos dobrados abaixam o corpo (pulinho, agachar); quadril inclina a perna;
- giro do tronco encurta os ombros (perspectiva) e desloca cabeça/ombros; inclinar o tronco aproxima/afasta a cabeça;
- a cabeça gira (rosto desliza na tela), inclina e pende (tela rotacionada); orelhas/antenas acompanham.

Também desenha o painel dos servos (16 barras) e a última linha enviada ao "ESP" no modo depuração.
"""

from __future__ import annotations

import math

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None

from brain.body.protocol import JOINT_ORDER, JOINTS

BODY = (232, 226, 218)  # BGR: casco claro
BODY_DARK = (205, 198, 190)
LIMB = (196, 190, 184)
JOINT = (120, 112, 106)
SCREEN = (34, 30, 28)
ACCENT = (240, 200, 70)
SHADOW = (24, 22, 20)
FLOOR = (44, 40, 38)

SHORT = {"head_yaw": "cab·giro", "head_pitch": "cab·incl", "head_roll": "cab·pend", "torso_yaw": "trn·giro", "torso_pitch": "trn·incl",
         "l_shoulder": "omb E", "l_shoulder_fwd": "omb E·fr", "l_elbow": "cot E", "r_shoulder": "omb D", "r_shoulder_fwd": "omb D·fr", "r_elbow": "cot D",
         "l_hip": "quad E", "l_knee": "joel E", "r_hip": "quad D", "r_knee": "joel D", "ears": "orelhas"}


def _rounded_rect(img, x0: int, y0: int, x1: int, y1: int, r: int, color, thickness: int = -1) -> None:
    r = max(1, min(r, (x1 - x0) // 2, (y1 - y0) // 2))
    if thickness < 0:
        cv2.rectangle(img, (x0 + r, y0), (x1 - r, y1), color, -1)
        cv2.rectangle(img, (x0, y0 + r), (x1, y1 - r), color, -1)
        for cx, cy in ((x0 + r, y0 + r), (x1 - r, y0 + r), (x0 + r, y1 - r), (x1 - r, y1 - r)):
            cv2.circle(img, (cx, cy), r, color, -1, cv2.LINE_AA)
    else:
        cv2.line(img, (x0 + r, y0), (x1 - r, y0), color, thickness, cv2.LINE_AA)
        cv2.line(img, (x0 + r, y1), (x1 - r, y1), color, thickness, cv2.LINE_AA)
        cv2.line(img, (x0, y0 + r), (x0, y1 - r), color, thickness, cv2.LINE_AA)
        cv2.line(img, (x1, y0 + r), (x1, y1 - r), color, thickness, cv2.LINE_AA)
        for (cx, cy), a in (((x0 + r, y0 + r), 180), ((x1 - r, y0 + r), 270), ((x1 - r, y1 - r), 0), ((x0 + r, y1 - r), 90)):
            cv2.ellipse(img, (cx, cy), (r, r), a, 0, 90, color, thickness, cv2.LINE_AA)


def _rad(d: float) -> float:
    return math.radians(d)


class BodyRenderer:
    """Desenha o corpo usando as escalas/fontes do `FaceRenderer` (mesmo sistema de coordenadas BASE_W×BASE_H)."""

    def __init__(self, face_renderer) -> None:
        if cv2 is None:
            raise RuntimeError("opencv não instalado")
        self.fr = face_renderer

    # --------------------------------------------------------------- utilidades
    def _i(self, v: float) -> int:
        return self.fr._i(v)  # noqa: SLF001

    def _th(self, v: float) -> int:
        return self.fr._th(v)  # noqa: SLF001

    def _face_canvas(self, st: dict, blink: bool, gaze: tuple[float, float], talk: float) -> np.ndarray:
        """Rosto desenhado em tamanho cheio (reaproveita os olhos/boca do FaceRenderer) para ser reduzido à tela da cabeça."""
        w, h = self._i(460), self._i(370)
        canvas = np.full((h, w, 3), SCREEN, dtype=np.uint8)
        cx, cy = w // 2, self._i(160)
        self.fr._eye(canvas, cx - self._i(95), cy, st, blink, -1, gaze)  # noqa: SLF001
        self.fr._eye(canvas, cx + self._i(95), cy, st, blink, +1, gaze)  # noqa: SLF001
        if st.get("blush"):
            cv2.circle(canvas, (cx - self._i(150), cy + self._i(70)), self._i(18), (120, 110, 230), -1, cv2.LINE_AA)
            cv2.circle(canvas, (cx + self._i(150), cy + self._i(70)), self._i(18), (120, 110, 230), -1, cv2.LINE_AA)
        self.fr._mouth(canvas, cx, cy + self._i(125), st, talk)  # noqa: SLF001
        return canvas

    # -------------------------------------------------------------------- corpo
    def draw(self, img: np.ndarray, pose: dict[str, float], st: dict, *, blink: bool, gaze: tuple[float, float], talk: float,
             cx: int, floor_y: int, now: float) -> dict:
        """Desenha o robô em pé com o centro em `cx` e os pés em `floor_y`. Devolve âncoras úteis (centro da cabeça…)."""
        g = lambda j: float(pose.get(j, 0.0))  # noqa: E731
        k = self._i
        # ---- pernas: joelhos dobrados abaixam o corpo
        thigh, shin = k(50), k(46)
        lk, rk = _rad(g("l_knee")), _rad(g("r_knee"))
        lh, rh = _rad(g("l_hip")), _rad(g("r_hip"))
        leg_h = lambda hip, knee: thigh * math.cos(hip * 0.6) * math.cos(knee * 0.5) + shin * math.cos(knee * 0.9)  # noqa: E731
        body_drop = max(0.0, (thigh + shin) - min(leg_h(lh, lk), leg_h(rh, rk)))
        hip_y = floor_y - k(14) - int((thigh + shin) - body_drop)
        # ---- tronco
        tyaw, tpitch = _rad(g("torso_yaw")), _rad(g("torso_pitch"))
        tw, th_ = k(118), k(118)
        tw_vis = int(tw * (0.82 + 0.18 * math.cos(tyaw)))
        shift = int(k(14) * math.sin(tyaw))
        th_vis = int(th_ * (1.0 - 0.12 * max(0.0, math.sin(tpitch))))
        torso_top = hip_y - th_vis
        tx0, tx1 = cx + shift - tw_vis // 2, cx + shift + tw_vis // 2
        # sombra e chão
        cv2.ellipse(img, (cx, floor_y + k(6)), (k(96), k(12)), 0, 0, 360, SHADOW, -1, cv2.LINE_AA)
        # pernas (atrás do tronco)
        for side, hip, knee in ((-1, lh, lk), (+1, rh, rk)):
            hx = cx + shift + side * k(28)
            kx = hx + side * int(k(6) + k(16) * math.sin(knee))  # joelho dobrado "sai" para o lado (vista frontal)
            ky = hip_y + int(thigh * math.cos(hip * 0.6) * math.cos(knee * 0.5)) + int(k(10) * math.sin(hip))
            fx_ = hx + side * k(4)
            fy = floor_y - k(10)
            cv2.line(img, (hx, hip_y), (kx, ky), LIMB, self._th(26), cv2.LINE_AA)
            cv2.line(img, (kx, ky), (fx_, fy), LIMB, self._th(24), cv2.LINE_AA)
            cv2.circle(img, (kx, ky), k(11), JOINT, -1, cv2.LINE_AA)
            _rounded_rect(img, fx_ - k(22) + side * k(6), fy - k(4), fx_ + k(22) + side * k(6), floor_y, k(8), BODY_DARK)
        # tronco
        _rounded_rect(img, tx0, torso_top, tx1, hip_y + k(6), k(28), BODY)
        _rounded_rect(img, tx0 + k(18), torso_top + k(26), tx1 - k(18), hip_y - k(16), k(14), BODY_DARK)  # "barriga"/painel
        # luz de status no peito (pulsa com a fala)
        glow = 0.55 + 0.45 * (talk if talk > 0 else 0.5 + 0.5 * math.sin(now * 2.0))
        cv2.circle(img, (cx + shift, torso_top + k(50)), k(9), tuple(int(c * glow) for c in ACCENT), -1, cv2.LINE_AA)
        # ---- braços
        upper, fore = k(54), k(46)
        for side, pre in ((+1, "l_"), (-1, "r_")):  # lado esquerdo do robô aparece à direita de quem olha
            sh, fwd, el = g(pre + "shoulder"), g(pre + "shoulder_fwd"), g(pre + "elbow")
            f = max(0.0, min(1.0, fwd / 90.0))
            short = max(0.35, math.cos(_rad(min(89.0, max(0.0, fwd)) * 0.9)))
            sx = (tx1 - k(6)) if side > 0 else (tx0 + k(6))
            sy = torso_top + k(22)
            phi_u = _rad(sh)
            ex = sx + side * int(upper * short * math.sin(phi_u))
            ey = sy + int(upper * short * math.cos(phi_u))
            phi_f = _rad(sh + el * (1 - f) - el * f)
            hx = ex + side * int(fore * short * math.sin(phi_f))
            hy = ey + int(fore * short * math.cos(phi_f))
            cv2.circle(img, (sx, sy), k(13), JOINT, -1, cv2.LINE_AA)
            cv2.line(img, (sx, sy), (ex, ey), LIMB, self._th(22), cv2.LINE_AA)
            cv2.line(img, (ex, ey), (hx, hy), LIMB, self._th(20), cv2.LINE_AA)
            cv2.circle(img, (ex, ey), k(10), JOINT, -1, cv2.LINE_AA)
            cv2.circle(img, (hx, hy), k(14), BODY, -1, cv2.LINE_AA)
            cv2.circle(img, (hx, hy), k(14), BODY_DARK, self._th(2), cv2.LINE_AA)
        # ---- cabeça (canvas próprio: tela + rosto + orelhas; rotacionado pelo "pender")
        hyaw, hpitch, hroll = g("head_yaw"), g("head_pitch"), g("head_roll")
        head_w, head_h = k(156), k(122)
        lean = math.sin(tpitch)
        head_scale = 1.0 + 0.10 * lean
        hw, hh = int(head_w * head_scale * (0.9 + 0.1 * math.cos(_rad(hyaw) * 0.8))), int(head_h * head_scale)
        hcx = cx + shift + int(k(26) * math.sin(tyaw)) + int(k(8) * math.sin(_rad(hyaw)))
        hcy = torso_top - k(12) - hh // 2 + int(k(26) * lean)
        pad = k(40)
        cw, ch = hw + 2 * pad, hh + 2 * pad
        head = np.zeros((ch, cw, 3), dtype=np.uint8)
        mask = np.zeros((ch, cw), dtype=np.uint8)
        x0, y0, x1, y1 = pad, pad, pad + hw, pad + hh
        _rounded_rect(head, x0, y0, x1, y1, k(30), BODY)
        _rounded_rect(mask, x0, y0, x1, y1, k(30), 255)
        # orelhas/antenas
        ears = g("ears")  # positivo = antenas "em pé" e abertas (atento); negativo = murchas (triste, sono)
        for side in (-1, +1):
            bx = x0 + k(28) if side < 0 else x1 - k(28)
            by = y0 + k(6)
            spread = k(8) + k(22) * math.sin(_rad(max(0.0, ears)))
            droop = k(14) * math.sin(_rad(max(0.0, -ears)))
            tipx = bx + side * int(spread + droop * 0.6)
            tipy = by - int(k(30) * math.cos(_rad(abs(ears)) * 0.8)) + int(droop)
            cv2.line(head, (bx, by), (tipx, tipy), JOINT, self._th(6), cv2.LINE_AA)
            cv2.line(mask, (bx, by), (tipx, tipy), 255, self._th(6), cv2.LINE_AA)
            cv2.circle(head, (tipx, tipy), k(9), ACCENT, -1, cv2.LINE_AA)
            cv2.circle(mask, (tipx, tipy), k(9), 255, -1, cv2.LINE_AA)
        # tela
        sx0, sy0, sx1, sy1 = x0 + k(12), y0 + k(12), x1 - k(12), y1 - k(14)
        _rounded_rect(head, sx0, sy0, sx1, sy1, k(20), SCREEN)
        face = self._face_canvas(st, blink, gaze, talk)
        fw, fh = sx1 - sx0, sy1 - sy0
        # o rosto desliza na tela com o giro/inclinação da cabeça (como se os olhos acompanhassem)
        fw_big, fh_big = int(fw * 1.18), int(fh * 1.18)
        small = cv2.resize(face, (fw_big, fh_big), interpolation=cv2.INTER_AREA)
        ox = int((fw_big - fw) / 2 - (hyaw / 60.0) * (fw_big - fw) / 2)
        oy = int((fh_big - fh) / 2 + (hpitch / 30.0) * (fh_big - fh) / 2)
        ox = max(0, min(fw_big - fw, ox))
        oy = max(0, min(fh_big - fh, oy))
        crop = small[oy : oy + fh, ox : ox + fw]
        screen_mask = np.zeros((fh, fw), dtype=np.uint8)
        _rounded_rect(screen_mask, 0, 0, fw - 1, fh - 1, k(20), 255)
        region = head[sy0:sy1, sx0:sx1]
        region[screen_mask > 0] = crop[screen_mask > 0]
        # reflexo discreto na tela
        cv2.ellipse(head, (sx0 + k(28), sy0 + k(16)), (k(26), k(7)), -20, 0, 360, (70, 64, 60), -1, cv2.LINE_AA)
        if abs(hroll) > 0.3:
            m = cv2.getRotationMatrix2D((cw / 2, ch / 2), -hroll, 1.0)
            head = cv2.warpAffine(head, m, (cw, ch), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0))
            mask = cv2.warpAffine(mask, m, (cw, ch), flags=cv2.INTER_LINEAR, borderValue=0)
        # pescoço
        cv2.rectangle(img, (hcx - k(16), hcy + hh // 2 - k(10)), (hcx + k(16), torso_top + k(4)), JOINT, -1)
        self._paste(img, head, mask, hcx - cw // 2, hcy - ch // 2)
        return {"head": (hcx, hcy), "torso_top": torso_top, "hip_y": hip_y, "floor_y": floor_y}

    @staticmethod
    def _paste(img: np.ndarray, src: np.ndarray, mask: np.ndarray, x: int, y: int) -> None:
        h, w = src.shape[:2]
        H, W = img.shape[:2]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(W, x + w), min(H, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        sx0, sy0 = x0 - x, y0 - y
        sub = src[sy0 : sy0 + (y1 - y0), sx0 : sx0 + (x1 - x0)]
        m = mask[sy0 : sy0 + (y1 - y0), sx0 : sx0 + (x1 - x0)].astype(np.float32)[..., None] / 255.0
        dst = img[y0:y1, x0:x1]
        img[y0:y1, x0:x1] = (dst * (1 - m) + sub * m).astype(np.uint8)

    # ------------------------------------------------------------------ painel
    def servo_panel(self, img: np.ndarray, pose: dict[str, float], x: int, y: int, width: int, text_lines: list, font, *, cols: int = 2) -> int:
        """16 barras (uma por servo) em `cols` colunas. Devolve o y final."""
        k = self._i
        names = list(JOINT_ORDER)
        rows = math.ceil(len(names) / cols)
        col_w = width // cols
        bar_x_off, bar_w = k(66), col_w - k(76)
        row_h = k(15)
        for i, name in enumerate(names):
            c, r = divmod(i, rows)
            bx = x + c * col_w
            by = y + r * row_h
            spec = JOINTS[name]
            v = float(pose.get(name, 0.0))
            frac = (v - spec.lo) / max(1e-6, spec.hi - spec.lo)
            zero = (0.0 - spec.lo) / max(1e-6, spec.hi - spec.lo)
            text_lines.append((SHORT.get(name, name), (bx, by - k(2)), font, (150, 150, 150)))
            tx0, tx1 = bx + bar_x_off, bx + bar_x_off + bar_w
            cv2.rectangle(img, (tx0, by + k(3)), (tx1, by + k(9)), (58, 54, 52), -1)
            zx = tx0 + int(bar_w * zero)
            px = tx0 + int(bar_w * max(0.0, min(1.0, frac)))
            cv2.rectangle(img, (min(zx, px), by + k(3)), (max(zx, px), by + k(9)), ACCENT, -1)
            cv2.line(img, (zx, by + k(1)), (zx, by + k(11)), (120, 120, 120), 1)
        return y + rows * row_h + k(4)
