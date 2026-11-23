"""A planta da casa (o que fica salvo e o que o visualizador desenha) e as contas de geometria que todos usam.

Coordenadas da planta, em metros: X cresce para o leste (direita), Z cresce para o sul (para baixo no papel), Y é a altura.
Cada cômodo é um retângulo `{x, z, w, d}` (canto noroeste + largura leste‑oeste + profundidade norte‑sul) com as paredes
`n`, `s`, `l` (leste) e `o` (oeste). Uma abertura (porta, janela, vão, portão) mora numa parede de um cômodo: `offset` é a
distância, ao longo da parede, do canto oeste (paredes n/s) ou norte (paredes l/o) até o centro dela. Um móvel tem o centro
`{x, z}` dentro do cômodo (a partir do canto noroeste) e `rot` em graus: 0 = de frente para o sul, 90 = leste, 180 = norte.

O modelo de visão não pensa em norte e sul: ele descreve cada cômodo como quem acabou de entrar — parede da `entrada`,
do `fundo`, da `esquerda` e da `direita`. `heading` guarda para onde a pessoa andava ao entrar; com ele as funções daqui
convertem entre os dois jeitos de falar (é também como o Bip responde "fica no fundo, à direita de quem entra").
"""

from __future__ import annotations

import math
import re
from typing import Any

from .catalog import CATALOG, ROOM_TYPES, norm_key, resolve_color, resolve_floor, resolve_room_type, resolve_type

VERSION = 1
SIDES = ("n", "l", "s", "o")
LOCAL_WALLS = ("entrada", "fundo", "esquerda", "direita")
HEADING_VEC = {"n": (0.0, -1.0), "l": (1.0, 0.0), "s": (0.0, 1.0), "o": (-1.0, 0.0)}
OPPOSITE = {"n": "s", "s": "n", "l": "o", "o": "l"}
# para onde a pessoa andava → qual parede da planta é cada parede "de quem entra"
_LOCAL_TO_SIDE = {
    "n": {"entrada": "s", "fundo": "n", "esquerda": "o", "direita": "l"},
    "l": {"entrada": "o", "fundo": "l", "esquerda": "n", "direita": "s"},
    "s": {"entrada": "n", "fundo": "s", "esquerda": "l", "direita": "o"},
    "o": {"entrada": "l", "fundo": "o", "esquerda": "s", "direita": "n"},
}
OPENING_KINDS = ("porta", "janela", "vao", "portao")
WALL_T = 0.06  # meia espessura de uma parede interna (o móvel "encostado" fica a isso da linha do cômodo)
DEFAULT_H = 2.7
EXTERIOR = {"color": "#ebe5d9", "trim": "#fbfaf6", "cap": "#3b3d42"}


# ----------------------------------------------------------------------------- pequenos utilitários
_NUM_TEXT = re.compile(r"\s*(-?\d+(?:[.,]\d+)?)\s*m?\s*")  # "4,2" ou "4,2 m": a medida que o modelo escreveu como texto, com vírgula


def num(value: Any, default: float, lo: float | None = None, hi: float | None = None) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):  # OverflowError: um inteiro de centenas de dígitos
        m = _NUM_TEXT.fullmatch(value) if isinstance(value, str) else None  # ("80 cm" não: lido como metros, viraria 80 m)
        v = float(m.group(1).replace(",", ".")) if m else default
    if v != v or v in (float("inf"), float("-inf")):
        v = default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def r2(v: float) -> float:
    return round(float(v) + 0.0, 3)


def slug(text: Any, fallback: str = "item") -> str:
    s = re.sub(r"[^a-z0-9]+", "_", norm_key(str(text or ""))).strip("_")
    return s[:40] or fallback


def unique_id(base: str, used: set[str]) -> str:
    cand, n = base, 2
    while cand in used:
        cand = f"{base}_{n}"
        n += 1
    used.add(cand)
    return cand


def text(value: Any, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit].rstrip()  # (sem o espaço do corte: normalizar de novo não muda nada)


LABEL_MAX, DETAILS_MAX = 160, 300  # o rótulo e os detalhes de um móvel (os mesmos cortes do editor do painel)
_SENTENCE_END = re.compile(r"[.;!?…](?=\s)")  # fim de frase ou de oração ("…da direita; degraus em leque…")


def split_text(value: Any, limit: int) -> tuple[str, str]:
    """(começo, resto) de um texto longo: o começo tem no máximo `limit` letras e termina no último fim de frase (ou ";") que
    cabe — senão, se a frase acabaria antes de 40% do limite, entre duas palavras —, nunca no meio de uma palavra; `começo +
    " " + resto` é o texto todo. É o que deixa a descrição do modelo chegar ao móvel sem corte: a escada que "faz a curva de
    90° à esquerda" não vira "à esq" (o desenho 3D lê a forma e o lado nesse texto), e o resto segue nos detalhes."""
    s = " ".join(str(value or "").split())
    if len(s) <= limit:
        return s, ""
    ends = [m.end() for m in _SENTENCE_END.finditer(s, 0, limit + 1) if 0.4 * limit <= m.end() <= limit]
    cut = ends[-1] if ends else s.rfind(" ", 0, limit + 1)
    if cut <= 0:  # uma palavra só, maior que o limite
        cut = limit
    return s[:cut].rstrip(), s[cut:].lstrip()


def clip(value: Any, limit: int) -> str:
    """O texto em uma linha com no máximo `limit` letras, cortado entre frases ou entre palavras (`split_text`)."""
    return split_text(value, limit)[0]


def seq(value: Any) -> list:
    """A lista, se for mesmo uma: um número, um texto ou um objeto no lugar dela vale como lista vazia."""
    return list(value) if isinstance(value, (list, tuple)) else []


def pick(value: Any, options) -> Any:
    """`value` se for um dos `options`, senão None. Só texto pode ser: uma lista ou um objeto no lugar de um id nem serve de chave."""
    return value if isinstance(value, str) and value in options else None


# ----------------------------------------------------------------------------- "de quem entra" ↔ planta
def local_to_side(heading: str, wall: str) -> str | None:
    return _LOCAL_TO_SIDE.get(heading if heading in HEADING_VEC else "n", {}).get(wall)


def side_to_local(heading: str, side: str) -> str | None:
    for wall, s in _LOCAL_TO_SIDE.get(heading if heading in HEADING_VEC else "n", {}).items():
        if s == side:
            return wall
    return None


def wall_len(room: dict, side: str) -> float:
    return float(room["w"] if side in ("n", "s") else room["d"])


def frac_to_offset(room: dict, side: str, frac: float) -> float:
    """`frac` 0..1 da esquerda para a direita de quem olha a parede por dentro → metros a partir do canto oeste/norte."""
    f = min(1.0, max(0.0, frac))
    length = wall_len(room, side)
    return length * (f if side in ("n", "l") else 1.0 - f)


def offset_to_frac(room: dict, side: str, offset: float) -> float:
    length = max(1e-6, wall_len(room, side))
    f = min(1.0, max(0.0, offset / length))
    return f if side in ("n", "l") else 1.0 - f


def local_to_point(room: dict, fx: float, fy: float) -> tuple[float, float]:
    """`fx` 0..1 da esquerda para a direita e `fy` 0..1 da entrada até o fundo (de quem entra) → ponto no cômodo."""
    h = room.get("heading") if room.get("heading") in HEADING_VEC else "n"
    w, d = float(room["w"]), float(room["d"])
    fx, fy = min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy))
    if h == "n":
        return fx * w, d - fy * d
    if h == "l":
        return fy * w, fx * d
    if h == "s":
        return w - fx * w, fy * d
    return w - fy * w, d - fx * d


def point_to_local(room: dict, x: float, z: float) -> tuple[float, float]:
    h = room.get("heading") if room.get("heading") in HEADING_VEC else "n"
    w, d = max(1e-6, float(room["w"])), max(1e-6, float(room["d"]))
    if h == "n":
        fx, fy = x / w, (d - z) / d
    elif h == "l":
        fx, fy = z / d, x / w
    elif h == "s":
        fx, fy = (w - x) / w, z / d
    else:
        fx, fy = (d - z) / d, (w - x) / w
    return min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy))


def facing_rot(side: str) -> float:
    """rot de um móvel de FRENTE para a parede `side`."""
    return {"s": 0.0, "l": 90.0, "n": 180.0, "o": 270.0}[side]


def inward_rot(side: str) -> float:
    """rot de um móvel ENCOSTADO na parede `side`, olhando para dentro do cômodo."""
    return facing_rot(OPPOSITE[side])


def wall_point(room: dict, side: str, offset: float, depth: float = 0.0) -> tuple[float, float]:
    """Ponto no cômodo a `offset` ao longo da parede e `depth` para dentro dela."""
    w, d = float(room["w"]), float(room["d"])
    if side == "n":
        return offset, depth
    if side == "s":
        return offset, d - depth
    if side == "o":
        return depth, offset
    return w - depth, offset


def opening_xz(room: dict, op: dict) -> tuple[float, float]:
    """O centro da abertura na planta (coordenadas globais)."""
    x, z = wall_point(room, op["wall"], float(op["offset"]))
    return float(room["x"]) + x, float(room["z"]) + z


def footprint(item: dict) -> tuple[float, float]:
    """Meia largura e meia profundidade do retângulo que o móvel ocupa no chão, já girado (aproximação por eixos)."""
    rot = math.radians(float(item.get("rot") or 0.0))
    w, d = float(item["w"]), float(item["d"])
    c, s = abs(math.cos(rot)), abs(math.sin(rot))
    return (w * c + d * s) / 2.0, (w * s + d * c) / 2.0


def room_area(room: dict) -> float:
    return float(room["w"]) * float(room["d"])


# ----------------------------------------------------------------------------- normalização (tudo que entra passa aqui)
def _room(raw: dict, used: set[str], levels: set[str], default_level: str) -> dict | None:
    if not isinstance(raw, dict):
        return None
    name = text(raw.get("name") or raw.get("nome"), 60)
    rtype = resolve_room_type(raw.get("type") or raw.get("tipo") or name)
    label, floor_mat, floor_color, outdoor_default = ROOM_TYPES[rtype]
    rid = unique_id(slug(raw.get("id") or name or rtype, "comodo"), used)
    floor = raw.get("floor") if isinstance(raw.get("floor"), dict) else {}
    wall = raw.get("wall") if isinstance(raw.get("wall"), dict) else {}
    ceiling = raw.get("ceiling") if isinstance(raw.get("ceiling"), dict) else {}
    material = resolve_floor(floor.get("material"), floor_mat)
    accent = wall.get("accent") if isinstance(wall.get("accent"), dict) else None
    acc = None
    if accent and accent.get("side") in SIDES and resolve_color(accent.get("color")):
        acc = {"side": accent["side"], "color": resolve_color(accent.get("color"))}
    outdoor = bool(raw["outdoor"]) if isinstance(raw.get("outdoor"), bool) else outdoor_default
    fence = raw.get("fence") if raw.get("fence") in ("muro", "grade", "nenhum") else ("muro" if outdoor else "nenhum")
    level = pick(raw.get("level"), levels) or default_level
    times = []
    for pair in seq(raw.get("times")):
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            a, b = num(pair[0], 0.0, 0.0), num(pair[1], 0.0, 0.0)
            if b > a:
                times.append([r2(a), r2(b)])
    return {
        "id": rid, "name": name or label, "type": rtype, "level": level,
        "x": r2(num(raw.get("x"), 0.0, -500, 500)), "z": r2(num(raw.get("z"), 0.0, -500, 500)),
        "w": r2(num(raw.get("w"), 3.0, 0.6, 40.0)), "d": r2(num(raw.get("d"), 3.0, 0.6, 40.0)),
        "h": r2(num(raw.get("h"), DEFAULT_H, 2.0, 6.0)), "outdoor": outdoor,
        "heading": pick(raw.get("heading"), HEADING_VEC) or "n",
        "floor": {"material": material, "color": resolve_color(floor.get("color"), floor_color if material == floor_mat else None)},
        "wall": {"color": resolve_color(wall.get("color"), "#f1ede4"), "accent": acc},
        "ceiling": {"color": resolve_color(ceiling.get("color"), "#fbfaf7")},
        "fence": fence,
        "frames": [int(f) for f in seq(raw.get("frames")) if isinstance(f, (int, float)) and 0 <= f < 100000][:60],
        "times": times[:12],
        "notes": text(raw.get("notes"), 600),
        "confidence": r2(num(raw.get("confidence"), 0.6, 0.0, 1.0)),
    }


def _opening(raw: dict, rooms: dict[str, dict], used: set[str]) -> dict | None:
    if not isinstance(raw, dict) or pick(raw.get("room"), rooms) is None or raw.get("wall") not in SIDES:
        return None
    room = rooms[raw["room"]]
    kind = raw.get("kind") if raw.get("kind") in OPENING_KINDS else "porta"
    length = wall_len(room, raw["wall"])
    default_w = {"porta": 0.82, "janela": 1.4, "vao": 1.2, "portao": 2.6}[kind]
    width = num(raw.get("width"), default_w, 0.4, max(0.4, length - 0.1))
    top = float(room["h"]) - 0.08
    if kind == "janela":
        sill = num(raw.get("sill"), 1.0, 0.0, top - 0.3)
        height = num(raw.get("height"), 1.2, 0.3, top - sill)
    else:
        sill = 0.0
        height = num(raw.get("height"), 2.1 if kind == "porta" else 2.3, 1.6, top)
    offset = num(raw.get("offset"), length / 2.0, width / 2.0 + 0.02, max(width / 2.0 + 0.02, length - width / 2.0 - 0.02))
    to = pick(raw.get("to"), rooms) if raw.get("to") != raw["room"] else None
    oid = unique_id(slug(raw.get("id") or f"{kind}_{room['id']}", kind), used)
    return {"id": oid, "kind": kind, "room": room["id"], "wall": raw["wall"], "offset": r2(offset), "width": r2(width), "height": r2(height),
            "sill": r2(sill), "to": to, "style": slug(raw.get("style") or "", "") if raw.get("style") else "",
            "hinge": "d" if raw.get("hinge") == "d" else "e", "main": bool(raw.get("main")), "label": text(raw.get("label"), 80)}


def _item(raw: dict, rooms: dict[str, dict], used: set[str]) -> dict | None:
    if not isinstance(raw, dict) or pick(raw.get("room"), rooms) is None:
        return None
    room = rooms[raw["room"]]
    label = clip(raw.get("label") or raw.get("descricao"), LABEL_MAX)
    kind = CATALOG[resolve_type(raw.get("type") or label)]
    w = num(raw.get("w"), kind.w, 0.03, 14.0)
    d = num(raw.get("d"), kind.d, 0.01, 14.0)
    h = num(raw.get("h"), kind.h, 0.01, 8.0)
    y_default = kind.y if kind.mount in ("parede", "sobre") else (float(room["h"]) - h if kind.mount == "teto" else 0.0)
    y = num(raw.get("y"), y_default, 0.0, max(0.0, float(room["h"])))
    if kind.mount == "teto":
        y = max(0.0, float(room["h"]) - h)
    iid = unique_id(slug(raw.get("id") or kind.key, kind.key), used)
    seats = raw.get("seats")
    return {
        "id": iid, "type": kind.key, "label": label or kind.label, "room": room["id"],
        "x": r2(num(raw.get("x"), float(room["w"]) / 2, 0.0, float(room["w"]))), "z": r2(num(raw.get("z"), float(room["d"]) / 2, 0.0, float(room["d"]))),
        # o arredondamento pode dar 360 (359,9999 → 360,0): o segundo módulo deixa em 0 ≤ rot < 360 e a normalização idempotente
        "rot": r2(num(raw.get("rot"), 0.0) % 360.0) % 360.0, "w": r2(w), "d": r2(d), "h": r2(h), "y": r2(y),
        "color": resolve_color(raw.get("color")), "color2": resolve_color(raw.get("color2")),
        "material": slug(raw.get("material") or "", "") if raw.get("material") else "",
        "on": str(raw.get("on")) if raw.get("on") else None,
        "wall": raw.get("wall") if raw.get("wall") in SIDES else None,
        "seats": int(num(seats, 0, 0, 16)) if seats not in (None, "") else None,
        "details": clip(raw.get("details"), DETAILS_MAX),
    }


def normalize_plan(data: Any) -> dict:
    """Uma planta válida a partir de qualquer coisa parecida com uma: campos conferidos, medidas dentro do possível,
    referências quebradas descartadas. É o que roda antes de gravar (edição no painel) e depois da montagem."""
    data = data if isinstance(data, dict) else {}
    levels: list[dict] = []
    seen: set[str] = set()
    for i, lv in enumerate(seq(data.get("levels"))):
        if isinstance(lv, dict):
            lid = unique_id(slug(lv.get("id") or lv.get("name") or f"nivel_{i}", "nivel"), seen)
            levels.append({"id": lid, "name": text(lv.get("name"), 40) or ("Térreo" if i == 0 else f"{i}º andar"),
                           "elevation": r2(num(lv.get("elevation"), i * 3.0, -20, 60))})
    if not levels:
        levels = [{"id": "terreo", "name": "Térreo", "elevation": 0.0}]
    level_ids = {lv["id"] for lv in levels}
    used: set[str] = set()
    rooms: dict[str, dict] = {}
    renamed: dict[str, str] = {}
    for raw in seq(data.get("rooms")):
        room = _room(raw, used, level_ids, levels[0]["id"])
        if room is not None:
            rooms[room["id"]] = room
            if isinstance(raw.get("id"), str):  # id repetido: quem chama "sala" fala do primeiro (o segundo virou "sala_2")
                renamed.setdefault(raw["id"], room["id"])

    def ref(value):
        return renamed.get(value, value) if isinstance(value, str) else value

    used_o: set[str] = set()
    openings = []
    for raw in seq(data.get("openings")):
        if isinstance(raw, dict):
            op = _opening({**raw, "room": ref(raw.get("room")), "to": ref(raw.get("to"))}, rooms, used_o)
            if op is not None:
                openings.append(op)
    used_i: set[str] = set()
    items = []
    id_map: dict[str, str] = {}
    for raw in seq(data.get("items")):
        if isinstance(raw, dict):
            it = _item({**raw, "room": ref(raw.get("room"))}, rooms, used_i)
            if it is not None:
                items.append(it)
                if isinstance(raw.get("id"), str):
                    id_map.setdefault(raw["id"], it["id"])
    by_id = {it["id"]: it for it in items}
    for it in items:
        on = id_map.get(it["on"], it["on"]) if it["on"] else None
        it["on"] = on if on in by_id and on != it["id"] and by_id[on]["room"] == it["room"] else None
    for it in items:  # "A sobre B sobre A" não apoia ninguém: quem fecha a volta fica solto
        seen_on, cur = set(), it
        while cur["on"] and cur["id"] not in seen_on:
            seen_on.add(cur["id"])
            cur = by_id[cur["on"]]
        if cur is it and seen_on:
            it["on"] = None
    ext = data.get("exterior") if isinstance(data.get("exterior"), dict) else {}
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    return {
        "version": VERSION,
        "name": text(data.get("name"), 80) or "Minha casa",
        "levels": levels,
        "rooms": list(rooms.values()),
        "openings": openings,
        "items": items,
        "path": [ref(r) for r in seq(data.get("path")) if pick(ref(r), rooms)][:200],
        "exterior": {k: resolve_color(ext.get(k), v) for k, v in EXTERIOR.items()},
        "meta": {"warnings": [t for t in (text(w, 240) for w in seq(meta.get("warnings"))) if t][:40], "summary": text(meta.get("summary"), 1200),
                 **{k: meta[k] for k in ("source", "model", "created", "video", "usage", "demo") if k in meta}},
    }


def plan_stats(plan: dict) -> dict:
    rooms = plan.get("rooms") or []
    indoor = [r for r in rooms if not r.get("outdoor")]
    return {"rooms": len(rooms), "items": len(plan.get("items") or []), "openings": len(plan.get("openings") or []),
            "area": round(sum(room_area(r) for r in indoor), 1), "outdoor_area": round(sum(room_area(r) for r in rooms if r.get("outdoor")), 1),
            "levels": len(plan.get("levels") or [])}


def plan_bounds(plan: dict, level: str | None = None) -> tuple[float, float, float, float]:
    rooms = [r for r in plan.get("rooms") or [] if level is None or r.get("level") == level]
    if not rooms:
        return 0.0, 0.0, 1.0, 1.0
    return (min(r["x"] for r in rooms), min(r["z"] for r in rooms), max(r["x"] + r["w"] for r in rooms), max(r["z"] + r["d"] for r in rooms))


# ----------------------------------------------------------------------------- o Bip falando da casa
_LOCAL_PT = {"entrada": "na parede da entrada", "fundo": "na parede do fundo", "esquerda": "na parede da esquerda", "direita": "na parede da direita"}


def where_in_room(room: dict, item: dict) -> str:
    """Onde o móvel está, do jeito que uma pessoa diria a quem entra no cômodo."""
    fx, fy = point_to_local(room, float(item["x"]), float(item["z"]))
    hx, hz = footprint(item)
    x, z, w, d = float(item["x"]), float(item["z"]), float(room["w"]), float(room["d"])
    gaps = {"o": x - hx, "l": w - x - hx, "n": z - hz, "s": d - z - hz}
    side, gap = min(gaps.items(), key=lambda kv: kv[1])
    across = "à esquerda" if fx < 0.36 else ("à direita" if fx > 0.64 else "no centro")
    deep = "logo na entrada" if fy < 0.36 else ("mais para o fundo" if fy > 0.64 else "no meio dela")
    if gap <= 0.4:
        wall = side_to_local(room.get("heading") or "n", side) or "fundo"
        return f"{_LOCAL_PT[wall]} de quem entra, {deep}" if wall in ("esquerda", "direita") else f"{_LOCAL_PT[wall]}, {across}"
    if 0.36 <= fx <= 0.64 and 0.36 <= fy <= 0.64:
        return "no meio do cômodo"
    depth = "perto da entrada" if fy < 0.36 else ("mais para o fundo" if fy > 0.64 else "no meio")
    return f"{depth}, {across}"


def describe_room(plan: dict, room: dict, *, max_items: int = 14) -> str:
    items = [it for it in plan.get("items") or [] if it["room"] == room["id"]]
    doors = [op for op in plan.get("openings") or [] if op["kind"] != "janela" and (op["room"] == room["id"] or op.get("to") == room["id"])]
    names = {r["id"]: r["name"] for r in plan.get("rooms") or []}
    links = sorted({names.get(op["to"] if op["room"] == room["id"] else op["room"], "") for op in doors if (op["to"] if op["room"] == room["id"] else op["room"])} - {""})
    windows = sum(1 for op in plan.get("openings") or [] if op["kind"] == "janela" and op["room"] == room["id"])
    parts = [f"{room['name']} ({room['w']:.1f} × {room['d']:.1f} m, {room_area(room):.0f} m²)"]
    if links:
        parts.append("liga com " + ", ".join(links))
    if windows:
        parts.append(f"{windows} janela{'s' if windows > 1 else ''}")
    if items:
        shown = "; ".join(f"{it['label']} {where_in_room(room, it)}" for it in items[:max_items])
        parts.append("tem: " + shown + (f"; e mais {len(items) - max_items}" if len(items) > max_items else ""))
    return ". ".join(parts) + "."


def describe_plan(plan: dict) -> str:
    st = plan_stats(plan)
    rooms = plan.get("rooms") or []
    head = f"{plan.get('name') or 'A casa'}: {st['rooms']} ambientes, cerca de {st['area']:.0f} m² de área interna"
    if st["levels"] > 1:
        head += f", {st['levels']} pavimentos"
    return head + ". Ambientes: " + ", ".join(f"{r['name']} ({room_area(r):.0f} m²)" for r in rooms) + "."


def find_in_plan(plan: dict, query: str, limit: int = 6) -> list[tuple[dict, dict]]:
    """(cômodo, móvel) que combinam com o que a pessoa procura: pelo nome dado na narração, pelo tipo ou pelos detalhes.
    Só fica o que combina quase tão bem quanto o melhor: quem procura o guarda-roupa não quer ouvir do cesto de roupa."""
    q = norm_key(query)
    if not q:
        return []
    words = [w for w in q.split() if len(w) > 2 and w not in ("que", "uma", "onde", "fica", "esta", "tem", "meu", "minha", "dos", "das", "para", "com")]
    rooms = {r["id"]: r for r in plan.get("rooms") or []}
    wanted = resolve_type(q, "")
    scored: list[tuple[float, dict, dict]] = []
    for it in plan.get("items") or []:
        hay = norm_key(f"{it['label']} {it.get('details', '')} {CATALOG[it['type']].label}")
        score = (3.0 if q in hay else 0.0) + sum(1.0 for w in words if w in hay) + (2.0 if wanted and it["type"] == wanted else 0.0)
        if score > 0 and it["room"] in rooms:
            place = norm_key(rooms[it["room"]]["name"])  # o cômodo dito só desempata: "o guarda-roupa da suíte" vem antes do do quarto
            scored.append((score + 0.5 * sum(1.0 for w in words if w in place), rooms[it["room"]], it))
    scored.sort(key=lambda t: -t[0])
    cut = scored[0][0] * 0.6 - 1e-9 if scored else 0.0  # uma palavra solta em comum ("roupa", "guarda") não é achado quando há um de verdade
    return [(room, it) for s, room, it in scored[:limit] if s >= cut]
