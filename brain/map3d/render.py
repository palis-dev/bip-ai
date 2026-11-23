"""A planta baixa em PNG (Pillow): a miniatura da casa no painel e o cartão que o Bip mostra na tela quando alguém pede
"me mostra a planta" ou "onde fica a geladeira?" (o móvel procurado sai destacado em âmbar).

É um desenho simples e legível de cima: cômodos com a cor do piso, paredes, vãos das portas, janelas, móveis e nomes.
O 3D de verdade é o do painel (`web/static/casa3d/`).
"""

from __future__ import annotations

import functools
import io
import math
import unicodedata

from .catalog import CATALOG
from .schema import plan_bounds, room_area, wall_point

BG = (17, 18, 21)
WALL = (58, 61, 68)
INK = (38, 40, 46)
AMBER = (242, 193, 78)
MAX_ASPECT = 3.0  # altura máxima da imagem, em larguras
_FLOOR_FALLBACK = {"madeira": "#b98d5f", "porcelanato": "#d8d2c4", "ceramica": "#cfcac0", "cimento": "#a9a8a3", "pedra": "#cbc3b2", "grama": "#6f9a55",
                   "carpete": "#9aa3ad", "marmore": "#e6e3dc", "deck": "#9a7350", "terra": "#9b7a58"}
# a fonte embutida do Pillow só tem ASCII ("Su□te", "30 m□"): os nomes vão numa fonte do sistema (macOS; Linux e Raspberry Pi)
FONT_PATHS = ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc", "/Library/Fonts/Arial Unicode.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf")


@functools.lru_cache(maxsize=1)
def _font_file() -> str | None:
    """A primeira fonte TrueType de `FONT_PATHS` que o Pillow abre; None se não houver nenhuma nesta máquina."""
    from PIL import ImageFont

    for path in FONT_PATHS:
        try:
            ImageFont.truetype(path, 12)
            return path
        except OSError:
            continue
        except ImportError:  # Pillow sem FreeType: só a fonte padrão
            return None
    return None


@functools.lru_cache(maxsize=16)
def _font(size: int):
    from PIL import ImageFont

    path = _font_file()
    if path is not None:
        return ImageFont.truetype(path, size)
    try:
        return ImageFont.load_default(size=size)
    except (TypeError, ImportError):  # Pillow antigo ou sem FreeType: tamanho fixo
        return ImageFont.load_default()


def _ascii(text: str) -> str:
    """O texto que a fonte padrão do Pillow consegue escrever: sem acento (Suíte → Suite), "m²" → "m2", e o resto fora do ASCII some."""
    t = text.replace("²", "2").replace("×", "x").replace("—", "-").replace("–", "-")
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return t.encode("ascii", "ignore").decode("ascii")


def _label(text: str) -> str:
    return text if _font_file() is not None else _ascii(text)


def _rgb(hex_color: str | None, fallback: str = "#cfcac0") -> tuple[int, int, int]:
    h = (hex_color or fallback).lstrip("#")
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return 207, 202, 192


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def render_plan_png(plan: dict, *, width: int = 1100, highlight: set[str] | None = None, level: str | None = None, labels: bool = True) -> bytes:
    """PNG da planta de um pavimento (o primeiro, por padrão). `highlight`: ids de móveis a destacar."""
    from PIL import Image, ImageDraw

    levels = plan.get("levels") or [{"id": "terreo"}]
    level = level or levels[0]["id"]
    rooms = [r for r in plan.get("rooms") or [] if r.get("level") == level]
    x0, z0, x1, z1 = plan_bounds(plan, level)
    pad = 0.7
    span_x, span_z = (x1 - x0) + 2 * pad, (z1 - z0) + 2 * pad
    # a imagem não passa de MAX_ASPECT vezes a largura: com dois cômodos a 1 km um do outro (o editor deixa arrastar), a altura pedia
    # gigabytes de memória. Nesse caso o desenho encolhe e fica centrado
    scale = min(width / max(0.1, span_x), MAX_ASPECT * width / max(0.1, span_z))
    height = max(120, int(span_z * scale))
    ss = 2  # desenha no dobro e reduz: bordas lisas
    img = Image.new("RGB", (width * ss, height * ss), BG)
    draw = ImageDraw.Draw(img)
    k = scale * ss
    shift = max(0.0, (width - span_x * scale) / 2) * ss

    def px(x: float, z: float) -> tuple[float, float]:
        return (x - x0 + pad) * k + shift, (z - z0 + pad) * k

    by_id = {r["id"]: r for r in rooms}
    for r in rooms:
        fill = _rgb(r["floor"].get("color"), _FLOOR_FALLBACK.get(r["floor"]["material"], "#cfcac0"))
        draw.rectangle((*px(r["x"], r["z"]), *px(r["x"] + r["w"], r["z"] + r["d"])), fill=_mix(fill, BG, 0.12 if not r.get("outdoor") else 0.3))
    # móveis (os baixos primeiro: tapete embaixo do sofá)
    hl = highlight or set()
    items = sorted((it for it in plan.get("items") or [] if it["room"] in by_id), key=lambda it: (CATALOG[it["type"]].mount != "piso", it["h"]))
    for it in items:
        kind = CATALOG[it["type"]]
        if kind.mount in ("teto", "parede") and it["id"] not in hl:
            continue
        room = by_id[it["room"]]
        cx, cz = room["x"] + it["x"], room["z"] + it["z"]
        rot = math.radians(it["rot"])
        hw, hd = it["w"] / 2, it["d"] / 2
        ux, uz, vx, vz = math.cos(rot), -math.sin(rot), math.sin(rot), math.cos(rot)
        corners = [px(cx + sx * hw * ux + sz * hd * vx, cz + sx * hw * uz + sz * hd * vz) for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        base = _rgb(it.get("color"), "#b9b3a6")
        if it["id"] in hl:
            draw.polygon(corners, fill=AMBER, outline=(255, 236, 170))
            ex, ez = px(cx, cz)
            rr = max(hw, hd) * k + 10 * ss
            draw.ellipse((ex - rr, ez - rr, ex + rr, ez + rr), outline=AMBER, width=3 * ss)
        else:
            draw.polygon(corners, fill=_mix(base, (255, 255, 255), 0.08), outline=_mix(base, INK, 0.55))
    # paredes
    t = max(2 * ss, int(0.11 * k))
    for r in rooms:
        if r.get("outdoor"):
            draw.rectangle((*px(r["x"], r["z"]), *px(r["x"] + r["w"], r["z"] + r["d"])), outline=_mix(WALL, BG, 0.35), width=max(ss, t // 2))
    for r in rooms:
        if not r.get("outdoor"):
            draw.rectangle((*px(r["x"], r["z"]), *px(r["x"] + r["w"], r["z"] + r["d"])), outline=WALL, width=t)
    # aberturas: apaga o trecho da parede (porta/vão) ou risca em azul claro (janela)
    for op in plan.get("openings") or []:
        room = by_id.get(op["room"])
        if room is None:
            continue
        lx, lz = wall_point(room, op["wall"], op["offset"])
        gx, gz = room["x"] + lx, room["z"] + lz
        half = op["width"] / 2
        a, b = ((gx - half, gz), (gx + half, gz)) if op["wall"] in ("n", "s") else ((gx, gz - half), (gx, gz + half))
        if op["kind"] == "janela":
            draw.line((*px(*a), *px(*b)), fill=(150, 205, 232), width=max(ss, t // 2))
        else:
            other = by_id.get(op.get("to") or "")
            floor = _rgb(room["floor"].get("color"), _FLOOR_FALLBACK.get(room["floor"]["material"], "#cfcac0"))
            draw.line((*px(*a), *px(*b)), fill=_mix(floor, BG, 0.2 if other is not None or not room.get("outdoor") else 0.3), width=t + ss)
            if op["kind"] == "porta":  # o arco da folha
                hinge = a if op.get("hinge") != "d" else b
                inward = {"n": (0, 1), "s": (0, -1), "o": (1, 0), "l": (-1, 0)}[op["wall"]]
                tip = (hinge[0] + inward[0] * op["width"], hinge[1] + inward[1] * op["width"])
                draw.line((*px(*hinge), *px(*tip)), fill=_mix(WALL, (255, 255, 255), 0.25), width=ss)
    if labels:
        font = _font(int(max(11, min(20, 0.34 * scale)) * ss))
        small = _font(int(max(9, min(15, 0.24 * scale)) * ss))
        for r in rooms:
            cx, cz = px(r["x"] + r["w"] / 2, r["z"] + r["d"] / 2)
            name = _label(r["name"])
            box = draw.textbbox((0, 0), name, font=font)
            if box[2] > r["w"] * k - 8 * ss:
                continue  # cômodo estreito demais para o nome
            draw.text((cx - box[2] / 2 + ss, cz - box[3] + ss), name, fill=(0, 0, 0), font=font)
            draw.text((cx - box[2] / 2, cz - box[3]), name, fill=(250, 248, 240), font=font)
            sub = _label(f"{room_area(r):.0f} m²")
            sb = draw.textbbox((0, 0), sub, font=small)
            draw.text((cx - sb[2] / 2 + ss, cz + 3 * ss + ss), sub, fill=(0, 0, 0), font=small)  # sombra: num piso claro a área sumia
            draw.text((cx - sb[2] / 2, cz + 3 * ss), sub, fill=(214, 210, 198), font=small)
    out = io.BytesIO()
    img.resize((width, height), Image.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()

