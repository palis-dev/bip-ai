"""A chegada de uma escada, como o painel a desenha: o porte para cá do que a montagem precisa de `stairLayout()`
(web/static/casa3d/furniture/decor_geral.js).

A montagem põe o pavimento de cima na CHEGADA da escada que sobe do de baixo — o cômodo de cima cobre a caixa da escada (o
piso dele leva o vão) e passa da borda por onde se chega o bastante para pisar e andar. Essa borda, e para que lado se sai
dela, é o desenho que decide: a forma que o texto pede (reta, em L, em U, caracol), para que lado ela vira, a largura do
lance e quantos degraus cabem na caixa. Aqui está só essa decisão e a geometria de cada forma até a chegada, com as mesmas
contas do desenho (o teste tests/test_map3d_stairs.py compara as duas em centenas de escadas): mudou lá, muda aqui.

Referencial da caixa, como no desenho: o centro da caixa na origem, a subida começando em +Z (a frente do item) e +X à direita
de quem começa a subir; `rot` gira a caixa na planta como o `rotation.y` do visualizador.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

NOSE, GOING_MAX = 0.025, 0.3     # bocel; piso mais comprido que se usa
HALF, TAU = math.pi / 2, math.pi * 2
_A = re.ASCII                    # \b, \w e \d como no JavaScript (só ASCII): o texto já vem sem acento


def _js_round(v: float) -> int:
    """Math.round do JavaScript: o meio arredonda para cima (o round do Python vai para o par)."""
    return math.floor(v + 0.5)


def _num(v: Any) -> float:
    """Number(v) do JavaScript, com NaN no que não é número."""
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip()) if v.strip() else 0.0
        except ValueError:
            return math.nan
    return 0.0 if v is None else math.nan


def _or(v: float, fallback: float) -> float:
    """`Number(x) || fallback`: zero e NaN viram o padrão."""
    return fallback if v != v or v == 0 else v


def _clamp(v: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, v))


# ----------------------------------------------------------------------------- o que o texto diz
def hint_of(it: dict) -> str:
    """As pistas do item (material, rótulo e detalhes juntos), em minúsculas e sem acento — hintOf()."""
    s = f"{it.get('material') or ''} {it.get('label') or ''} {it.get('details') or ''}".lower()
    return "".join(ch for ch in unicodedata.normalize("NFD", s) if not 0x300 <= ord(ch) <= 0x36F)


def stair_shape(hint: str) -> str:
    """A forma que o texto pede: 'caracol', 'u', 'l' ou 'reta' — stairShape()."""
    if re.search(r"caracol|helicoidal|espiral", hint, _A):
        return "caracol"
    if re.search(r"\b(em|formato de|forma de)\s*[\"'“”]?u\b|meia[\s-]?volta|(^|[^\d.,])180\s*(°|º|o\b|graus)", hint, _A):
        return "u"
    if re.search(r"\b(em|formato de|forma de)\s*[\"'“”]?l\b|\bcurvas?\b|\b(vira|gira|dobra)\b|\bmuda\w* de direcao|leque|(^|[^\d.,])90\s*(°|º|o\b|graus)", hint, _A):
        return "l"
    return "reta"


def turn_of(hint: str) -> int:
    """Para que lado a escada vira, para quem sobe: −1 esquerda, 1 direita, 0 quando o texto não diz — turnOf()."""
    m = re.search(r"\b(curvas?|vira|virando|gira|girando|dobra|dobrando|leque|em\s*[\"'“”]?[lu]|meia[\s-]?volta|sentido|muda\w* de direcao)\b"
                  r"[^.;]{0,40}?(esquerd|anti-?horari|direit|horari)", hint, _A)
    return 0 if not m else (-1 if re.search(r"esquerd|anti", m.group(2), _A) else 1)


def wall_of(hint: str) -> int:
    """De que lado do primeiro lance o texto põe parede: −1 esquerda, 1 direita, 2 dos dois lados, 0 quando não diz — wallOf()."""
    if re.search(r"entre (as |duas )?paredes|paredes dos dois lados", hint, _A):
        return 2
    m = re.search(r"\b(parede|muro|encostad[ao])[^.;,]{0,30}?(esquerd|direit)", hint, _A)
    return 0 if not m else (-1 if m.group(2) == "esquerd" else 1)


def said_width(hint: str) -> float:
    """A largura de passagem que o texto diz, em metros; 0 quando não diz — saidWidth()."""
    m = (re.search(r"(\d+(?:[.,]\d+)?)\s*(cm|m)\b[^.;\d]{0,14}?\blargura", hint, _A)
         or re.search(r"\blargura\b[^.;\d]{0,20}?(\d+(?:[.,]\d+)?)\s*(cm|m)\b", hint, _A))
    v = float(m.group(1).replace(",", ".", 1)) * (0.01 if m.group(2) == "cm" else 1) if m else 0.0
    return v if 0.5 <= v <= 2.5 else 0.0


def near_walls(it: dict, w: float, d: float) -> dict[str, bool]:
    """Que lados da caixa (esquerdo, direito, fundo) ficam a menos de 30 cm da parede norte ou oeste do cômodo — nearWalls()."""
    none = {"left": False, "right": False, "back": False}
    rot_raw = _num(it.get("rot"))
    rot = ((_js_round(_or(rot_raw, 0.0)) % 360) + 360) % 360
    if it.get("x") is None or it.get("z") is None:
        return none
    x, z = _num(it.get("x")), _num(it.get("z"))
    if not (math.isfinite(x) and math.isfinite(z)) or rot % 90:
        return none
    q = rot // 90
    near = {"o": x - (d if q % 2 else w) / 2 < 0.3, "n": z - (w if q % 2 else d) / 2 < 0.3}
    right = "lnos"[q]
    left = {"l": "o", "o": "l", "n": "s", "s": "n"}[right]
    back = "nosl"[q]
    return {"left": near.get(left, False), "right": near.get(right, False), "back": near.get(back, False)}


# ----------------------------------------------------------------------------- degraus
def riser_counts(h: float) -> list[int]:
    """Quantos espelhos de 16,5 a 18,5 cm vencem a altura h (se nenhum, o número mais perto de 17,5 cm)."""
    lo, hi = max(1, math.ceil(h / 0.185 - 1e-6)), min(60, math.floor(h / 0.165 + 1e-6))
    out = list(range(lo, hi + 1))
    return out or [int(_clamp(_js_round(h / 0.175), 1, 60))]


def step_cost(r: float, g: float) -> float:
    """O desconforto de um degrau de espelho r e piso g (a regra de Blondel, com o piso curto pesando mais)."""
    return abs(2 * r + g - 0.635) + max(0, 0.26 - g) * 2.5


def widths_for(said: float, most: float, least: float = 0.6) -> list[float]:
    out = [said] if said and said <= most + 1e-6 else []
    fw = least
    while fw <= min(1.25, most) + 1e-6:
        out.append(_js_round(fw * 100) / 100)
        fw += 0.05
    return out


def width_cost(fw: float, said: float) -> float:
    return abs(fw - said) * 0.8 if said else abs(fw - 0.95) * 0.35


# ----------------------------------------------------------------------------- as formas, até a chegada
def _flight(cx: float, cz: float, ang: float, fw: float, length: float, zf: float, g: float, m: int) -> dict:
    """Um lance (o de cima, que é o que importa aqui): centro, giro, largura, comprimento, primeiro espelho, piso, degraus."""
    return {"cx": cx, "cz": cz, "ang": ang, "fw": fw, "len": length, "zf": zf, "G": g, "m": m}


def _on_flight(f: dict, u: float, v: float) -> tuple[float, float]:
    c, s = math.cos(f["ang"]), math.sin(f["ang"])
    return f["cx"] + u * c + v * s, f["cz"] - u * s + v * c


def _straight(w: float, d: float, h: float, ang: float = 0.0) -> dict:
    """straightShape(): `ang` 0 sobe para −Z, ao longo da profundidade; ±90° ao longo da largura (+90°: o pé em +X)."""
    run, wide = (w, d) if ang else (d, w)
    best = None
    for n in riser_counts(h):
        g = min(GOING_MAX, (run - NOSE) / n)
        c = step_cost(h / n, g)
        if best is None or c < best[0]:
            best = (c, n, g)
    c, n, g = best
    # o pé: a frente da caixa (+Z), na largura toda; deitada, a ponta de onde ela sobe (+X com +90°)
    foot = {"end": 1 if ang > 0 else -1} if ang else {"first": (-wide / 2, wide / 2)}
    return {"shape": "reta", "n": n, "fw": wide, "cost": c, **foot, "top": _flight(0.0, 0.0, ang, wide, run, run / 2 - NOSE, g, n)}


def _l_shape(w: float, d: float, h: float, said: float, fan: bool) -> dict | None:
    w2, d2, kc = w / 2, d / 2, (3 if fan else 1)
    best = None
    for n in riser_counts(h):
        r = h / n
        m = n - kc
        if m < 2:
            continue
        for fw in widths_for(said, min(w, d) - 0.2):
            l1, l2 = d - fw - NOSE, w - fw
            if l1 < 0.2 or l2 < 0.2:
                continue
            for m1 in range(1, m):
                g1, g2 = min(GOING_MAX, l1 / m1), min(GOING_MAX, l2 / (m - m1))
                spare = l1 - m1 * g1 if fan else 0
                c = max(step_cost(r, g1), step_cost(r, g2)) + abs(g1 - g2) * 0.6 + width_cost(fw, said) + spare * 0.05
                if best is None or c < best[0]:
                    best = (c, n, fw, m1, m - m1, g2)
    if best is None:
        return None
    _c, n, fw, _m1, m2, g2 = best
    xp, zp = w2 - fw, -d2 + fw
    len2 = xp + w2
    return {"shape": "l", "n": n, "fw": fw, "first": (xp, w2), "top": _flight((xp - w2) / 2, (zp - d2) / 2, HALF, fw, len2, len2 / 2, g2, m2)}


def _u_shape(w: float, d: float, h: float, said: float) -> dict | None:
    w2, d2 = w / 2, d / 2
    best = None
    for n in riser_counts(h):
        r = h / n
        m1 = math.ceil((n - 1) / 2)
        m2 = n - 1 - m1
        if m2 < 1:
            continue
        for fw in widths_for(said, (w - 0.1) / 2, 0.55):
            l1 = d - fw - NOSE
            if l1 < 0.2:
                continue
            g = min(GOING_MAX, l1 / m1)
            c = step_cost(r, g) + width_cost(fw, said)
            if best is None or c < best[0]:
                best = (c, n, fw, m1, m2, g, l1)
    if best is None:
        return None
    _c, n, fw, m1, m2, g, l1 = best
    zl = -d2 + fw + (l1 - m1 * g)
    xb = -w2 + fw
    length = d2 - zl
    return {"shape": "u", "n": n, "fw": fw, "first": (w2 - fw, w2), "top": _flight((xb - w2) / 2, (d2 + zl) / 2, math.pi, fw, length, length / 2, g, m2)}


def _spiral(w: float, d: float, h: float) -> dict | None:
    rr, w2, d2 = min(w, d) / 2, w / 2, d / 2
    if rr < 0.4:
        return None
    rp = _clamp(rr * 0.08, 0.04, 0.08)
    rw = rp + (rr - rp) * 0.6
    best = None
    for n in riser_counts(h):
        if n < 4:
            continue
        rise = h / n
        for q in range(1, 25):
            th = (q * HALF) / (n - 1)
            if th > 0.75:
                break
            wraps = (n - 1) * th + HALF > TAU
            turn = (TAU / th) * rise
            c = step_cost(rise, th * rw) + (max(0, 2.05 - turn) * 4 if wraps else 0) + max(0, 0.33 - th) * 3
            if best is None or c < best[0]:
                best = (c, n, th)
    if best is None:
        return None
    _c, n, th = best
    a_top = HALF + (n - 1) * th

    def unit(a: float) -> tuple[int, int]:
        return _js_round(math.sin(a)), _js_round(math.cos(a))

    u1, u2 = unit(a_top), unit(a_top + HALF)
    e1 = abs(u1[0]) * w2 + abs(u1[1]) * d2
    e2 = abs(u2[0]) * w2 + abs(u2[1]) * d2

    def at(a: float, b: float) -> tuple[float, float]:
        return a * u1[0] + b * u2[0], a * u1[1] + b * u2[1]

    quad = [at(0, -NOSE), at(e1, -NOSE), at(e1, e2), at(0, e2)]
    return {"shape": "caracol", "n": n, "fw": rr - rp, "first": (0.0, rr), "edges": [(*at(e1, 0), *at(e1, e2)), (*at(0, e2), *at(e1, e2))],
            "last": (sum(p[0] for p in quad) / 4, sum(p[1] for p in quad) / 4)}


def stair_layout(it: dict) -> dict:
    """A decisão do desenho de um item 'escada' da planta: {shape, n, fw, edges, exit, last, first ou end}, no referencial da
    caixa. `edges`: as bordas de chegada ([x0, z0, x1, z1]) — a primeira é a de fora, por onde se sai de frente; `exit`: o
    sentido ([nx, nz], um eixo) em que se sai por ela; `last`: o meio do degrau de chegada; `first`: de que x a que x vai o
    primeiro degrau, na frente da caixa (+Z), por onde se começa a subir; `end` (a reta deitada): a ponta de onde ela sobe (±1)."""
    w = _clamp(_or(_num(it.get("w")), 1.0), 0.3, 40.0)
    d = _clamp(_or(_num(it.get("d")), 2.8), 0.3, 40.0)
    h = _clamp(_or(_num(it.get("h")), 2.7), 0.05, 20.0)
    hint = hint_of(it)
    wall, said = wall_of(hint), said_width(hint)
    shape = stair_shape(hint)
    lay = None
    if shape == "l":
        lay = _l_shape(w, d, h, said, bool(re.search(r"leque|balancead", hint, _A)))
    elif shape == "u":
        lay = _u_shape(w, d, h, said)
    elif shape == "caracol":
        lay = _spiral(w, d, h)
    if lay is not None:
        turn = turn_of(hint)
        if not turn:
            near = near_walls(it, w, d)
            turn = -wall if wall in (1, -1) else ((1 if near["left"] else -1) if near["left"] != near["right"] else (-1 if shape == "caracol" else 1))
        if turn > 0:  # o desenho vira à esquerda; virando à direita, é ele espelhado em X
            lay["first"] = (-lay["first"][1], -lay["first"][0])
            if "top" in lay:
                lay["top"] = {**lay["top"], "cx": -lay["top"]["cx"], "ang": -lay["top"]["ang"]}
            else:
                lay["edges"] = [(-x0, z0, -x1, z1) for x0, z0, x1, z1 in lay["edges"]]
                lay["last"] = (-lay["last"][0], lay["last"][1])
    else:
        lay = _straight(w, d, h)
        # a caixa mais larga que funda corre ao longo da largura quando ali o degrau fica mais confortável; o pé fica na ponta do
        # canto (a parede do lado que se conhece: a norte ou a oeste) e, sem ela, na outra ponta, a que dá para o sul ou o leste —
        # a chegada vai para a ponta sem parede
        if w > d and d >= 0.55:
            near = near_walls(it, w, d)
            q = ((_js_round(_or(_num(it.get("rot")), 0.0)) % 360) + 360) % 360 / 90
            ang = (-HALF if near["left"] else HALF) if near["left"] != near["right"] else (-HALF if q in (1, 2) else HALF)
            side = _straight(w, d, h, ang)
            if side["cost"] + 0.02 < lay["cost"]:
                lay = side
        lay.pop("cost")
    if "top" in lay:  # a borda de fora do degrau de chegada e os dois lados dele (o espelho, não) — arrivalOf()
        f = lay.pop("top")
        j = f["m"] - 1
        v0, v1 = -f["len"] / 2, f["zf"] - j * f["G"] + NOSE
        a = f["fw"] / 2
        p = [_on_flight(f, -a, v0), _on_flight(f, a, v0), _on_flight(f, -a, v1), _on_flight(f, a, v1)]
        lay["edges"] = [(*p[0], *p[1]), (*p[0], *p[2]), (*p[1], *p[3])]
        lay["last"] = _on_flight(f, 0.0, (v0 + v1) / 2)
    x0, z0, x1, z1 = lay["edges"][0]
    lx, lz = lay["last"]
    # para fora do degrau de chegada, como o caminhar do painel decide (viewer-walk.js, drawnLink)
    if abs(z0 - z1) < 1e-6:
        lay["exit"] = (0, (z0 > lz) - (z0 < lz))
    else:
        lay["exit"] = ((x0 > lx) - (x0 < lx), 0)
    return lay


# ----------------------------------------------------------------------------- na planta
EXIT_SIDE = {(1, 0): "l", (-1, 0): "o", (0, 1): "s", (0, -1): "n"}
FOOT = 0.9   # de chão à frente do primeiro degrau, onde se para antes de subir


def arrival(it: dict, origin: tuple[float, float] = (0.0, 0.0)) -> dict:
    """A chegada do item na planta. `origin`: o canto noroeste do cômodo do item. → {shape, box (x0, z0, x1, z1), edge
    (x0, z0, x1, z1), exit ('n', 'l', 's' ou 'o'), foot}: a caixa que a escada ocupa, a borda de fora do degrau de chegada, a
    parede da planta para a qual se sai dela e onde se para para começar a subir — FOOT à frente do primeiro degrau ([x0, z0,
    x1, z1], um ou dois): na reta deitada, a ponta de onde ela sobe e, para o caso de ali ser o canto, a frente junto dela, que
    é por onde o caminhar do painel chega então (viewer-walk.js, drawnLink)."""
    lay = stair_layout(it)
    a = math.radians(_or(_num(it.get("rot")), 0.0))
    c, s = math.cos(a), math.sin(a)
    cx, cz = origin[0] + _num(it.get("x")), origin[1] + _num(it.get("z"))

    def world(u: float, v: float) -> tuple[float, float]:  # como o rotation.y que o visualizador dá ao móvel
        return cx + u * c + v * s, cz - u * s + v * c

    w = _clamp(_or(_num(it.get("w")), 1.0), 0.3, 40.0) / 2
    d = _clamp(_or(_num(it.get("d")), 2.8), 0.3, 40.0) / 2
    corners = [world(u, v) for u in (-w, w) for v in (-d, d)]
    x0, z0, x1, z1 = lay["edges"][0]
    (ex0, ez0), (ex1, ez1) = world(x0, z0), world(x1, z1)
    nx, nz = lay["exit"]
    gx, gz = nx * c + nz * s, -nx * s + nz * c
    # o eixo que mais pesa: girada fora do eixo (o editor gira de 15 em 15°), a saída vai para a parede mais perto do rumo dela
    side = EXIT_SIDE[(1 if gx > 0 else -1, 0)] if abs(gx) >= abs(gz) else EXIT_SIDE[(0, 1 if gz > 0 else -1)]
    if "end" in lay:
        e = lay["end"]
        rects = [(e * w, -d, e * (w + FOOT), d), (e * (w - 1.0), d, e * w, d + FOOT)]
    else:
        rects = [(lay["first"][0], d, lay["first"][1], d + FOOT)]
    feet = []
    for u0, v0, u1, v1 in rects:
        pts = [world(u, v) for u in (u0, u1) for v in (v0, v1)]
        feet.append((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))
    return {"shape": lay["shape"], "n": lay["n"], "fw": lay["fw"], "exit": side,
            "box": (min(p[0] for p in corners), min(p[1] for p in corners), max(p[0] for p in corners), max(p[1] for p in corners)),
            "edge": (ex0, ez0, ex1, ez1), "foot": feet}
