"""A montagem: do croqui que o modelo de visão escreveu (cômodo a cômodo, "de quem entra") à planta com coordenadas.

O modelo não mede nem desenha: ele diz, de cada cômodo, o tamanho aproximado e o que há em cada parede — inclusive as
portas e para onde levam. Aqui a casa é encaixada como um quebra‑cabeça, a partir da porta da rua:

1. as portas declaradas dos dois lados (A diz "porta para B", B diz "porta para A") viram ligações;
2. um primeiro encaixe, guloso: o primeiro cômodo fica na origem, com quem entra andando para o norte, e cada cômodo
   seguinte é colado no vizinho já posto de modo que a porta caia no mesmo ponto das duas paredes — isso define o GIRO de
   cada cômodo (que parede dele é norte, sul…) e um chute de posição;
3. o refino (`_refine_level`): as medidas que o modelo estima erram uns 10–20%, e coladas uma a uma esse erro se acumula até
   o fim do corredor. Então cada fato vira uma equação — "B encosta na parede leste de A", "a porta cai no mesmo ponto dos
   dois lados", "a sala tem uns 4 m" — e a casa inteira é resolvida de uma vez por mínimos quadrados, repartindo o erro
   entre todos; paredes vizinhas viram a mesma linha, cômodos que se pisam são separados, frestas pequenas são fechadas;
4. portas e janelas são presas às paredes de verdade (porta só onde os dois cômodos se encostam; janela e porta para a rua
   no trecho que dá para fora); os móveis vão para os lugares ditos ("parede do fundo, à esquerda") e são desencaixados uns
   dos outros e da frente das portas;
5. os pavimentos (`_levels`): cada um fica sobre o de baixo à altura do pé-direito TÍPICO dele (a mediana dos cômodos
   fechados) mais a laje. A caixa de escada não entra nessa conta: quem filma a escada vê o vão de dois andares e o modelo
   escreve 5,5 m de pé-direito — somado, o andar dos quartos ia parar a 8,7 m. A caixa fica com o pé-direito do pavimento
   (a escada atravessa o teto até o piso de cima; o vão no piso de cima é o desenho que abre) e cada escada sobe até o piso
   do pavimento de cima — o modelo só chuta a altura dela;
6. o pavimento de cima nasce na CHEGADA da escada (`_landing`): o cômodo onde ela chega cobre a caixa dela (o piso dele leva
   o vão), fica virado como quem chega por ela e passa da borda de chegada o bastante para pisar e andar — a borda e o lado
   de saída são os do desenho do painel (`stairs.py`). A escada contada duas vezes (vista da sala e de novo de dentro da
   caixa) vira uma só (`_merge_stairs`). A escada que sobe num poço fechado (`_closed_shaft`: o cômodo de cima mede a chegada
   como um vão do tamanho do lance, ou o dono disse `vao_escada: "fechado"`) chega de outro jeito (`_shaft_landing`): o poço
   vira um cômodo de escada lá em cima, entre paredes e sem piso, e o cômodo de chegada fica todo à frente dele, com as medidas
   do croqui — a faixa do corredor que liga a chegada às portas, e não um salão em volta do vão;
7. a trajetória medida no vídeo (`outline["trajetoria"]`, trajectory.py), quando há: o rumo de quem entra em cada cômodo decide
   o giro dele (`_solve_level`), a posição de entrada medida é um fato fraco do refino, a virada medida escolhe a parede que o
   croqui não disse, e a escada vira para chegar lá em cima como o vídeo mostra (`_turn_stair`). Valem as viradas DENTRO de cada
   trecho contínuo da medida (`segmento`): depois da escada de fora a grade pode travar 90° ao lado, e o trecho novo é ancorado
   pelo croqui (a escada desenhada), não pelo rumo absoluto (`_measured_want`);
8. o tamanho: o cômodo cresce para caber o que o croqui põe nele, com passagem (`_fit_contents`), e o pavimento de cima, quando
   o de baixo é a base dele, cobre o de baixo — o cômodo em balanço passa para uma parede com casa embaixo (`_onto_support`) e
   os de cima esticam até o contorno do de baixo (`_fill_over`);
9. por último, nada flutua: cada móvel acima do chão está num apoio, numa parede de verdade ou no teto (`_hold_up`).

Tudo o que não coube como dito vira um aviso em `meta.warnings` — é o que a pessoa confere e arruma no editor.
"""

from __future__ import annotations

import math
import statistics
from typing import Any

import numpy as np

from .catalog import CATALOG, ROOM_TYPES, norm_key, resolve_room_type, resolve_type
from .schema import (DEFAULT_H, DETAILS_MAX, HEADING_VEC, LABEL_MAX, OPPOSITE, WALL_T, clip, footprint, frac_to_offset, inward_rot, facing_rot,
                     local_to_point, local_to_side, normalize_plan, num, offset_to_frac, r2, seq, side_to_local, slug, split_text, text, unique_id, wall_len,
                     wall_point)
from .stairs import arrival as stair_arrival, hint_of, stair_shape

EPS = 0.04
SLAB = 0.2           # a laje entre um pavimento e o de cima
DOUBLE_H = 3.6       # pé-direito acima disso é duplo (a sala de dois andares, o vão da escada): não diz onde fica o piso de cima
STAIR_PIECE = 0.4    # uma escada mais baixa que 40% do andar é um pedaço dela ("o começo da escada" visto da sala): fica como dita
LANDING = 0.9        # de piso à frente da chegada da escada, no pavimento de cima
PASSAGE = 0.9        # de passagem ao lado do vão da escada, lá em cima, até as portas que não dão no patamar (≈ 0,9 m livres)
WELL_GAP = 0.1       # da caixa da escada até a parede do cômodo de cima (meia parede e folga): o vão nunca fica embaixo de parede
SHAFT_FIT = 0.35     # a chegada que o cômodo de cima mede com a largura do lance (até isto a mais) é um vão na parede: a escada sobe entre paredes
END_SNAP = 0.6       # a ponta da faixa de chegada que passa do poço da escada menos que isto (ou nem chega nele) vai até a linha dele
DUP_GAP = 1.5        # duas escadas de cômodos vizinhos a menos disso uma da outra são a mesma, contada de cada lado
DUP_MIN_H = 0.8      # o pedaço de escada mais baixo que isso, no vizinho, é degrau entre ambientes (a sala rebaixada), não a mesma escada
_CLIMB_WORDS = ("inicio da escada", "comeco da escada", "primeiros degraus", "sobe", "subida", "para cima", "de cima", "superior", "segundo andar",
                "lance")  # o pedaço que fala da subida até o outro pavimento
_WHERE_TO = ("quarto", "terraco", "sotao", "mezanino", "laje", "cobertura", "porao", "subsolo", "telhado", "deck")  # para onde a escada vai
DOOR_DEPTH = 0.9     # a faixa livre na frente de cada porta, vão ou portão, dos dois lados
LOW = 0.35           # móvel de piso até esta altura não barra quem passa (o tapete, a bandeja do gato): pode ficar na frente da porta
SHRINK = 0.85        # quanto um móvel de parede pode encolher ao longo dela para a porta ficar livre (o modelo erra as medidas)
WIDE = 2.0           # passagem a partir desta largura dá passagem a carro (o portão da garagem, a entrada da vaga)
_COUNTERS = frozenset(("bancada", "pia_cozinha", "armario_baixo", "ilha", "pia_banheiro"))  # tampo com gabinete: há o que se embuta nele
# o que tem tamanho de fábrica (não encolhe para caber ao lado da porta): eletrodoméstico, louça, cama, veículo, o pilar da casa
_RIGID = frozenset(("geladeira", "freezer", "fogao", "cooktop", "forno", "lava_loucas", "maquina_lavar", "secadora", "tanque", "vaso_sanitario",
                    "box", "banheira", "cama_casal", "cama_solteiro", "beliche", "berco", "piano", "aquario", "lareira", "carro", "moto",
                    "bicicleta", "escada", "pilar"))
_WALL_WORDS = {
    "entrada": ("entrada", "porta de entrada", "atras", "tras", "de onde entrei", "acesso"),
    "fundo": ("fundo", "fundos", "frente", "oposta", "em frente", "adiante"),
    "esquerda": ("esquerda", "esq", "lado esquerdo"),
    "direita": ("direita", "dir", "lado direito"),
    "centro": ("centro", "meio", "central", "livre", "solto", "ilha"),
}
_POS_WORDS = (("canto esquerdo", 0.1), ("canto direito", 0.9), ("esquerd", 0.2), ("direit", 0.8), ("centro", 0.5), ("meio", 0.5),
              ("inicio", 0.15), ("comeco", 0.15), ("fim", 0.85), ("final", 0.85))
_OUTSIDE = ("rua", "fora", "exterior", "externo", "calcada", "lado de fora", "outside")
_KIND_WORDS = (("janela", "janela"), ("basculante", "janela"), ("vitro", "janela"), ("portao", "portao"), ("vao", "vao"), ("arco", "vao"),
               ("abertura", "vao"), ("passagem", "vao"), ("porta", "porta"), ("escada", "escada"))
_KIND_PT = {"janela": "uma janela", "porta": "uma porta", "vao": "uma passagem", "portao": "um portão", "escada": "uma escada"}  # nos avisos
# a trajetória medida no vídeo (`outline["trajetoria"]`, de trajectory.py): o rumo de quem entra em cada cômodo decide o giro dele
# quando a confiança passa disto; perto de 45° (entre dois giros) não decide nada
TRAJ_OK = 0.5
TRAJ_SNAP = 30.0     # o rumo medido a até isto de um múltiplo de 90° vale como esse giro
TRAJ_FIRM = 0.6      # para mudar a porta de parede contra o croqui, a virada medida precisa de mais confiança que para só escolher
TRAJ_TURN = 0.75     # e para virar a escada desenhada (o desenho dela costuma estar certo; um rumo escorregado a estragaria)
W_TRAJ = 0.5         # peso da posição de entrada medida: fraco — a escala do caminho é grosseira (com ±0,5 m de erro, mais que isso estraga o croqui bom)
_DIR_PT = {"n": "o norte", "l": "o leste", "s": "o sul", "o": "o oeste"}
_WALL_PT = {"entrada": "da entrada", "fundo": "do fundo", "esquerda": "da esquerda", "direita": "da direita"}
_CLOCKWISE = ("n", "l", "s", "o")  # rumo 0, 90, 180, 270 (sentido horário visto de cima)


def _wall(value: Any, default: str = "fundo") -> str:
    t = norm_key(str(value or ""))
    if not t:
        return default
    for wall, words in _WALL_WORDS.items():
        if t == wall or t in words:
            return wall
    for wall, words in _WALL_WORDS.items():
        if any(w in t for w in (wall, *words)):
            return wall
    return default


def _frac(value: Any, default: float = 0.5) -> float:
    """Uma posição 0..1 a partir do que o modelo escreveu: 0.7, 70 (por cento), "70%", "0,7" ou uma palavra ("esquerda", "centro").
    Um pouco acima de 1 (1.05) é o fim da parede que passou da conta, não "1%": lido como porcentagem, mandaria o móvel para a
    outra ponta. Porcentagem é o que passa de 2."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        v = num(value, float("nan"))  # NaN, infinito ou um inteiro absurdo não são posição nenhuma
        return default if v != v else min(1.0, max(0.0, v / 100.0 if v > 2.0 else v))
    t = norm_key(str(value or ""))
    for word, f in _POS_WORDS:
        if word in t:
            return f
    s = str(value or "").strip().replace(",", ".")  # o número veio escrito como texto
    try:
        return min(1.0, max(0.0, float(s[:-1]) / 100.0)) if s.endswith("%") else _frac(float(s), default)
    except ValueError:
        return default


def _wall_frac(wall: str, pos: float) -> float:
    """O croqui dá a posição no referencial de quem ENTROU no cômodo (paredes da entrada e do fundo: 0 = lado esquerdo,
    1 = lado direito; paredes laterais: 0 = junto da entrada, 1 = junto do fundo). As contas da planta usam a fração da
    esquerda para a direita de quem OLHA para a parede por dentro — nas paredes da entrada e da direita, o sentido inverte."""
    return pos if wall in ("fundo", "esquerda") else 1.0 - pos


def _kind(value: Any) -> str:
    t = norm_key(str(value or ""))
    for word, kind in _KIND_WORDS:
        if word in t:
            return kind
    return "porta"


def _overlap(a: dict, b: dict) -> float:
    """Área em que dois retângulos se pisam (com folga para paredes que só se encostam)."""
    ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"]) - EPS
    oz = min(a["z"] + a["d"], b["z"] + b["d"]) - max(a["z"], b["z"]) - EPS
    return ox * oz if ox > 0 and oz > 0 else 0.0


def _total_overlap(rect: dict, placed: list[dict]) -> float:
    return sum(_overlap(rect, p) for p in placed)


def _heading_for(local_wall: str, side: str) -> str:
    """Para onde a pessoa andava ao entrar num cômodo cuja parede `local_wall` é a parede `side` da planta."""
    for h in HEADING_VEC:
        if local_to_side(h, local_wall) == side:
            return h
    return "n"


def _dims(room: dict, heading: str) -> tuple[float, float]:
    return (room["W"], room["D"]) if heading in ("n", "s") else (room["D"], room["W"])


def _shared(a: dict, side: str, b: dict) -> tuple[float, float] | None:
    """O trecho (no eixo da parede, coordenada global) em que a parede `side` de `a` encosta na parede oposta de `b`."""
    if side in ("n", "s"):
        line_a = a["z"] if side == "n" else a["z"] + a["d"]
        line_b = b["z"] + b["d"] if side == "n" else b["z"]
        lo, hi = max(a["x"], b["x"]), min(a["x"] + a["w"], b["x"] + b["w"])
    else:
        line_a = a["x"] if side == "o" else a["x"] + a["w"]
        line_b = b["x"] + b["w"] if side == "o" else b["x"]
        lo, hi = max(a["z"], b["z"]), min(a["z"] + a["d"], b["z"] + b["d"])
    if abs(line_a - line_b) > EPS or hi - lo < 0.3:
        return None
    return lo, hi


# ----------------------------------------------------------------------------- leitura do croqui
def _parse_room(raw: dict, used: set[str], levels: list[str]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    name = text(raw.get("nome") or raw.get("name"), 60)
    rid = unique_id(slug(raw.get("id") or name, "comodo"), used)
    entry = raw.get("entrada") if isinstance(raw.get("entrada"), dict) else {}
    piso = raw.get("piso") if isinstance(raw.get("piso"), dict) else {}
    paredes = raw.get("paredes") if isinstance(raw.get("paredes"), dict) else {}
    teto = raw.get("teto") if isinstance(raw.get("teto"), dict) else {}
    destaque = paredes.get("destaque") if isinstance(paredes.get("destaque"), dict) else None
    level = raw.get("pavimento") if raw.get("pavimento") in levels else levels[0]
    return {
        "id": rid, "raw_id": raw.get("id") if isinstance(raw.get("id"), str) else rid, "name": name, "type": resolve_room_type(raw.get("tipo") or name),
        "level": level, "outdoor": raw.get("externo") if isinstance(raw.get("externo"), bool) else None,
        "W": num(raw.get("largura"), 3.2, 0.8, 30.0), "D": num(raw.get("profundidade"), 3.2, 0.8, 30.0),
        "said": (num(raw.get("largura"), 3.2, 0.8, 30.0), num(raw.get("profundidade"), 3.2, 0.8, 30.0)),  # as medidas do croqui, como vieram
        "h": num(raw.get("pe_direito"), DEFAULT_H, 2.1, 6.0),
        "from": str(entry.get("de") or "") or None,
        "floor": {"material": piso.get("material"), "color": piso.get("cor")},
        "wall": {"color": paredes.get("cor")}, "accent": destaque, "ceiling": {"color": teto.get("cor")},
        "fence": raw.get("cercado"),
        "shaft": _shaft_said(raw.get("vao_escada")),  # o dono disse como é o vão da escada que chega aqui: fechado (entre paredes) ou aberto
        "openings": [o for o in seq(raw.get("aberturas")) if isinstance(o, dict)],
        "items": [m for m in seq(raw.get("moveis")) if isinstance(m, dict)],
        "times": raw.get("trechos") or [], "frames": raw.get("quadros") or [],
        "notes": text(raw.get("narracao") or raw.get("obs"), 600), "confidence": num(raw.get("confianca"), 0.6, 0.0, 1.0),
    }


def _connections(rooms: dict[str, dict], alias: dict[str, str], warnings: list[str]) -> tuple[list[dict], list[dict], list[dict]]:
    """→ (ligações entre cômodos, portas para a rua, janelas). Uma ligação junta o que A e B disseram da mesma porta."""
    halves: dict[tuple[str, str], list[dict]] = {}
    outside: list[dict] = []
    windows: list[dict] = []
    for room in rooms.values():
        for raw in room["openings"]:
            kind = _kind(raw.get("tipo"))
            wall = _wall(raw.get("parede"), "entrada" if raw.get("e_entrada") else "fundo")
            wall = "fundo" if wall == "centro" else wall
            half = {"room": room["id"], "wall": wall, "pos": _wall_frac(wall, _frac(raw.get("posicao"))), "width": num(raw.get("largura"), 0.0, 0.0, 12.0), "height": raw.get("altura"),
                    "sill": raw.get("peitoril"), "kind": kind, "style": raw.get("estilo"), "entry": bool(raw.get("e_entrada")),
                    "label": text(raw.get("obs") or raw.get("descricao"), 80)}
            if kind == "janela":
                windows.append(half)
                continue
            dest = str(raw.get("leva_a") or "")
            target = alias.get(dest) or alias.get(slug(dest, "")) or alias.get(norm_key(dest))
            if target is None or target == room["id"]:
                key = norm_key(str(raw.get("leva_a") or ""))
                if raw.get("leva_a") and key not in _OUTSIDE and not any(w in key for w in _OUTSIDE):
                    warnings.append(f"{room['name']}: {_KIND_PT[kind]} leva a “{text(raw.get('leva_a'), 40)}”, que não está na lista de cômodos — ficou como saída para fora.")
                outside.append(half)
                continue
            halves.setdefault((room["id"], target), []).append(half)
    links: list[dict] = []
    done: set[tuple[str, str]] = set()
    for (a, b), mine in halves.items():
        if (a, b) in done:
            continue
        theirs = list(halves.get((b, a), []))
        done.update({(a, b), (b, a)})
        for i in range(max(len(mine), len(theirs))):
            ha = mine[i] if i < len(mine) else None
            hb = theirs[i] if i < len(theirs) else None
            if ha is None:  # só B falou da porta: A fica como o lado que não sabe onde ela está
                ha, hb, a_id, b_id = hb, None, b, a
            else:
                a_id, b_id = a, b
            links.append({"a": a_id, "b": b_id, "one_sided": hb is None, "a_wall": ha["wall"], "a_pos": ha["pos"], "b_wall": hb["wall"] if hb else None,
                          "b_pos": hb["pos"] if hb else 0.5, "said": {a_id: (ha["wall"], ha["pos"]), **({b_id: (hb["wall"], hb["pos"])} if hb else {})}, "kind": "vao" if "vao" in (ha["kind"], hb["kind"] if hb else "") else ha["kind"],
                          "width": max(ha["width"], hb["width"] if hb else 0.0), "widths": {a_id: ha["width"], **({b_id: hb["width"]} if hb else {})},
                          "height": ha.get("height"), "style": ha.get("style") or (hb or {}).get("style"),
                          "label": ha.get("label") or (hb or {}).get("label") or ""})
    return links, outside, windows


# ----------------------------------------------------------------------------- o tamanho que o conteúdo pede
CIRC = 1.1           # largura mínima de um corredor/hall (≈ 1 m livre entre as paredes)
DOOR_SIDE = 0.15     # de parede ao lado de cada porta, nos dois lados (o batente e onde a folha encosta)
BED_SIDE = 0.6       # de passagem de cada lado da cama e ao pé dela
FRONT = 0.6          # na frente do guarda-roupa (a porta abre) e entre dois móveis que se encaram
KITCHEN_FRONT = 0.9  # entre as frentes de duas bancadas
GROW_MAX = 1.5       # o conteúdo faz o cômodo crescer até isso da medida do croqui (mais que isso é o croqui errado, não o cômodo)
_BEDS = frozenset(("cama_casal", "cama_solteiro", "beliche", "berco"))
_DEEP_FRONT = frozenset(("guarda_roupa", "cama_casal", "cama_solteiro", "beliche", "berco"))
_KITCHEN = frozenset(("bancada", "pia_cozinha", "armario_baixo", "ilha", "fogao", "geladeira", "freezer", "lava_loucas", "cooktop", "forno"))
_TABLES = frozenset(("mesa_jantar", "mesa_redonda"))
_CIRCULATION = frozenset(("corredor", "hall"))


def _content_min(room: dict, doors: list[tuple[str, float, float, str]]) -> tuple[float, float]:
    """O menor (largura, profundidade) — no referencial de quem entra — em que cabe o que o croqui pôs no cômodo, com passagem:
    em cada parede, os móveis encostados nela e as portas dela (cada porta com DOOR_SIDE de cada lado), a cama com BED_SIDE de
    cada lado (o criado-mudo fica nesse vão); de uma parede à da frente, os móveis que se encaram com FRONT entre eles
    (KITCHEN_FRONT entre bancadas), a cama e o guarda-roupa com FRONT à frente; a mesa de jantar com as cadeiras em volta; o
    corredor com CIRC de largura. `doors`: (parede do croqui, posição, largura, tipo)."""
    walls: dict[str, list[tuple[str, float, float, float]]] = {w: [] for w in ("entrada", "fundo", "esquerda", "direita")}
    tables: list[tuple[float, float]] = []
    for raw in room["items"]:
        key = resolve_type(raw.get("tipo") or raw.get("descricao") or raw.get("nome"))
        kind = CATALOG[key]
        if raw.get("sobre") or kind.mount != "piso" or not kind.solid or key == "escada":
            continue
        w, d, h = num(raw.get("largura"), kind.w, 0.03, 14.0), num(raw.get("profundidade"), kind.d, 0.01, 14.0), num(raw.get("altura"), kind.h, 0.01, 8.0)
        wall = _wall(raw.get("parede"), "centro" if key in _TABLES else "fundo")
        if wall == "centro":
            if key in _TABLES:
                tables.append((w, d))
            continue
        if h <= LOW or num(raw.get("afastamento"), 0.0, 0.0, 9.0) >= 0.15 or raw.get("altura_do_chao") not in (None, 0, 0.0):
            continue
        walls[wall].append((key, w, d, _frac(raw.get("posicao"))))
    need: dict[str, float] = {}
    for wall, row in walls.items():  # ao longo de cada parede: o comprimento que os móveis e as portas dela ocupam juntos
        length = room["W"] if wall in ("entrada", "fundo") else room["D"]
        spans = []  # (de, até) no croqui; o que se sobrepõe conta uma vez (o forno e a lava-louças embaixo do balcão, o criado-mudo
        for k, w, _d, p in row:  # no vão do lado da cama)
            half = w / 2 + (BED_SIDE if k in _BEDS else 0.01)
            spans.append((p * length - half, p * length + half))
        for dw, pos, width, kind in doors:
            if dw == wall:
                half = width / 2 + (DOOR_SIDE if kind == "porta" else 0.06)
                spans.append((_wall_frac(wall, pos) * length - half, _wall_frac(wall, pos) * length + half))
        at, end = 0.0, -1e9
        for a, b in sorted(spans):
            at += max(0.0, b - max(a, end))
            end = max(end, b)
        # os cantos: o móvel da parede do lado que chega até a faixa dos desta parede (o guarda-roupa da direita que vai até o fundo,
        # onde está a cama) toma a ponta dela — a fundura dele soma
        band = max((d for _k, _w, d, _p in row), default=0.0)
        if band > 0.0:
            for side_wall in (("esquerda", "direita") if wall in ("entrada", "fundo") else ("entrada", "fundo")):
                deep = 0.0
                other_len = room["D"] if wall in ("entrada", "fundo") else room["W"]
                zone = (other_len - band, other_len) if wall in ("fundo", "direita") else (0.0, band)
                for _k, w, d, p in walls[side_wall]:
                    if min(zone[1], p * other_len + w / 2) - max(zone[0], p * other_len - w / 2) > 0.05:
                        deep = max(deep, d)
                at += deep
        need[wall] = at
    across = {"largura": 0.0, "profundidade": 0.0}
    for (w1, w2), dim in ((("esquerda", "direita"), "largura"), (("entrada", "fundo"), "profundidade")):
        for k, _a, d, _p in walls[w1] + walls[w2]:
            across[dim] = max(across[dim], d + 2 * WALL_T + (FRONT if k in _DEEP_FRONT else 0.0))
        # os que se encaram: no croqui as duas paredes contam a posição no mesmo sentido (da entrada para o fundo nas laterais, da
        # esquerda para a direita nas outras)
        length = room["D"] if dim == "largura" else room["W"]
        for (wa, wb) in ((w1, w2), (w2, w1)):  # a porta na frente de um móvel: a faixa livre dela (DOOR_DEPTH) mais o móvel
            for _k, a1, d1, p1 in walls[wa]:
                for dw, pos, width, _kind in doors:
                    if dw == wb and abs(p1 - _wall_frac(wb, pos)) * length < (a1 + width) / 2:
                        across[dim] = max(across[dim], d1 + DOOR_DEPTH + 2 * WALL_T)
        for k1, a1, d1, p1 in walls[w1]:
            for k2, a2, d2, p2 in walls[w2]:
                if abs(p1 - p2) * length < (a1 + a2) / 2:
                    across[dim] = max(across[dim], d1 + d2 + 2 * WALL_T + (KITCHEN_FRONT if k1 in _KITCHEN and k2 in _KITCHEN else FRONT))
    W = max(need["entrada"], need["fundo"], across["largura"])
    D = max(need["esquerda"], need["direita"], across["profundidade"])
    for tw, td in tables:  # as cadeiras: FRONT em volta da mesa
        lo, hi = min(tw, td) + 2 * FRONT, max(tw, td) + 2 * FRONT
        W, D = (max(W, hi), max(D, lo)) if W >= D else (max(W, lo), max(D, hi))
    if room["type"] in _CIRCULATION:
        if room["W"] <= room["D"]:
            W = max(W, CIRC)
        else:
            D = max(D, CIRC)
    return W, D


def _fit_contents(rooms: dict[str, dict], links: list[dict], outside: list[dict], warnings: list[str]) -> None:
    """Antes do encaixe: o cômodo que o croqui mediu menor do que o que ele mesmo põe dentro cresce (até GROW_MAX), com aviso —
    senão os móveis se encavalam, a porta fica atrás do guarda-roupa e o corredor não tem parede para as portas que serve."""
    for room in rooms.values():
        doors = []
        for ln in links:
            for key, other in (("a", "b"), ("b", "a")):
                if ln[key] == room["id"] and ln[f"{key}_wall"] and rooms[ln[other]]["level"] == room["level"]:
                    doors.append((ln[f"{key}_wall"], ln[f"{key}_pos"], ln["width"] or {"vao": 1.4, "portao": 2.6}.get(ln["kind"], 0.82), ln["kind"]))
        doors += [(h["wall"], h["pos"], h["width"] or 0.9, h["kind"]) for h in outside if h["room"] == room["id"] and h["kind"] != "janela"]
        W, D = _content_min(room, doors)
        W, D = min(W, room["W"] * GROW_MAX), min(D, room["D"] * GROW_MAX)
        room["min"] = (W, D)  # o refino não aperta o cômodo para menos que isso (`_refine_level`)
        if W > room["W"] + 0.1 or D > room["D"] + 0.1:  # (uns centímetros a mais não valem o aviso)
            old = (room["W"], room["D"])
            room["W"], room["D"] = round(max(room["W"], W), 2), round(max(room["D"], D), 2)
            what = "as portas que ele serve, com folga" if room["type"] in _CIRCULATION else "os móveis e as portas que o croqui pôs nele, com passagem"
            warnings.append(f"{room['name']}: aumentei de {old[0]:.1f} × {old[1]:.1f} m para {room['W']:.1f} × {room['D']:.1f} m para caber {what} — "
                            "confira as medidas.")


def _trajectory(raw: Any, alias: dict[str, str], first: str | None = None) -> dict:
    """O contrato `outline["trajetoria"]` (trajectory.py) lido para a montagem → {"rooms": {cômodo: {"rumo", "heading": n/l/s/o ou
    None, "at": (x, z) ou None, "conf", "seg"}}, "turns": {(de, para): graus}, "scale": metros por unidade ou None, "offsets": {},
    "used": set()}. Ausente, malformado ou de outra versão: vazio (a montagem de sempre). O giro só vale com confiança boa e o rumo
    perto de um múltiplo de 90° — o croqui foi escrito "de quem entra", então o rumo de entrada diz qual parede do croqui é norte,
    sul… Os rumos são contados a partir do de `first` (o primeiro cômodo do percurso, que a montagem põe virado para o norte):
    o norte da medida é o do trecho mais cedo do roteiro, que pode ser outro cômodo."""
    out: dict = {"rooms": {}, "turns": {}, "scale": None, "offsets": {}, "used": set()}
    if not isinstance(raw, dict) or not isinstance(raw.get("comodos"), dict) or raw.get("versao") != 1 or raw.get("fonte") != "video":
        return out  # (outra versão ou outra fonte: os números podem querer dizer outra coisa)

    def rid_of(key: Any) -> str | None:
        key = str(key or "")
        return alias.get(key) or alias.get(slug(key, "")) or alias.get(norm_key(key))

    def real(value: Any, limit: float) -> float | None:
        if isinstance(value, bool):
            return None
        try:
            v = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return v if math.isfinite(v) and abs(v) <= limit else None

    for key, v in raw["comodos"].items():
        rid = rid_of(key)
        if rid is None or not isinstance(v, dict):
            continue
        rumo = real(v.get("rumo"), 720.0)
        conf = real(v.get("confianca"), 1e9)
        if rumo is None or conf is None or not 0.0 <= conf <= 1.0:
            rumo, conf = None, 0.0  # (a confiança 7 não é "muita": é um número estragado)
        seg = v.get("segmento", 0)
        seg = seg if isinstance(seg, int) and not isinstance(seg, bool) and 0 <= seg < 10_000 else 0
        at = v.get("entrada")
        pt = None
        if isinstance(at, (list, tuple)) and len(at) == 2:
            ax, az = num(at[0], float("nan")), num(at[1], float("nan"))
            pt = (ax, az) if ax == ax and az == az and abs(ax) < 1e4 and abs(az) < 1e4 else None
        out["rooms"][rid] = {"rumo": rumo, "heading": None, "at": pt, "conf": conf, "seg": seg}
    zero = (out["rooms"].get(first) or {}).get("rumo") if first else None
    out["seg0"] = (out["rooms"].get(first) or {}).get("seg", 0) if first else 0  # as posições de entrada só valem no trecho do primeiro
    for v in out["rooms"].values():
        if v["rumo"] is None:
            continue
        if zero is not None:
            v["rumo"] -= zero
        if v["conf"] >= TRAJ_OK:
            k = round((v["rumo"] % 360.0) / 90.0)
            if abs(v["rumo"] % 360.0 - 90.0 * k) <= TRAJ_SNAP:
                v["heading"] = _CLOCKWISE[k % 4]
    for t in seq(raw.get("viradas")):
        if isinstance(t, dict):
            # a virada vale em relação ao giro de quem ENTROU no vizinho: a diferença entre os rumos de entrada dos dois
            # ("entre_entradas") é essa grandeza; "graus" (a virada só ali na passagem) perde o que se girou dentro do vizinho
            a, b = rid_of(t.get("de")), rid_of(t.get("para"))
            g = num(t.get("entre_entradas"), float("nan"))
            g = g if g == g else num(t.get("graus"), float("nan"))
            if a and b and a != b and g == g:
                out["turns"].setdefault((a, b), g)
    scale = num(raw.get("escala_m"), 0.0)
    out["scale"] = scale if 0.05 <= scale <= 20.0 else None
    return out


def _turned(heading: str, graus: float) -> str | None:
    """O giro `heading` virado de `graus` (+ = à direita, sentido horário visto de cima); None perto de 45°."""
    k = round(graus / 90.0)
    if abs(graus - 90.0 * k) > TRAJ_SNAP:
        return None
    return _CLOCKWISE[(_CLOCKWISE.index(heading) + k) % 4]


def _measured_want(traj: dict | None, rid: str, anchor_id: str | None, anchor_heading: str | None) -> tuple[str | None, float]:
    """O giro de quem entra em `rid` pelo vídeo — vindo do vizinho `anchor_id`, já posto com o giro `anchor_heading` — e a confiança.
    Vale a virada medida DENTRO de um trecho contínuo da medida (`seg`, trajectory._segments): do vizinho medido no mesmo trecho, a
    diferença entre os dois rumos aplicada ao giro com que ele ficou (a deriva lenta não se acumula de cômodo em cômodo); senão o
    rumo do próprio cômodo, se o trecho dele já foi ancorado por outro cômodo posto. O trecho que nenhum cômodo posto ancorou
    ainda (logo depois da escada de fora, onde a grade pode ter travado 90° ao lado) não decide nada: o croqui ancora."""
    me = ((traj or {}).get("rooms") or {}).get(rid)
    if not me or me["heading"] is None:
        return None, 0.0
    an = traj["rooms"].get(anchor_id) if anchor_id else None
    if an and an["heading"] is not None and an["seg"] == me["seg"] and anchor_heading in _CLOCKWISE:
        k = _CLOCKWISE.index(me["heading"]) - _CLOCKWISE.index(an["heading"])
        return _CLOCKWISE[(_CLOCKWISE.index(anchor_heading) + k) % 4], min(me["conf"], an["conf"])
    off = traj["offsets"].get(me["seg"])
    if off is not None:
        return _CLOCKWISE[(_CLOCKWISE.index(me["heading"]) + off) % 4], me["conf"]
    return None, 0.0


def _traj_placed(traj: dict | None, rid: str, heading: str, trusted: bool = True) -> None:
    """`rid` ficou com o giro `heading`: o trecho da medida dele fica ancorado aí (o primeiro cômodo posto de cada trecho manda).
    `trusted` falso: o rumo medido dele foi recusado (contradizia o croqui com pouca confiança) — não ancora nada."""
    me = ((traj or {}).get("rooms") or {}).get(rid)
    if trusted and me and me["heading"] is not None and heading in _CLOCKWISE:
        traj["offsets"].setdefault(me["seg"], (_CLOCKWISE.index(heading) - _CLOCKWISE.index(me["heading"])) % 4)


# ----------------------------------------------------------------------------- encaixe dos cômodos
def _place_from(anchor: dict, link_side: str, door_axis: float, room: dict, b_wall: str, b_pos: float, door_w: float, placed: list[dict]) -> dict:
    """O retângulo de `room` colado na parede `link_side` do cômodo `anchor`, com a porta em `door_axis` (coordenada global
    no eixo da parede). Desliza e, se preciso, encolhe para não pisar em quem já está posto."""
    side_b = OPPOSITE[link_side]
    heading = _heading_for(b_wall, side_b)
    w, d = _dims(room, heading)
    along_x = link_side in ("n", "s")
    length = w if along_x else d
    off = frac_to_offset({"w": w, "d": d}, side_b, b_pos)
    half = min(door_w, max(0.5, length - 0.2)) / 2.0 + 0.06

    def rect(offset: float, w_: float = w, d_: float = d) -> dict:
        if along_x:
            x = door_axis - offset
            z = anchor["z"] - d_ if link_side == "n" else anchor["z"] + anchor["d"]
        else:
            z = door_axis - offset
            x = anchor["x"] - w_ if link_side == "o" else anchor["x"] + anchor["w"]
        return {"x": x, "z": z, "w": w_, "d": d_}

    off = min(max(off, half), max(half, length - half))
    best = rect(off)
    best_cost = _total_overlap(best, placed)
    if best_cost > 0:  # desliza ao longo da parede, mantendo a porta dentro das duas paredes
        steps = int(max(0.0, length - 2 * half) / 0.1) + 1
        for i in range(steps + 1):
            cand_off = half + (length - 2 * half) * (i / steps if steps else 0.0)
            cand = rect(cand_off)
            cost = _total_overlap(cand, placed) + abs(cand_off - off) * 1e-3
            if cost < best_cost:
                best, best_cost, off = cand, cost, cand_off
            if best_cost < 1e-3:
                break
    if _total_overlap(best, placed) > 0:  # encolhe: primeiro ao longo da parede, depois na profundidade
        for shrink in (0.9, 0.8, 0.7, 0.6):
            for mode in ("along", "depth", "both"):
                shrink_w = mode == "both" or (mode == "along") == along_x  # "along" = a medida que corre junto da parede do vizinho
                shrink_d = mode == "both" or (mode == "along") != along_x
                w2, d2 = (w * shrink if shrink_w else w), (d * shrink if shrink_d else d)
                if min(w2, d2) < 0.8:
                    continue
                length2 = w2 if along_x else d2
                for i in range(11):
                    cand_off = half + max(0.0, length2 - 2 * half) * i / 10.0
                    cand = rect(cand_off, w2, d2)
                    if _total_overlap(cand, placed) < 1e-3:
                        return {**cand, "heading": heading, "shrunk": True}
    return {**best, "heading": heading, "overlap": _total_overlap(best, placed) > 1e-3}


def _door_axis(rect: dict, side: str, pos: float) -> float:
    px, pz = wall_point(rect, side, frac_to_offset(rect, side, pos))
    return rect["x"] + px if side in ("n", "s") else rect["z"] + pz


def _free_pos(anchor: dict, side: str, anchor_id: str, wall: str, ln: dict, links: list[dict]) -> float:
    """A fração da parede `wall` do vizinho para a porta `ln` que mudou de parede (pelo giro medido no vídeo): o meio, se a parede
    está livre; senão o ponto mais longe das outras portas dela — a sala com o vão largo para o corredor no fundo e a escada que
    passou para o mesmo fundo: a escada vai para o canto que sobra, não para cima do vão."""
    length = max(0.5, wall_len(anchor, side))
    mine = (ln["width"] or 0.8) / 2.0
    taken = []
    for other in links:
        if other is ln:
            continue
        for key in ("a", "b"):
            if other[key] == anchor_id and other[f"{key}_wall"] == wall:
                taken.append((other[f"{key}_pos"] * length, (other["width"] or 0.8) / 2.0))
    if not taken:
        return 0.5
    best = max((i / 20.0 for i in range(2, 19)), key=lambda f: (round(min(abs(f * length - c) - mine - h for c, h in taken), 2), -abs(f - 0.5)))
    return best


def _through(ln: dict) -> list[dict]:
    """A ligação que passa por baixo do lance de uma escada (`via`, de `_solve_level`) vira duas: do cômodo de onde ela sai até a
    caixa da escada (na parede e no ponto ditos) e da caixa até o cômodo do outro lado. As outras ficam como são."""
    if not ln.get("via"):
        return [ln]
    near = "a" if ln["a"] == ln["via_from"] else "b"
    far = "b" if near == "a" else "a"
    first = {**ln, "a": ln[near], "a_wall": ln[f"{near}_wall"], "a_pos": ln[f"{near}_pos"], "b": ln["via"], "b_wall": None, "b_pos": 0.5,
             "one_sided": True, "via": None}
    second = {**ln, "a": ln["via"], "a_wall": ln["via_wall"], "a_pos": ln["via_pos"], "b": ln[far], "b_wall": ln[f"{far}_wall"],
              "b_pos": ln[f"{far}_pos"], "via": None}
    first["through"] = True
    return [first, second]


def _solve_level(order: list[str], rooms: dict[str, dict], links: list[dict], warnings: list[str], seed: dict[str, dict],
                 traj: dict | None = None) -> dict[str, dict]:
    """Posiciona os cômodos de um pavimento. `seed` traz os que já chegam postos (o topo de uma escada). `traj` (`_trajectory`):
    o giro medido no vídeo de quem entra num cômodo manda no giro dele — a porta do vizinho por onde se entra passa para a
    parede que leva até ele; sem rumo medido, a virada medida de um cômodo para o outro escolhe a parede que o croqui não disse."""
    turns = (traj or {}).get("turns") or {}
    placed: dict[str, dict] = dict(seed)
    if not placed and order:
        first = rooms[order[0]]
        # o primeiro da casa é o norte, por definição (os rumos medidos são contados a partir dele); o primeiro de um pavimento sem
        # escada que chegue nele segue o rumo medido, se o trecho dele já foi ancorado embaixo
        h0 = _measured_want(traj, first["id"], None, None)[0] or "n"
        w0, d0 = _dims(first, h0)
        placed[first["id"]] = {"x": 0.0, "z": 0.0, "w": w0, "d": d0, "heading": h0}
        _traj_placed(traj, first["id"], h0)
    pending = [rid for rid in order if rid not in placed]

    def stairs_first(queue: list[str]):
        """A ordem do percurso, mas a caixa de escada vai assim que o vizinho dela está posto: o lugar dela é justo (o pé fica
        na porta e a chegada lá em cima depende dela); os outros vizinhos do mesmo cômodo se ajeitam em volta."""
        for rid in queue:
            for st in [r for r in pending if rooms[r]["type"] == "escada" and
                       any((ln["a"] == r and ln["b"] in placed) or (ln["b"] == r and ln["a"] in placed) for ln in links)]:
                yield st
            if rid in pending:
                yield rid

    progress = True
    while pending and progress:
        progress = False
        for rid in stairs_first(list(pending)):
            if rid not in pending:
                continue
            room = rooms[rid]
            cands = [ln for ln in links if (ln["a"] == rid and ln["b"] in placed) or (ln["b"] == rid and ln["a"] in placed)]
            if not cands:
                continue
            cands.sort(key=lambda ln: 0 if room["from"] in (ln["a"], ln["b"]) else 1)  # de preferência, por onde a pessoa entrou
            ln = cands[0]
            if ln["a"] == rid:  # o cômodo novo é quem declarou a porta primeiro
                anchor_id, my_wall, my_pos, an_wall, an_pos = ln["b"], ln["a_wall"], ln["a_pos"], ln["b_wall"], ln["b_pos"]
            else:
                anchor_id, my_wall, my_pos, an_wall, an_pos = ln["a"], ln["b_wall"], ln["b_pos"], ln["a_wall"], ln["a_pos"]
            anchor = placed[anchor_id]
            if my_wall is None:
                my_wall, my_pos = "entrada", 0.5
            want, sure = _measured_want(traj, rid, anchor_id, anchor["heading"])
            trusted = True
            if want is not None and an_wall is not None and side_to_local(anchor["heading"], OPPOSITE[local_to_side(want, my_wall)]) != an_wall \
                    and sure < TRAJ_FIRM:
                want, trusted = None, False  # contradiz a parede que o croqui disse, com pouca confiança: fica o croqui
            if want is None and an_wall is None and (anchor_id, rid) in turns:
                want = _turned(anchor["heading"], turns[(anchor_id, rid)])  # entrando por esta porta, a câmera virou tanto
            if want is not None:
                (traj or {}).get("used", set()).add(rid)
                # quem entra por esta porta olha para `want`: o cômodo fica desse lado do vizinho, com a parede dele que o croqui
                # diz ter a porta virada para o vizinho — e a porta do vizinho vai para a parede que dá para cá
                side_want = OPPOSITE[local_to_side(want, my_wall)]
                wall_want = side_to_local(anchor["heading"], side_want)
                if an_wall is not None and wall_want != an_wall:
                    warnings.append(f"{room['name']}: o vídeo mostra que quem entra aqui olha para {_DIR_PT[want]} — a porta de "
                                    f"{rooms[anchor_id]['name']} para cá passou da parede {_WALL_PT[an_wall]} para a {_WALL_PT[wall_want]}; confira.")
                    an_pos = _free_pos(anchor, local_to_side(anchor["heading"], wall_want), anchor_id, wall_want, ln, links)
                elif an_wall is None:
                    an_pos = _free_pos(anchor, local_to_side(anchor["heading"], wall_want), anchor_id, wall_want, ln, links)
                an_wall = wall_want
                ln["b_wall" if ln["a"] == rid else "a_wall"], ln["b_pos" if ln["a"] == rid else "a_pos"] = an_wall, an_pos
            if an_wall is None:  # o vizinho não falou desta porta: usa a primeira parede dele em que o cômodo cabe sem pisar em ninguém
                others = [p for k, p in placed.items() if k != anchor_id]
                options = []
                for local in ("fundo", "direita", "esquerda", "entrada"):
                    side = local_to_side(anchor["heading"], local)
                    cand = _place_from(anchor, side, _door_axis(anchor, side, 0.5), room, my_wall, my_pos, ln["width"] or 0.8, others)
                    options.append((1 if cand.get("overlap") else 0, local, cand))
                options.sort(key=lambda o: o[0])
                an_wall, an_pos = options[0][1], 0.5
                warnings.append(f"{room['name']}: {rooms[anchor_id]['name']} não mostrou onde fica a porta entre os dois — escolhi uma parede livre; confira.")
                ln["b_wall" if ln["a"] == rid else "a_wall"], ln["b_pos" if ln["a"] == rid else "a_pos"] = an_wall, an_pos
            side = local_to_side(anchor["heading"], an_wall)
            others = [p for k, p in placed.items() if k != anchor_id]
            rect = _place_from(anchor, side, _door_axis(anchor, side, an_pos), room, my_wall, my_pos, ln["width"] or 0.8, others)
            stair = None
            if room["type"] != "escada" and (rect.get("overlap") or rect.get("shrunk")):
                stair = next((k for k, p in placed.items() if k != anchor_id and rooms[k]["type"] == "escada" and _covered(rooms[k])
                              and rooms[k]["level"] == room["level"] and not rooms[k].get("shaft_of")  # (o poço lá em cima não tem chão embaixo do lance)
                              and _shared(anchor, side, p) is not None and _overlap(_place_from(anchor, side, _door_axis(anchor, side, an_pos), room,
                                                                                               my_wall, my_pos, ln["width"] or 0.8, []), p) > 0.3), None)
            if stair is not None:
                # a passagem dita dá na caixa da escada, que tomou essa parede do vizinho: o lance passa por cima do caminho (a
                # escada que sobe da sala por cima da passagem para a cozinha). O cômodo fica do outro lado da caixa e a
                # passagem atravessa por baixo do lance (`_through`)
                box = placed[stair]
                lo, hi = _shared(anchor, side, box)
                axis = min(max(_door_axis(anchor, side, an_pos), lo + 0.5), hi - 0.5)
                rest = [p for k, p in placed.items() if k not in (anchor_id, stair)]
                beyond = _place_from(box, side, axis, room, my_wall, my_pos, ln["width"] or 0.8, rest)
                if not beyond.get("overlap"):
                    rect = beyond
                    ln.update(via=stair, via_from=anchor_id, via_wall=side_to_local(box["heading"], side),

                              via_pos=offset_to_frac(box, side, axis - (box["x"] if side in ("n", "s") else box["z"])))
                    warnings.append(f"{room['name']}: a passagem de {rooms[anchor_id]['name']} para cá dá na caixa da escada "
                                    f"{rooms[stair]['name']} — pus {room['name']} do outro lado dela, com o caminho por baixo do lance; confira.")
            rect.pop("shrunk", None)
            rect.pop("overlap", None)
            placed[rid] = rect
            _traj_placed(traj, rid, rect["heading"], trusted)
            ln["tree"] = True
            pending.remove(rid)
            progress = True
    if pending:  # sem porta para ninguém: vão em fila ao lado da casa
        x = max((p["x"] + p["w"] for p in placed.values()), default=0.0) + 1.0
        z = min((p["z"] for p in placed.values()), default=0.0)
        for rid in pending:
            room = rooms[rid]
            placed[rid] = {"x": x, "z": z, "w": room["W"], "d": room["D"], "heading": "n"}
            z += room["D"] + 0.6
            warnings.append(f"{room['name']}: não achei a porta que liga este cômodo ao resto — ficou ao lado da casa; arraste para o lugar.")
    return placed


def _trim_overlaps(ids: list[str], placed: dict[str, dict], fixed: frozenset[str] | set[str] = frozenset()) -> list[tuple[str, str]]:
    """Cômodos que continuam se pisando depois de empurrar (um pequeno imprensado entre dois vai e volta sem sair): aqui ninguém
    anda — os dois cedem até uma divisa no meio da invasão, pelo eixo em que isso custa menos parede. Só encolhe, então não cria
    invasão nova. Devolve os pares que não deu para aparar (nenhum dos dois pode ficar com menos de 0,8 m). Um cômodo `fixed`
    (o da chegada de uma escada) não cede: a divisa fica na parede dele."""
    stuck: list[tuple[str, str]] = []
    for i, a_id in enumerate(ids):
        for b_id in ids[i + 1:]:
            a, b = placed[a_id], placed[b_id]
            if _overlap(a, b) <= 1e-3 or (a_id in fixed and b_id in fixed):
                continue
            pin = a if a_id in fixed else b if b_id in fixed else None
            cuts = []
            for pos, size in (("x", "w"), ("z", "d")):
                first, second = (a, b) if a[pos] + a[size] / 2 <= b[pos] + b[size] / 2 else (b, a)
                lo, hi = first[pos] + 0.8, second[pos] + second[size] - 0.8  # onde a divisa pode ficar sem esmagar nenhum dos dois
                if pin is first:  # a divisa na parede do fixo: só o outro encolhe
                    lo = max(lo, first[pos] + first[size])
                elif pin is second:
                    hi = min(hi, second[pos])
                if lo <= hi:
                    mid = (max(a[pos], b[pos]) + min(a[pos] + a[size], b[pos] + b[size])) / 2
                    cuts.append((first[pos] + first[size] - second[pos], pos, size, first, second, min(max(mid, lo), hi)))
            if not cuts:
                stuck.append((a_id, b_id))
                continue
            _lost, pos, size, first, second, line = min(cuts, key=lambda c: c[0])
            end = second[pos] + second[size]
            first[size] = line - first[pos]
            second[pos], second[size] = line, end - line
    return [(a_id, b_id) for a_id, b_id in stuck if _overlap(placed[a_id], placed[b_id]) > 1e-3]


def _push_apart(ids: list[str], placed: dict[str, dict], fixed: frozenset[str] | set[str] = frozenset()) -> list[tuple[str, str]]:
    """Último recurso para cômodos que ficaram se pisando: afasta o menor pelo eixo de menor invasão (o `fixed`, onde a escada
    chega, nunca: o outro sai); o que nem assim se separa é aparado (`_trim_overlaps`). Devolve os pares que sobraram um por
    cima do outro."""
    for _ in range(40):
        moved = False
        for i, a_id in enumerate(ids):
            for b_id in ids[i + 1:]:
                a, b = placed[a_id], placed[b_id]
                if _overlap(a, b) <= 1e-3 or (a_id in fixed and b_id in fixed):
                    continue
                ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
                oz = min(a["z"] + a["d"], b["z"] + b["d"]) - max(a["z"], b["z"])
                mover, other = (b, a) if (a["w"] * a["d"] >= b["w"] * b["d"] or a_id in fixed) and b_id not in fixed else (a, b)
                if ox <= oz:
                    mover["x"] += ox if mover["x"] + mover["w"] / 2 >= other["x"] + other["w"] / 2 else -ox
                else:
                    mover["z"] += oz if mover["z"] + mover["d"] / 2 >= other["z"] + other["d"] / 2 else -oz
                moved = True
        if not moved:
            return []
    return _trim_overlaps(ids, placed, fixed)


def _close_gaps(ids: list[str], placed: dict[str, dict], gap: float = 0.36, fixed: set[str] | frozenset[str] = frozenset()) -> None:
    """Paredes de vizinhos que quase se encostam passam a ser a mesma parede (os dois crescem até o meio da fresta; o `fixed`, o
    poço da escada, não cede: o outro vai até ele)."""
    for i, a_id in enumerate(ids):
        for b_id in ids[i + 1:]:
            a, b = placed[a_id], placed[b_id]
            if a_id in fixed and b_id in fixed:
                continue
            for axis, size, cross, csize in (("x", "w", "z", "d"), ("z", "d", "x", "w")):
                span = min(a[cross] + a[csize], b[cross] + b[csize]) - max(a[cross], b[cross])
                if span < 0.4:
                    continue
                first, second = (a, b) if a[axis] <= b[axis] else (b, a)
                g = second[axis] - (first[axis] + first[size])
                if 1e-4 < abs(g) <= gap:
                    mid = first[axis] + first[size] + g / 2.0
                    if (a_id if first is a else b_id) in fixed:
                        mid = first[axis] + first[size]
                    elif (a_id if second is a else b_id) in fixed:
                        mid = second[axis]
                    trial_first = {**first, size: mid - first[axis]}
                    trial_second = {**second, axis: mid, size: second[axis] + second[size] - mid}
                    others = [placed[k] for k in ids if k not in (a_id, b_id)]
                    if trial_first[size] < 0.7 or trial_second[size] < 0.7:
                        continue
                    if _total_overlap(trial_first, others) > 1e-3 or _total_overlap(trial_second, others) > 1e-3:
                        continue
                    first[size] = trial_first[size]
                    second[axis], second[size] = trial_second[axis], trial_second[size]


# ----------------------------------------------------------------------------- o pavimento de cima sobre o de baixo
SUPPORT_PAD = 0.1    # a fresta entre dois cômodos de baixo (a parede) também segura o de cima
FLOOR_OVER = 0.6     # o pavimento de baixo é a base do de cima quando a área fechada dele passa disto da área que o de cima diz ter
FILL_RATE = 0.015    # quanto cada cômodo cresce por volta, em fração do tamanho dele (proporcional: o grande cresce mais)
_SMALL_ROOMS = frozenset(("banheiro", "lavabo", "closet", "despensa", "deposito", "lavanderia"))


def _rect_box(r: dict, pad: float = 0.0) -> tuple[float, float, float, float]:
    return r["x"] - pad, r["z"] - pad, r["x"] + r["w"] + pad, r["z"] + r["d"] + pad


def _supported(rect: dict, support: list[tuple[float, float, float, float]]) -> float:
    """A fração da área de `rect` que tem pavimento embaixo (`support`: retângulos do de baixo, que não se pisam)."""
    x0, z0, x1, z1 = _rect_box(rect)
    area = max(1e-6, (x1 - x0) * (z1 - z0))
    got = sum(max(0.0, min(x1, b[2]) - max(x0, b[0])) * max(0.0, min(z1, b[3]) - max(z0, b[1])) for b in support)
    return min(1.0, got / area)


def _inside(box: tuple[float, float, float, float], region: list[tuple[float, float, float, float]]) -> float:
    """Quanto da faixa `box` cai em `region` (a fração dos pontos a cada 10 cm na linha do meio dela, com as pontas)."""
    x0, z0, x1, z1 = box
    long_x = x1 - x0 >= z1 - z0
    n = max(2, int((max(x1 - x0, z1 - z0)) / 0.1) + 1)
    hit = 0
    for i in range(n + 1):
        t = i / n
        px, pz = (x0 + (x1 - x0) * t, (z0 + z1) / 2) if long_x else ((x0 + x1) / 2, z0 + (z1 - z0) * t)
        hit += any(b[0] <= px <= b[2] and b[1] <= pz <= b[3] for b in region)
    return hit / (n + 1)


def _door_on(anchor: dict, side: str, rect: dict, wall: str, pos: float) -> float:
    """A fração na parede `side` do vizinho onde cai a porta que o cômodo `rect` tem na parede `wall` do croqui (na `pos` dele):
    os dois lados da porta no mesmo ponto — senão a porta fica no meio dos dois e cai no móvel que o croqui encostou ao lado dela."""
    own = local_to_side(rect["heading"], wall) or OPPOSITE[side]
    axis = _door_axis(rect, own, pos)
    return offset_to_frac(anchor, side, axis - (anchor["x"] if side in ("n", "s") else anchor["z"]))


def _onto_support(ids: list[str], rooms: dict[str, dict], placed: dict[str, dict], links: list[dict], support: list[tuple],
                  keep: set[str], warnings: list[str], slide: frozenset[str] | set[str] = frozenset()) -> set[str]:
    """Antes do refino: o cômodo de cima que ficou quase todo no ar (sem pavimento embaixo) e só tem uma porta — o quarto ou o
    banheiro que dá para o corredor — passa para outra parede do vizinho onde há casa embaixo, girando com ela: a parede do
    croqui que tem a porta continua de frente para o vizinho. É o lado esquerdo/direito que o modelo erra; uma casa não tem
    um quarto inteiro em balanço. `keep`: os que não mudam de lugar (a chegada da escada, o giro medido no vídeo). → os que
    mudaram (o refino não os tira do lugar novo: a porta para o vizinho foi escolhida ali). `slide`: os de giro medido no vídeo —
    esses só deslizam ao longo da mesma parede do vizinho (o lado e o giro ficam os medidos)."""
    moved: set[str] = set()
    # os de giro medido primeiro: eles só deslizam na parede deles; os outros escolhem parede depois, no que sobrou (senão o
    # quarto sem medida toma a parede do quarto medido e este fica sem lugar com casa embaixo)
    for rid in sorted(ids, key=lambda r: r not in slide):
        if rid in keep:
            continue
        mine = [ln for ln in links if rid in (ln["a"], ln["b"])]
        if len(mine) != 1:
            continue
        ln = mine[0]
        me, other = ("a", "b") if ln["a"] == rid else ("b", "a")
        anchor_id = ln[other]
        now = _supported(placed[rid], support)
        # o de giro medido só desliza na mesma parede (não muda nada do que se mediu): vale deslizar até ficar todo sobre a casa; o
        # outro, só com um pedaço em balanço, também só desliza (o quarto que passava 1 m da casa); quase todo no ar, muda de parede
        if now >= 0.85 or anchor_id not in placed:
            continue
        anchor = placed[anchor_id]
        my_wall, my_pos = ln[f"{me}_wall"] or "entrada", ln[f"{me}_pos"] if ln[f"{me}_wall"] else 0.5
        rest = [p for k, p in placed.items() if k not in (rid, anchor_id)]
        best = None
        here = local_to_side(anchor["heading"], ln[f"{other}_wall"]) if ln[f"{other}_wall"] else None
        along = rid in slide or now >= 0.5
        if along and here is None:
            continue
        for side in ([here] if along else ("n", "l", "s", "o")):
            for f in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
                cand = _place_from(anchor, side, _door_axis(anchor, side, f), rooms[rid], my_wall, my_pos, ln["width"] or 0.8, rest)
                if cand.get("overlap") or cand.get("shrunk"):
                    continue
                score = _supported(cand, support)
                if best is None or score > best[0] + 1e-6:
                    best = (score, side, f, cand)
        if best is None or best[0] < (now + 0.15 if along else max(0.6, now + 0.3)):
            continue
        _score, side, f, cand = best
        old_wall = ln[f"{other}_wall"]
        placed[rid] = {k: cand[k] for k in ("x", "z", "w", "d", "heading")}
        ln[f"{other}_wall"], ln[f"{other}_pos"] = side_to_local(anchor["heading"], side), _door_on(anchor, side, cand, my_wall, my_pos)
        moved.add(rid)
        if side == here:
            warnings.append(f"{rooms[rid]['name']}: ficava {'quase todo' if now < 0.5 else 'em parte'} sem pavimento embaixo — deslizei ao longo da parede de "
                            f"{rooms[anchor_id]['name']}, para cima da casa; confira onde fica a porta.")
            continue
        said = f" (o croqui dizia a parede {_WALL_PT[old_wall]})" if old_wall else ""
        warnings.append(f"{rooms[rid]['name']}: ficava quase todo sem pavimento embaixo — passei para a parede {_WALL_PT[ln[f'{other}_wall']]} de "
                        f"{rooms[anchor_id]['name']}{said}, onde há casa embaixo; confira o lado da porta.")
    # o que ficou no ar porque um de giro medido ocupa o meio da parede boa: este desliza para um canto dela (continuando com casa
    # embaixo) e o outro entra no resto — o banheiro no meio da parede do corredor, o quarto ao lado dele sem lugar
    for rid in ids:
        mine = [ln for ln in links if rid in (ln["a"], ln["b"])]
        if rid in keep or rid in slide or len(mine) != 1 or _supported(placed[rid], support) >= 0.3:
            continue
        ln = mine[0]
        me, other = ("a", "b") if ln["a"] == rid else ("b", "a")
        anchor_id = ln[other]
        if anchor_id not in placed:
            continue
        anchor = placed[anchor_id]
        my_wall, my_pos = ln[f"{me}_wall"] or "entrada", ln[f"{me}_pos"] if ln[f"{me}_wall"] else 0.5
        best = None
        for sid in [k for k in ids if k in slide and k in placed]:
            s_ln = next((x for x in links if sid in (x["a"], x["b"]) and anchor_id in (x["a"], x["b"])), None)
            if s_ln is None:
                continue
            s_me, s_other = ("a", "b") if s_ln["a"] == sid else ("b", "a")
            s_side = local_to_side(anchor["heading"], s_ln[f"{s_other}_wall"]) if s_ln[f"{s_other}_wall"] else None
            if s_side is None:
                continue
            for sf in (0.1, 0.9):
                s_rest = [p for k, p in placed.items() if k not in (sid, anchor_id, rid)]
                s_cand = _place_from(anchor, s_side, _door_axis(anchor, s_side, sf), rooms[sid], s_ln[f"{s_me}_wall"] or "entrada",
                                     s_ln[f"{s_me}_pos"] if s_ln[f"{s_me}_wall"] else 0.5, s_ln["width"] or 0.8, s_rest)
                if s_cand.get("overlap") or s_cand.get("shrunk") or _supported(s_cand, support) < 0.6:
                    continue
                rest = s_rest + [s_cand]
                for side in ("n", "l", "s", "o"):
                    for f in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
                        cand = _place_from(anchor, side, _door_axis(anchor, side, f), rooms[rid], my_wall, my_pos, ln["width"] or 0.8, rest)
                        if cand.get("overlap") or cand.get("shrunk"):
                            continue
                        score = _supported(cand, support)
                        if best is None or score > best[0] + 1e-6:
                            best = (score, side, f, cand, sid, s_ln, s_side, sf, s_cand)
        if best is None or best[0] < max(0.3, _supported(placed[rid], support) + 0.3):
            continue
        score, side, f, cand, sid, s_ln, s_side, sf, s_cand = best
        s_other = "b" if s_ln["a"] == sid else "a"
        placed[sid] = {k: s_cand[k] for k in ("x", "z", "w", "d", "heading")}
        s_me = "a" if s_other == "b" else "b"
        s_ln[f"{s_other}_pos"] = _door_on(anchor, s_side, s_cand, s_ln[f"{s_me}_wall"] or "entrada", s_ln[f"{s_me}_pos"] if s_ln[f"{s_me}_wall"] else 0.5)
        old_wall = ln[f"{other}_wall"]
        placed[rid] = {k: cand[k] for k in ("x", "z", "w", "d", "heading")}
        ln[f"{other}_wall"], ln[f"{other}_pos"] = side_to_local(anchor["heading"], side), _door_on(anchor, side, cand, my_wall, my_pos)
        moved |= {rid, sid}
        said = f" (o croqui dizia a parede {_WALL_PT[old_wall]})" if old_wall else ""
        warnings.append(f"{rooms[rid]['name']}: ficava quase todo sem pavimento embaixo — passei para a parede {_WALL_PT[ln[f'{other}_wall']]} de "
                        f"{rooms[anchor_id]['name']}{said}, ao lado de {rooms[sid]['name']}, onde há casa embaixo; confira o lado da porta.")
    moved |= _doors_together(ids, rooms, placed, links, support, keep, warnings)
    return moved


def _unstick(a_id: str, b_id: str, rooms: dict[str, dict], placed: dict[str, dict], links: list[dict], support: list[tuple], fixed: set[str],
             warnings: list[str]) -> bool:
    """Dois cômodos que continuaram um por cima do outro depois de empurrar e aparar — o corredor de chegada da escada (que não sai
    do lugar) e o quarto que só podia deslizar na parede medida: antes de avisar, o que tem uma porta só (e não é o de chegada) vai
    para a parede do vizinho dele onde cabe sem pisar em ninguém — onde há mais casa embaixo, ou o mais perto de onde estava. → resolveu?"""
    for rid, other_id in ((b_id, a_id), (a_id, b_id)):
        mine = [ln for ln in links if rid in (ln["a"], ln["b"])]
        if rid in fixed or len(mine) != 1:
            continue
        ln = mine[0]
        me, other = ("a", "b") if ln["a"] == rid else ("b", "a")
        anchor_id = ln[other]
        if anchor_id not in placed:
            continue
        anchor, here = placed[anchor_id], placed[rid]
        my_wall, my_pos = ln[f"{me}_wall"] or "entrada", ln[f"{me}_pos"] if ln[f"{me}_wall"] else 0.5
        rest = [p for k, p in placed.items() if k not in (rid, anchor_id)]
        best = None
        for side in ("n", "l", "s", "o"):
            for f in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
                cand = _place_from(anchor, side, _door_axis(anchor, side, f), rooms[rid], my_wall, my_pos, ln["width"] or 0.8, rest)
                if cand.get("overlap") or cand.get("shrunk"):
                    continue
                score = (round(_supported(cand, support), 2) if support else 0.0, -math.hypot(cand["x"] - here["x"], cand["z"] - here["z"]))
                if best is None or score > best[0]:
                    best = (score, side, cand)
        if best is None or (support and best[0][0] < 0.5):
            continue
        _score, side, cand = best
        placed[rid] = {k: cand[k] for k in ("x", "z", "w", "d", "heading")}
        ln[f"{other}_wall"], ln[f"{other}_pos"] = side_to_local(anchor["heading"], side), _door_on(anchor, side, cand, my_wall, my_pos)
        warnings.append(f"{rooms[rid]['name']}: ficava em cima de {rooms[other_id]['name']} — passei para a parede {_WALL_PT[ln[f'{other}_wall']]} de "
                        f"{rooms[anchor_id]['name']}, onde cabe; confira o lado da porta.")
        return True
    return False


TOGETHER = 1.3       # duas portas do mesmo cômodo a menos disto no croqui dele estão "juntas" (o banheiro e o quarto no canto do corredor)
TOGETHER_FAR = 2.2   # e, encaixadas a mais disto uma da outra, o encaixe as separou


def _door_point(rect: dict, side: str, pos: float) -> tuple[float, float]:
    px, pz = wall_point(rect, side, frac_to_offset(rect, side, pos))
    return rect["x"] + px, rect["z"] + pz


def _doors_together(ids: list[str], rooms: dict[str, dict], placed: dict[str, dict], links: list[dict], support: list[tuple],
                    keep: set[str], warnings: list[str]) -> set[str]:
    """As portas que o croqui de um cômodo põe juntas (a do quarto "no canto, junto à porta do banheiro") e que o encaixe separou —
    o corredor de chegada cresceu para cobrir o vão da escada e a parede onde o quarto dava ficou depois do vão, fora da casa. O
    quarto vai para a parede do corredor onde fica a porta do vizinho, ao lado dela, sem girar (a janela e os móveis dele continuam
    nas paredes de verdade; muda só a parede da porta); o vizinho desliza até o canto se for preciso. Só quando fica com mais casa
    embaixo. → os que mudaram."""
    moved: set[str] = set()
    single = {rid: [ln for ln in links if rid in (ln["a"], ln["b"])] for rid in ids}
    for anchor_id in ids:
        if anchor_id not in placed or anchor_id not in rooms:
            continue
        W0, D0 = rooms[anchor_id].get("said") or (rooms[anchor_id]["W"], rooms[anchor_id]["D"])
        box = {"x": 0.0, "z": 0.0, "w": W0, "d": D0}
        said: dict[str, tuple[float, float]] = {}
        for ln in links:
            if anchor_id in (ln["a"], ln["b"]) and (ln.get("said") or {}).get(anchor_id):
                other = ln["b"] if ln["a"] == anchor_id else ln["a"]
                if other in placed and len(single.get(other, [])) == 1 and other not in keep:
                    wall, pos = ln["said"][anchor_id]
                    said[other] = _door_point(box, local_to_side("n", wall), pos)
        for rid in sorted(said):
            partners = [o for o in said if o != rid and math.dist(said[o], said[rid]) <= TOGETHER]
            if not partners or rid in moved:
                continue
            ln = single[rid][0]
            me, other = ("a", "b") if ln["a"] == rid else ("b", "a")
            anchor = placed[anchor_id]

            def door_of(room_id: str, link: dict) -> tuple[str, float, tuple[float, float]] | None:
                key = "a" if link["a"] == anchor_id else "b"
                if not link[f"{key}_wall"]:
                    return None
                side = local_to_side(anchor["heading"], link[f"{key}_wall"])
                return side, link[f"{key}_pos"], _door_point(anchor, side, link[f"{key}_pos"])

            mine = door_of(rid, ln)
            now = _supported(placed[rid], support)
            near = [p for p in partners if (d := door_of(p, single[p][0])) and mine and math.dist(d[2], mine[2]) <= TOGETHER_FAR]
            if mine is None or (near and now >= 0.6):
                continue
            best = None
            for pid in partners:
                p_ln = single[pid][0]
                p_door = door_of(pid, p_ln)
                if p_door is None:
                    continue
                p_side = p_door[0]
                p_me = "a" if p_ln["a"] == pid else "b"
                p_wall, p_pos = p_ln[f"{p_me}_wall"] or "entrada", p_ln[f"{p_me}_pos"] if p_ln[f"{p_me}_wall"] else 0.5
                others = [q for k, q in placed.items() if k not in (rid, pid, anchor_id)]
                for pf in (None, 0.1, 0.9):  # o vizinho onde está, ou num canto da parede dele
                    if pf is None:
                        p_rect = placed[pid]
                    else:
                        p_rect = _place_from(anchor, p_side, _door_axis(anchor, p_side, pf), rooms[pid], p_wall, p_pos, p_ln["width"] or 0.8, others)
                        if p_rect.get("overlap") or p_rect.get("shrunk") or _supported(p_rect, support) < 0.6:
                            continue
                    p_axis = _door_axis(anchor, p_side, pf) if pf is not None else (p_door[2][0] if p_side in ("n", "s") else p_door[2][1])
                    r = placed[rid]
                    along_x = p_side in ("n", "s")
                    length = r["w"] if along_x else r["d"]
                    a_lo, a_hi = (anchor["x"], anchor["x"] + anchor["w"]) if along_x else (anchor["z"], anchor["z"] + anchor["d"])
                    width = ln["width"] or 0.8
                    for k in range(0, 61):  # o quarto encostado na mesma parede, sem girar, deslizando de 10 em 10 cm
                        start = a_lo - length + 0.1 * k
                        if start > a_hi:
                            break
                        cand = dict(r)
                        if along_x:
                            cand["x"] = start
                            cand["z"] = anchor["z"] - r["d"] if p_side == "n" else anchor["z"] + anchor["d"]
                        else:
                            cand["z"] = start
                            cand["x"] = anchor["x"] - r["w"] if p_side == "o" else anchor["x"] + anchor["w"]
                        lo, hi = max(a_lo, start), min(a_hi, start + length)
                        if hi - lo < width + 0.3 or _total_overlap(cand, others + [p_rect]) > 1e-3:
                            continue
                        # a porta o mais perto da do vizinho que o trecho em comum deixa (sem as duas folhas se baterem)
                        gap = (p_ln["width"] or 0.8) / 2 + width / 2 + 0.25
                        c_lo, c_hi = lo + width / 2 + 0.06, hi - width / 2 - 0.06
                        spots = [min(max(c, c_lo), c_hi) for c in (p_axis - gap, p_axis + gap)]
                        spots = [c for c in spots if gap - 1e-6 <= abs(c - p_axis) <= TOGETHER_FAR]
                        if not spots:
                            continue
                        axis = min(spots, key=lambda c: abs(c - p_axis))
                        score = _supported(cand, support) - 0.05 * abs(axis - p_axis)
                        if best is None or score > best[0] + 1e-6:
                            best = (score, cand, axis, p_side, pid, p_rect, pf)
            if best is None or best[0] < max(0.5, now + 0.2):
                continue
            score, cand, axis, p_side, pid, p_rect, pf = best
            placed[rid] = {k: cand[k] for k in ("x", "z", "w", "d", "heading")}
            ln[f"{other}_wall"] = side_to_local(anchor["heading"], p_side)
            ln[f"{other}_pos"] = offset_to_frac(anchor, p_side, axis - (anchor["x"] if p_side in ("n", "s") else anchor["z"]))
            own = OPPOSITE[p_side]
            ln[f"{me}_wall"] = side_to_local(cand["heading"], own)
            ln[f"{me}_pos"] = offset_to_frac(cand, own, axis - (cand["x"] if own in ("n", "s") else cand["z"]))
            if pf is not None:
                p_ln = single[pid][0]
                p_me, p_other = ("a", "b") if p_ln["a"] == pid else ("b", "a")
                placed[pid] = {k: p_rect[k] for k in ("x", "z", "w", "d", "heading")}
                p_ln[f"{p_other}_pos"] = _door_on(anchor, p_side, p_rect, p_ln[f"{p_me}_wall"] or "entrada", p_ln[f"{p_me}_pos"] if p_ln[f"{p_me}_wall"] else 0.5)
                moved.add(pid)
            moved.add(rid)
            warnings.append(f"{rooms[rid]['name']}: o croqui de {rooms[anchor_id]['name']} põe a porta dele junto à de {rooms[pid]['name']} — pus os "
                            f"dois lado a lado, na parede {_WALL_PT[ln[f'{other}_wall']]}, onde há casa embaixo; confira.")
    return moved


def _trim_landing(rid: str, rect: dict, lay: dict, links: list[dict], outside: list[dict], support: list[tuple]) -> bool:
    """Depois de `_onto_support`: a passagem que `_landing` deixou ao lado do vão da escada para uma porta que mudou de parede (o
    banheiro que foi para o outro lado) fica sem serventia — e, sem casa embaixo, é um pedaço de piso em balanço. Sai: a parede
    volta para a caixa da escada (com WELL_GAP). → mudou?"""
    sides = set()
    for ln in links:
        for key in ("a", "b"):
            if ln[key] == rid and ln[f"{key}_wall"]:
                sides.add(local_to_side(rect["heading"], ln[f"{key}_wall"]))
    sides |= {local_to_side(rect["heading"], h["wall"]) for h in outside if h["room"] == rid and h["kind"] != "janela"}
    bx0, bz0, bx1, bz1 = lay["box"]
    changed = False
    for side in ("n", "s", "l", "o"):
        if side == lay["exit"]:
            continue  # o patamar à frente da chegada fica sempre
        x0, z0, x1, z1 = _rect_box(rect)
        cut = {"o": bx0 - WELL_GAP, "l": bx1 + WELL_GAP, "n": bz0 - WELL_GAP, "s": bz1 + WELL_GAP}[side]
        strip = {"o": (x0, z0, cut, z1), "l": (cut, z0, x1, z1), "n": (x0, z0, x1, cut), "s": (x0, cut, x1, z1)}[side]
        if side in sides or strip[2] - strip[0] < 0.3 or strip[3] - strip[1] < 0.3:
            continue
        if _supported({"x": strip[0], "z": strip[1], "w": strip[2] - strip[0], "d": strip[3] - strip[1]}, support) > 0.5:
            continue
        if side == "o":
            rect["x"], rect["w"] = cut, x1 - cut
        elif side == "l":
            rect["w"] = cut - x0
        elif side == "n":
            rect["z"], rect["d"] = cut, z1 - cut
        else:
            rect["d"] = cut - z0
        changed = True
    return changed


def _fill_over(ids: list[str], rooms: dict[str, dict], placed: dict[str, dict], region: list[tuple], warnings: list[str], name: str) -> None:
    """Depois do encaixe: os cômodos fechados de cima crescem, juntos e na proporção do tamanho de cada um, até cobrir o pavimento
    de baixo (`region`: os cômodos fechados dele) — o modelo mede por imagens soltas e erra para menos, e a casa de dois andares
    tem o de cima sobre o de baixo. Cada lado anda enquanto a faixa nova cai sobre o de baixo e não pisa em ninguém: as portas
    (paredes em comum) ficam, o vão da escada fica dentro do cômodo dele. O corredor cresce primeiro, e só no comprido (até
    CIRC + 0,4 de largura); nenhum passa de 1,6 vez a medida do croqui — o que o modelo mediu com confiança, 1,2; o banheiro e os
    pequenos, 1,1 (num banheiro estreito o box encosta nas duas paredes: esticado 40%, ele não é mais o da casa). O que não
    fechar fica com aviso, em vez de inflar quartos e banheiros."""
    grow = [rid for rid in ids if _covered(rooms[rid]) and rooms[rid]["type"] != "escada"]
    if not grow:
        return
    before = {rid: (placed[rid]["w"], placed[rid]["d"]) for rid in grow}
    caps = {}
    for rid in grow:
        room, p = rooms[rid], placed[rid]
        w0, d0 = _dims(room, p["heading"])
        k = 1.1 if room["type"] in _SMALL_ROOMS else 1.2 if float(room.get("confidence") or 0.0) >= 0.8 else 1.6
        cw, cd = max(p["w"], w0 * k), max(p["d"], d0 * k)
        if room["type"] in _CIRCULATION:  # o corredor fica corredor: a largura não passa disso
            if p["w"] <= p["d"]:
                cw = max(p["w"], CIRC + 0.4)
            else:
                cd = max(p["d"], CIRC + 0.4)
        caps[rid] = (cw, cd)
    active = [rid for rid in grow if rooms[rid]["type"] in _CIRCULATION] or grow  # os corredores primeiro, depois todos
    for _ in range(800):
        moved = False
        for rid in active:
            p = placed[rid]
            rest = [placed[k] for k in ids if k != rid]
            for side in ("n", "s", "l", "o"):
                along_x = side in ("l", "o")
                size, cap = ("w", caps[rid][0]) if along_x else ("d", caps[rid][1])
                step = min(max(0.02, FILL_RATE * p[size]), cap - p[size])
                if step < 0.005:
                    continue
                x0, z0, x1, z1 = _rect_box(p)
                strip = {"o": (x0 - step, z0, x0, z1), "l": (x1, z0, x1 + step, z1), "n": (x0, z0 - step, x1, z0), "s": (x0, z1, x1, z1 + step)}[side]
                trial = {"x": strip[0] if side == "o" else x0, "z": strip[1] if side == "n" else z0, "w": p["w"] + (step if along_x else 0.0),
                         "d": p["d"] + (0.0 if along_x else step)}
                # (a faixa pode passar um pouco do de baixo no comprido: o cômodo que já sobra uns centímetros para um lado ainda
                # cresce para o outro; para fora do de baixo, a faixa inteira fica fora e ele para)
                if _inside(strip, region) < 0.6 or any(min(strip[2], o["x"] + o["w"]) - max(strip[0], o["x"]) > 0.005 and
                                                     min(strip[3], o["z"] + o["d"]) - max(strip[1], o["z"]) > 0.005 for o in rest):
                    continue
                p.update(trial)
                moved = True
        if not moved:
            if active is grow:
                break
            active = grow  # (os corredores já foram até onde dava: agora todos)
    # a fresta que sobrou entre dois cômodos (um parou no limite dele, o outro esbarrou num terceiro) com casa embaixo: um corredor
    # de 60 cm entre o banheiro e o quarto não existe — os dois vão até o meio, ou o que pode vai até o outro
    for i, a_id in enumerate(grow):
        for b_id in grow[i + 1:]:
            a, b = placed[a_id], placed[b_id]
            for axis, size, cross, csize in (("x", "w", "z", "d"), ("z", "d", "x", "w")):
                lo, hi = max(a[cross], b[cross]), min(a[cross] + a[csize], b[cross] + b[csize])
                first, second = (a, b) if a[axis] <= b[axis] else (b, a)
                g0, g1 = first[axis] + first[size], second[axis]
                if hi - lo < 0.4 or not 0.005 < g1 - g0 <= 1.0:
                    continue
                gap = (g0, lo, g1, hi) if axis == "x" else (lo, g0, hi, g1)
                rest = [placed[k] for k in ids if placed[k] is not first and placed[k] is not second]
                if _inside(gap, region) < 0.6 or any(min(gap[2], o["x"] + o["w"]) - max(gap[0], o["x"]) > 0.005 and
                                                     min(gap[3], o["z"] + o["d"]) - max(gap[1], o["z"]) > 0.005 for o in rest):
                    continue
                for cut in ((g0 + g1) / 2, g1, g0):  # até o meio; ou o de antes vai até o outro; ou o de depois vem até ele
                    t1 = {**first, size: cut - first[axis]}
                    t2 = {**second, axis: cut, size: second[axis] + second[size] - cut}
                    if _total_overlap(t1, rest) <= 1e-3 and _total_overlap(t2, rest) <= 1e-3:
                        first.update(t1)
                        second.update(t2)
                        break
    grown = [rid for rid in grow if placed[rid]["w"] * placed[rid]["d"] > before[rid][0] * before[rid][1] * 1.03 + 0.1]
    a0 = sum(before[r][0] * before[r][1] for r in grow)
    a1 = sum(placed[r]["w"] * placed[r]["d"] for r in grow)
    if grown:
        grown.sort(key=lambda r: -(placed[r]["w"] * placed[r]["d"] - before[r][0] * before[r][1]))
        # (no máximo três no aviso: o painel corta o aviso comprido no meio)
        each = "; ".join(f"{rooms[r]['name']} {before[r][0]:.1f} × {before[r][1]:.1f} → {placed[r]['w']:.1f} × {placed[r]['d']:.1f} m" for r in grown[:3])
        more = f" e mais {len(grown) - 3}" if len(grown) > 3 else ""
        warnings.append(clip(f"{name}: estiquei os cômodos para cobrir o pavimento de baixo ({a0:.0f} → {a1:.0f} m²): {each}{more}. Confira as medidas.", 240))
    below = sum((b[2] - b[0] - 2 * SUPPORT_PAD) * (b[3] - b[1] - 2 * SUPPORT_PAD) for b in region)
    if below > 0 and a1 < 0.8 * below:
        warnings.append(f"{name}: os cômodos de cima cobrem {a1:.0f} dos {below:.0f} m² do pavimento de baixo — não estiquei mais que as medidas "
                        "do croqui permitem; confira as medidas ou se falta um cômodo.")


# ----------------------------------------------------------------------------- aberturas e móveis
# ----------------------------------------------------------------------------- refino: a casa inteira de uma vez
# pesos = 1 / (erro esperado) de cada tipo de fato: paredes que se encostam (3 cm), porta no mesmo ponto das duas paredes (~30 cm: a
# posição ao longo da parede é o que o modelo estima pior), medida do cômodo (~12%), chute inicial (quase nada), paredes vizinhas que
# viram a mesma linha e cômodos que se pisam (começam em ~15 cm e apertam enquanto não forem cumpridos)
W_ADJ, W_ALIGN, W_SIZE, W_KEEP, W_SNAP, W_SEP, W_PULL = 30.0, 3.5, 8.0, 0.05, 6.0, 6.0, 1.2
SNAP = 0.5  # bordas de cômodos a menos disso viram a mesma linha


def _between(a: dict, b: dict, side: str, others: list[dict]) -> bool:
    """Há algum cômodo na fresta entre `a` e `b` (b do lado `side` de a)?"""
    if side in ("l", "o"):
        lo, hi = (a["x"] + a["w"], b["x"]) if side == "l" else (b["x"] + b["w"], a["x"])
        c0, c1 = max(a["z"], b["z"]), min(a["z"] + a["d"], b["z"] + b["d"])
        return any(min(hi, o["x"] + o["w"]) - max(lo, o["x"]) > 0.1 and min(c1, o["z"] + o["d"]) - max(c0, o["z"]) > 0.1 for o in others)
    lo, hi = (a["z"] + a["d"], b["z"]) if side == "s" else (b["z"] + b["d"], a["z"])
    c0, c1 = max(a["x"], b["x"]), min(a["x"] + a["w"], b["x"] + b["w"])
    return any(min(hi, o["z"] + o["d"]) - max(lo, o["z"]) > 0.1 and min(c1, o["x"] + o["w"]) - max(c0, o["x"]) > 0.1 for o in others)


def _link_sides(ln: dict, placed: dict[str, dict]) -> tuple[str, float, str, float] | None:
    """(lado de A, fração em A, lado de B, fração em B) na planta — None se as paredes ditas não ficam de frente uma para a outra."""
    a, b = placed[ln["a"]], placed[ln["b"]]
    side_a = local_to_side(a["heading"], ln["a_wall"]) if ln.get("a_wall") else None
    side_b = local_to_side(b["heading"], ln["b_wall"]) if ln.get("b_wall") else None
    if side_a is None and side_b is None:
        return None
    side_a = side_a or OPPOSITE[side_b]
    side_b = side_b or OPPOSITE[side_a]
    if side_b != OPPOSITE[side_a]:
        return None
    return side_a, ln["a_pos"], side_b, ln["b_pos"]


def _refine_level(ids: list[str], rooms: dict[str, dict], placed: dict[str, dict], links: list[dict], fixed: set[str],
                  pinned: frozenset[str] | set[str] = frozenset(), traj: dict | None = None) -> None:
    """Ajusta posições E medidas de todos os cômodos do pavimento de uma vez, por mínimos quadrados. `pinned`: o cômodo onde a
    escada chega — lugar e medidas presos (a escada não sai do lugar); os outros se ajustam a ele. `traj` (`_trajectory`): onde a
    câmera estava ao entrar em cada cômodo entra como mais um fato, fraco (a escala do caminho é grosseira), pesado pela confiança.

    O encaixe guloso (um cômodo por vez, a partir da entrada) acumula o erro das medidas que o modelo estimou: no fim de um
    corredor, 10% de erro em cada cômodo já tira o último do lugar e a porta do ciclo não fecha. Aqui cada fato do croqui vira
    uma equação linear nas incógnitas (x, z, largura, profundidade) de cada cômodo — "B encosta na parede leste de A", "a porta
    cai no mesmo ponto das duas paredes", "a sala tem uns 4 m" — e a solução reparte o erro entre todos. Em seguida, bordas
    quase alinhadas viram a mesma linha (paredes retas, cômodos encostados) e cômodos que se pisam são separados; repete até
    assentar. As portas de ciclo que contradizem o resto (resíduo grande) são soltas — viram aviso na hora de abrir as passagens.
    """
    n = len(ids)
    if n < 2:
        return
    idx = {rid: 4 * k for k, rid in enumerate(ids)}
    X, Z, W, D = 0, 1, 2, 3
    init = {rid: dict(placed[rid]) for rid in ids}

    def edges(rid: str) -> dict[str, tuple[dict[int, float], float]]:
        k, p = idx[rid], placed[rid]
        return {"o": ({k + X: 1.0}, p["x"]), "l": ({k + X: 1.0, k + W: 1.0}, p["x"] + p["w"]),
                "n": ({k + Z: 1.0}, p["z"]), "s": ({k + Z: 1.0, k + D: 1.0}, p["z"] + p["d"])}

    def diff(c1: dict[int, float], c2: dict[int, float]) -> dict[int, float]:
        out = dict(c1)
        for k, v in c2.items():
            out[k] = out.get(k, 0.0) - v
        return out

    def link_rows(ln: dict) -> list[tuple[dict[int, float], float, float]]:
        side_a, fa, side_b, fb = _link_sides(ln, placed)
        ka, kb = idx[ln["a"]], idx[ln["b"]]
        ca = fa if side_a in ("n", "l") else 1.0 - fa
        cb = fb if side_b in ("n", "l") else 1.0 - fb
        ea, eb = edges(ln["a"]), edges(ln["b"])
        adj = diff(ea[side_a][0], eb[side_b][0])  # a parede de A e a de B são a mesma linha
        if side_a in ("l", "o"):  # a porta no eixo Z: z + c·d dos dois lados
            ali = diff({ka + Z: 1.0, ka + D: ca}, {kb + Z: 1.0, kb + D: cb})
        else:
            ali = diff({ka + X: 1.0, ka + W: ca}, {kb + X: 1.0, kb + W: cb})
        scale = 1.0 if ln.get("tree") else 0.6
        return [(adj, 0.0, W_ADJ * scale), (ali, 0.0, W_ALIGN * scale * (0.12 if ln.get("one_sided") else 1.0))]

    def residual(ln: dict) -> float:
        total = 0.0
        for coef, rhs, _wt in link_rows(ln):
            total += abs(sum(v * vec[k] for k, v in coef.items()) - rhs)
        return total

    def solve(rows: list[tuple[dict[int, float], float, float]]) -> "np.ndarray":
        a = np.zeros((len(rows), 4 * n))
        b = np.zeros(len(rows))
        for r, (coef, rhs, wt) in enumerate(rows):
            for c, v in coef.items():
                a[r, c] = v * wt
            b[r] = rhs * wt
        try:
            return np.linalg.lstsq(a, b, rcond=None)[0]
        except np.linalg.LinAlgError:  # ("SVD did not converge" numa matriz boa: raro, mas derrubava a análise inteira)
            return np.linalg.pinv(a.T @ a + 1e-9 * np.eye(a.shape[1])) @ (a.T @ b)

    firm: dict[tuple[str, int], float] = {}  # (cômodo, medida) → quantas vezes mais a medida estimada pesa

    def entry(rid: str) -> tuple[dict[int, float], dict[int, float]]:
        """O ponto por onde se entra no cômodo (na parede da entrada, onde fica a porta de quem veio), como (x, z) nas incógnitas."""
        k, p = idx[rid], init[rid]
        side = OPPOSITE[p["heading"]]
        frac = 0.5
        came = rooms[rid].get("from")
        for ln in links:
            if {ln["a"], ln["b"]} == {rid, came}:
                wall, pos = (ln["a_wall"], ln["a_pos"]) if ln["a"] == rid else (ln["b_wall"], ln["b_pos"])
                if wall == "entrada":
                    frac = pos
                break
        c = frac if side in ("n", "l") else 1.0 - frac
        if side in ("n", "s"):
            return {k + X: 1.0, k + W: c}, ({k + Z: 1.0} if side == "n" else {k + Z: 1.0, k + D: 1.0})
        return ({k + X: 1.0} if side == "o" else {k + X: 1.0, k + W: 1.0}), {k + Z: 1.0, k + D: c}

    def traj_rows() -> list[tuple[dict[int, float], float, float]]:
        """A posição de entrada medida: a diferença entre a de cada cômodo e a do mais confiável, na escala do caminho — ajustada
        ao próprio encaixe (a escala dita é um chute: a velocidade típica de quem anda filmando), dentro de metade a dobro dela."""
        # (só no trecho contínuo do primeiro cômodo: a posição é a soma dos passos, e depois de um escorregão do rumo ela vem girada)
        pts = {rid: v for rid, v in ((traj or {}).get("rooms") or {}).items()
               if rid in idx and v.get("at") and v["conf"] > 0.05 and v.get("seg", 0) == (traj or {}).get("seg0", 0)}
        if len(pts) < 2:
            return []
        ref = max(pts, key=lambda r: (pts[r]["conf"], r in pinned))
        now = np.zeros(4 * n)  # o encaixe guloso, de onde sai a escala
        for r in ids:
            now[idx[r]:idx[r] + 4] = (init[r]["x"], init[r]["z"], init[r]["w"], init[r]["d"])

        def val(coef: dict[int, float]) -> float:
            return sum(v * now[c] for c, v in coef.items())

        e_ref = entry(ref)
        num_, den = 0.0, 0.0
        for rid, v in pts.items():
            if rid == ref:
                continue
            ex, ez = entry(rid)
            ax, az = v["at"][0] - pts[ref]["at"][0], v["at"][1] - pts[ref]["at"][1]
            num_ += (val(ex) - val(e_ref[0])) * ax + (val(ez) - val(e_ref[1])) * az
            den += ax * ax + az * az
        if den < 0.5:
            return []
        said = (traj or {}).get("scale")
        s = num_ / den
        s = min(2.0, max(0.5, s)) if said else s  # (a entrada já vem em metros: a escala só corrige o chute de velocidade)
        if s <= 0.05:
            return []  # o caminho medido não bate nem de longe com o encaixe (espelhado): não ajuda
        rows = []
        for rid, v in pts.items():
            if rid == ref:
                continue
            ex, ez = entry(rid)
            mx, mz = s * (v["at"][0] - pts[ref]["at"][0]), s * (v["at"][1] - pts[ref]["at"][1])
            gx, gz = val(ex) - val(e_ref[0]), val(ez) - val(e_ref[1])
            if math.hypot(mx - gx, mz - gz) > max(1.0, 0.25 * math.hypot(gx, gz)):
                # a posição medida contradiz o croqui (a câmera parada filmando, a deriva sem correção, a escala chutada): ela só
                # afina o encaixe, não o desmancha — senão o cômodo encolhe para o ponto medido (a sala de 4,9 m virando 4,3)
                continue
            wt = W_TRAJ * min(v["conf"], pts[ref]["conf"])
            rows += [(diff(ex, e_ref[0]), mx, wt), (diff(ez, e_ref[1]), mz, wt)]
        return rows

    trajectory_rows = traj_rows()
    floor: dict[tuple[str, int], tuple[dict[int, float], float, float]] = {}  # medida que ficou menor que o conteúdo pede: presa nele

    def base_rows() -> list[tuple[dict[int, float], float, float]]:
        rows = list(trajectory_rows) + list(floor.values())
        for rid in ids:
            k, p0 = idx[rid], init[rid]
            w0, d0 = _dims(rooms[rid], p0["heading"])
            rows += [({k + W: 1.0 / w0}, 1.0, W_SIZE * firm.get((rid, W), 1.0)), ({k + D: 1.0 / d0}, 1.0, W_SIZE * firm.get((rid, D), 1.0))]
            keep = 100.0 if rid in fixed else W_KEEP
            rows += [({k + X: 1.0}, p0["x"], keep), ({k + Z: 1.0}, p0["z"], keep)]
            if rid in pinned:
                rows += [({k + X: 1.0}, p0["x"], 1000.0), ({k + Z: 1.0}, p0["z"], 1000.0), ({k + W: 1.0}, p0["w"], 1000.0), ({k + D: 1.0}, p0["d"], 1000.0)]
        return rows

    def extra_rows(linked: set[frozenset]) -> dict[tuple, tuple[dict[int, float], float, float]]:
        rows: dict[tuple, tuple[dict[int, float], float, float]] = {}
        for i, a_id in enumerate(ids):
            for b_id in ids[i + 1:]:
                a, b = placed[a_id], placed[b_id]
                ea, eb = edges(a_id), edges(b_id)
                ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])  # quanto os intervalos se cobrem em cada eixo (negativo = fresta)
                oz = min(a["z"] + a["d"], b["z"] + b["d"]) - max(a["z"], b["z"])
                if ox > SNAP and oz > SNAP and frozenset((a_id, b_id)) not in linked:  # pisam um no outro: encosta pelo eixo de menor invasão
                    if ox <= oz:
                        s1, s2 = ("l", "o") if a["x"] + a["w"] / 2 <= b["x"] + b["w"] / 2 else ("o", "l")
                    else:
                        s1, s2 = ("s", "n") if a["z"] + a["d"] / 2 <= b["z"] + b["d"] / 2 else ("n", "s")
                    rows[(a_id, s1, b_id, s2)] = (diff(ea[s1][0], eb[s2][0]), 0.0, W_SEP)
                    continue
                # paredes de frente uma para a outra com uma fresta (ou invasão) pequena são a mesma parede: nenhum cômodo cabe ali.
                # Fresta média (até ~2 m, menor que os dois cômodos) sem ninguém no meio: casas são compactas — um puxão leve, que
                # quem resolve é a medida mal estimada de quem segura os dois (o corredor comprido demais, a sala larga demais)
                for s1, s2, span in (("l", "o", oz), ("o", "l", oz), ("s", "n", ox), ("n", "s", ox)):
                    gap = eb[s2][1] - ea[s1][1] if s1 in ("l", "s") else ea[s1][1] - eb[s2][1]
                    if abs(gap) < SNAP and span > 0.3:
                        rows[(a_id, s1, b_id, s2)] = (diff(ea[s1][0], eb[s2][0]), 0.0, W_SNAP)
                    elif SNAP <= gap <= min(2.0, 0.6 * min(a["w"], a["d"], b["w"], b["d"]) + 0.6) and span > 0.5 and not _between(a, b, s1, [placed[r] for r in ids if r not in (a_id, b_id)]):
                        rows[(a_id, s1, b_id, s2)] = (diff(ea[s1][0], eb[s2][0]), 0.0, W_PULL)
        return rows

    active = [ln for ln in links if ln["a"] in idx and ln["b"] in idx and ln["a"] != ln["b"] and _link_sides(ln, placed) is not None]
    extra: dict[tuple, tuple[dict[int, float], float, float]] = {}
    vec = np.zeros(4 * n)
    for _round in range(20):
        rows = base_rows() + [row for ln in active for row in link_rows(ln)] + list(extra.values())
        vec = solve(rows)
        squeezed = False
        for rid in ids:
            k = idx[rid]
            placed[rid].update({"x": float(vec[k + X]), "z": float(vec[k + Z]), "w": max(0.8, float(vec[k + W])), "d": max(0.8, float(vec[k + D]))})
            if rid in pinned:
                placed[rid].update({key: init[rid][key] for key in ("x", "z", "w", "d")})
            w0, d0 = _dims(rooms[rid], init[rid]["heading"])
            least = rooms[rid].get("min") or (0.0, 0.0)
            least = least if init[rid]["heading"] in ("n", "s") else (least[1], least[0])
            for dim, est, low in ((W, w0, least[0]), (D, d0, least[1])):
                if not 0.6 <= float(vec[k + dim]) / est <= 1.6 and firm.get((rid, dim), 1.0) < 30.0:
                    firm[(rid, dim)] = firm.get((rid, dim), 1.0) * 3.0
                    squeezed = True
                if float(vec[k + dim]) < low - 0.03 and (rid, dim) not in floor and rid not in pinned:
                    floor[(rid, dim)] = ({k + dim: 1.0}, low, 30.0)  # a cama e a passagem cabem: quem cede é o vizinho
                    squeezed = True
        if squeezed:
            continue
        loose = [ln for ln in active if not ln.get("tree")]
        if loose:
            worst = max(loose, key=residual)
            if residual(worst) > 0.9:  # esta porta contradiz o resto da casa: solta e resolve de novo
                active.remove(worst)
                continue
        # as relações descobertas ficam (se sumissem quando satisfeitas, a solução seguinte desfaria o conserto e o laço oscilaria) e
        # cada par de cômodos guarda UMA só — dois retângulos se separam por um eixo; uma segunda relação esmagaria um deles
        pairs = {(k[0], k[2]) for k in extra}
        fresh = {key: row for key, row in extra_rows({frozenset((ln["a"], ln["b"])) for ln in active}).items() if (key[0], key[2]) not in pairs}
        tightened = False
        for key, (coef, rhs, wt) in list(extra.items()):  # relação ainda descumprida: aperta (quem cede são as medidas, que custam menos)
            if wt >= W_SNAP and abs(sum(v * vec[k] for k, v in coef.items()) - rhs) > 0.12 and wt < 60.0:
                extra[key] = (coef, rhs, wt * 2.5)
                tightened = True
        for key, row in fresh.items():
            if (key[0], key[2]) not in {(k[0], k[2]) for k in extra}:
                extra[key] = row
        if not fresh and not tightened:
            break
    _align_edges(ids, placed, pinned=pinned)


def _align_edges(ids: list[str], placed: dict[str, dict], tol: float = 0.15, pinned: frozenset[str] | set[str] = frozenset()) -> None:
    """Acabamento: bordas que ficaram a poucos centímetros uma da outra (no mesmo eixo) passam a ser exatamente a mesma linha —
    paredes retas de ponta a ponta e cômodos que se encostam sem degrau. A borda de um cômodo `pinned` não se move: as outras
    vão até ela."""
    for pos, size in (("x", "w"), ("z", "d")):
        marks = sorted([(placed[r][pos], r, 0) for r in ids] + [(placed[r][pos] + placed[r][size], r, 1) for r in ids])
        groups: list[list[tuple[float, str, int]]] = []
        for m in marks:
            if groups and m[0] - groups[-1][0][0] <= tol:
                groups[-1].append(m)
            else:
                groups.append([m])
        target: dict[tuple[str, int], float] = {}
        for g in groups:
            held = [m[0] for m in g if m[1] in pinned]
            mean = sum(held) / len(held) if held else sum(m[0] for m in g) / len(g)
            for _v, rid, end in g:
                target[(rid, end)] = mean
        for rid in ids:
            lo, hi = target[(rid, 0)], target[(rid, 1)]
            if hi - lo >= 0.8:
                placed[rid][pos], placed[rid][size] = lo, hi - lo


def _fit_openings(room_ops: list[dict], length: float) -> list[dict]:
    """Arruma as aberturas de UMA parede: cada uma dentro do seu trecho permitido (`_lo`..`_hi`, em metros ao longo da parede — uma
    porta entre dois cômodos só pode ficar onde os dois se encostam) e sem pisar na vizinha. Mexe em `room_ops` e devolve as que
    não couberam (parede curta demais para tudo): as janelas saem antes das portas."""
    margin, gap = 0.06, 0.1
    dropped: list[dict] = []
    for op in room_ops:
        op["_lo"], op["_hi"] = max(0.0, op.get("_lo", 0.0)), min(length, op.get("_hi", length))
    while room_ops:
        for op in room_ops:
            op["width"] = max(0.3, min(op["width"], op["_hi"] - op["_lo"] - 2 * margin))
        room_ops.sort(key=lambda o: o["offset"])
        cursor = -1e9
        for op in room_ops:  # da esquerda para a direita: cada uma empurra a seguinte
            op["offset"] = max(op["offset"], op["_lo"] + margin + op["width"] / 2, cursor + op["width"] / 2)
            cursor = op["offset"] + op["width"] / 2 + gap
        cursor = 1e9
        for op in reversed(room_ops):  # e de volta, para nada passar do fim
            op["offset"] = min(op["offset"], op["_hi"] - margin - op["width"] / 2, cursor - op["width"] / 2)
            cursor = op["offset"] - op["width"] / 2 - gap
        bad = []
        end = -1e9
        for op in room_ops:
            lo, hi = op["offset"] - op["width"] / 2, op["offset"] + op["width"] / 2
            if lo < op["_lo"] + margin - 0.02 or hi > op["_hi"] - margin + 0.02 or lo < end - 0.02 or op["_hi"] - op["_lo"] < 0.45:
                bad.append(op)
            end = max(end, hi)
        if not bad:
            break
        victim = min(bad, key=lambda o: (o["kind"] != "janela", o["width"]))
        room_ops.remove(victim)
        dropped.append(victim)
    return dropped


def _doors_off_wells(openings: list[dict], rooms: dict[str, dict], wells: dict[str, tuple[float, float, float, float]],
                     skip: set[str] | frozenset[str] = frozenset()) -> None:
    """A porta do cômodo onde a escada chega não abre para dentro do vão: numa parede que o vão quase encosta (sem PASSAGE de
    piso entre os dois), o trecho na frente dele sai do trecho em que a porta pode ficar — ela vai para o lado do vão (o patamar
    ou a passagem que `_landing` deixou). `wells`: cômodo → a caixa da escada que chega nele, na planta. `skip`: os poços
    fechados — o vão por onde a escada desemboca é justamente ali."""
    for op in openings:
        if op["kind"] == "janela" or op["room"] in skip or op.get("to") in skip:
            continue
        owner = rooms[op["room"]]
        for rid in (op["room"], op.get("to")):
            if rid not in wells:
                continue
            room, (bx0, bz0, bx1, bz1) = rooms[rid], wells[rid]
            side = op["wall"] if rid == op["room"] else OPPOSITE[op["wall"]]
            gap = {"n": bz0 - room["z"], "s": room["z"] + room["d"] - bz1, "o": bx0 - room["x"], "l": room["x"] + room["w"] - bx1}[side]
            if gap >= PASSAGE + WALL_T:
                continue
            along_x = op["wall"] in ("n", "s")
            origin = owner["x"] if along_x else owner["z"]
            f0, f1 = (bx0 if along_x else bz0) - origin - 0.05, (bx1 if along_x else bz1) - origin + 0.05
            lo, hi = op.get("_lo", 0.0), op.get("_hi", wall_len(owner, op["wall"]))
            pieces = [p for p in ((lo, min(hi, f0)), (max(lo, f1), hi)) if p[1] - p[0] >= min(op["width"], 0.8) + 0.12]
            if pieces:
                op["_lo"], op["_hi"] = min(pieces, key=lambda p: 0.0 if p[0] <= op["offset"] <= p[1] else min(abs(op["offset"] - p[0]), abs(op["offset"] - p[1])))


def _merge_through(openings: list[dict]) -> None:
    """A passagem que vai por baixo do lance (`_through`) e a da própria escada, na mesma parede para a mesma caixa, viram um vão
    só, do pé da escada até o caminho: as duas na parede curta não cabem lado a lado e, separadas, uma sairia."""
    for op in [o for o in openings if o.pop("_through", False)]:
        mate = next((o for o in openings if o is not op and o["room"] == op["room"] and o["wall"] == op["wall"] and o.get("to") == op.get("to")
                     and o["kind"] != "janela"), None)
        if mate is None:
            continue
        lo = max(min(op["offset"] - op["width"] / 2, mate["offset"] - mate["width"] / 2), op.get("_lo", 0.0) + 0.06)
        hi = min(max(op["offset"] + op["width"] / 2, mate["offset"] + mate["width"] / 2), op.get("_hi", 1e9) - 0.06)
        mate.update(kind="vao", offset=(lo + hi) / 2, width=hi - lo)
        openings.remove(op)


def _merge_windows(openings: list[dict], rooms: dict[str, dict]) -> None:
    """A janela que os dois cômodos de uma parede descreveram (a da sala "voltada para a varanda" e a da varanda que mostra a sala)
    é uma só: duas no mesmo lugar dos dois lados da parede tomavam a parede inteira, e a porta ao lado delas ficava sem lugar.
    Fica a do cômodo coberto (a outra é a vista de fora) ou, entre iguais, a mais larga."""
    wins = [op for op in openings if op["kind"] == "janela"]
    gone: set[int] = set()
    for i, a in enumerate(wins):
        for b in wins[i + 1:]:
            if id(a) in gone or id(b) in gone or a["room"] == b["room"] or b["wall"] != OPPOSITE[a["wall"]]:
                continue
            ra, rb = rooms[a["room"]], rooms[b["room"]]
            if ra["level"] != rb["level"] or _shared(ra, a["wall"], rb) is None:
                continue
            ca = (ra["x"] if a["wall"] in ("n", "s") else ra["z"]) + a["offset"]  # o centro de cada uma no eixo da parede
            cb = (rb["x"] if b["wall"] in ("n", "s") else rb["z"]) + b["offset"]
            lo, hi = max(ca - a["width"] / 2, cb - b["width"] / 2), min(ca + a["width"] / 2, cb + b["width"] / 2)
            sa, sb = num(a.get("sill"), -1.0), num(b.get("sill"), -1.0)  # (no mesmo lugar, mas uma alta e outra baixa: são duas)
            if hi - lo < 0.5 * min(a["width"], b["width"]) or (sa >= 0 and sb >= 0 and abs(sa - sb) > 0.4):
                continue
            keep_a = (_covered(ra), a["width"]) >= (_covered(rb), b["width"])
            gone.add(id(b) if keep_a else id(a))
    openings[:] = [op for op in openings if id(op) not in gone]


def _exterior_span(room: dict, side: str, others: list[dict], want: float, width: float) -> tuple[float, float] | None:
    """O trecho da parede que dá para FORA (não encosta em outro cômodo) mais perto de `want` em que uma janela dessa largura cabe."""
    length = wall_len(room, side)
    origin = room["x"] if side in ("n", "s") else room["z"]
    spans = [(0.0, length)]
    for other in others:
        seg = _shared(room, side, other)
        if seg is None:
            continue
        lo, hi = seg[0] - origin, seg[1] - origin
        spans = [piece for a0, b0 in spans for piece in ((a0, min(b0, lo)), (max(a0, hi), b0)) if piece[1] - piece[0] > 0.05]
    fits = [sp for sp in spans if sp[1] - sp[0] >= min(width, 0.5) + 0.12]
    if not fits:
        return None
    return min(fits, key=lambda sp: 0.0 if sp[0] <= want <= sp[1] else min(abs(want - sp[0]), abs(want - sp[1])))


def _nearest_exit(room: dict, side: str, offset: float, width: float, around: list[dict]) -> tuple[str, float, tuple[float, float]] | None:
    """Para uma porta para fora dita numa parede que dá inteira para outro cômodo: o ponto de fora mais perto dela nas outras
    paredes do cômodo → (parede, offset, trecho de fora). None se nenhuma parede dá para fora."""
    px, pz = wall_point(room, side, offset)
    best = None
    for other in ("n", "l", "s", "o"):
        if other == side:
            continue
        along = px if other in ("n", "s") else pz
        span = _exterior_span(room, other, around, along, width)
        if span is None:
            continue
        half = min(width, span[1] - span[0]) / 2
        at = min(max(along, span[0] + half), span[1] - half)
        qx, qz = wall_point(room, other, at)
        cost = math.hypot(qx - px, qz - pz)
        if best is None or cost < best[0]:
            best = (cost, other, at, span)
    return None if best is None else (best[1], best[2], best[3])


def _stair_height(given: Any, rise: float | None) -> float | None:
    """A altura de uma escada: até o piso do pavimento de cima (`rise`), que é o que ela vence — o modelo só chuta (1,15 m;
    2,1 m; 2,9 m na mesma casa). Uma altura dita menor que 40% do andar é um pedaço dela ("o começo da escada", visto de outro
    cômodo): fica a dita. None = sem pavimento acima, vale o que o modelo disse."""
    if not rise or rise <= 0:
        return None
    said = num(given, 0.0, 0.0, 8.0) if given not in (None, "") else 0.0
    return said if 0.0 < said < STAIR_PIECE * rise else round(rise, 3)


def _item_from(raw: dict, room: dict, used: set[str], rise: float | None = None) -> dict | None:
    """Um móvel do croqui. `rise`: do piso deste pavimento ao do de cima (a altura de uma escada aqui), se houver um acima."""
    # a descrição inteira chega ao móvel: o que não cabe no rótulo segue nos detalhes, cortado entre frases (a forma e o lado
    # para onde a escada vira, que o desenho lê nesse texto, não podem ser partidos ao meio)
    label, rest = split_text(raw.get("descricao") or raw.get("nome") or raw.get("label"), LABEL_MAX)
    key = resolve_type(raw.get("tipo") or label)
    kind = CATALOG[key]
    w = num(raw.get("largura"), kind.w, 0.03, 14.0)
    d = num(raw.get("profundidade"), kind.d, 0.01, 14.0)
    h = num(raw.get("altura"), kind.h, 0.01, 8.0)
    if key == "escada":
        h = _stair_height(raw.get("altura"), rise) or h

    def fit(rot: float) -> tuple[float, float]:
        """As medidas que cabem no cômodo com o móvel virado assim: de lado (90° ou 270°), a largura dele corre pela profundidade
        do cômodo — a passadeira de 3 m cabe ao comprido num corredor de 1,10 m."""
        across, along = (room["w"], room["d"]) if round(rot / 90.0) % 2 == 0 else (room["d"], room["w"])
        return min(w, across - 0.14), min(d, along - 0.14)

    wall_local = _wall(raw.get("parede"), "centro" if kind.mount in ("teto",) or key in ("tapete", "mesa_centro", "mesa_jantar", "mesa_redonda") else "fundo")
    item: dict = {"id": unique_id(slug(raw.get("id") or key, key), used), "raw_id": raw.get("id"), "type": key, "label": label or kind.label,
                  "room": room["id"], "w": w, "d": d, "h": h, "color": raw.get("cor"), "color2": raw.get("cor2") or raw.get("cor_secundaria"),
                  "material": raw.get("material"), "seats": raw.get("lugares"),
                  "details": clip(" ".join(t for t in (rest, text(raw.get("detalhes") or raw.get("obs"), 2000)) if t), DETAILS_MAX),
                  "on_raw": raw.get("sobre"), "wall": None, "_said_wall": _wall(raw.get("parede"), "") in ("entrada", "fundo", "esquerda", "direita")}
    if raw.get("altura_do_chao") is not None:
        # o topo fica abaixo do teto: o enfeite que o modelo viu a 3,8 m no vão de dois andares da escada não fura a laje da
        # caixa, que agora tem o pé-direito do pavimento
        item["y"] = num(raw.get("altura_do_chao"), kind.y, 0.0, max(0.0, room["h"] - h))
    facing = _wall(raw.get("voltado_para"), "") if raw.get("voltado_para") else ""
    if wall_local == "centro":
        fx = _frac(raw.get("posicao_x", raw.get("posicao")), 0.5)
        fy = _frac(raw.get("posicao_y"), 0.5)
        item["x"], item["z"] = local_to_point(room, fx, fy)
        item["rot"] = facing_rot(local_to_side(room["heading"], facing)) if facing in ("entrada", "fundo", "esquerda", "direita") else facing_rot(local_to_side(room["heading"], "entrada"))
        if kind.mount == "teto":
            item["rot"] = 0.0
    else:
        side = local_to_side(room["heading"], wall_local)
        w, d = fit(inward_rot(side))
        gap = num(raw.get("afastamento"), 0.0, 0.0, max(0.0, (wall_len(room, "l" if side in ("n", "s") else "n")) - d - 0.2))
        offset = frac_to_offset(room, side, _wall_frac(wall_local, _frac(raw.get("posicao"))))
        item["x"], item["z"] = wall_point(room, side, offset, WALL_T + gap + d / 2.0)
        item["rot"] = inward_rot(side)
        item["wall"] = side if gap < 0.15 else None
        if facing in ("entrada", "fundo", "esquerda", "direita") and facing != wall_local and kind.mount == "piso" and gap >= 0.15:
            item["rot"] = facing_rot(local_to_side(room["heading"], facing))
    if raw.get("_rot") is not None:  # a escada virada na montagem para chegar lá em cima como o vídeo mostra (`_turn_stair`)
        item["rot"] = float(raw["_rot"])
    item["w"], item["d"] = fit(item["rot"])
    return item


def _clamp_item(item: dict, room: dict) -> None:
    hx, hz = footprint(item)
    hx, hz = min(hx, room["w"] / 2 - 0.02), min(hz, room["d"] / 2 - 0.02)
    item["x"] = min(max(item["x"], hx + WALL_T), room["w"] - hx - WALL_T)
    item["z"] = min(max(item["z"], hz + WALL_T), room["d"] - hz - WALL_T)


def _door_zones(room: dict, openings: list[tuple[dict, str, float]]) -> list[tuple[float, float, float, float, str, bool]]:
    """A faixa livre na frente de cada porta, vão ou portão do cômodo (`openings`: (abertura, parede do cômodo, offset nela)):
    a largura dela e DOOR_DEPTH para dentro → (x0, z0, x1, z1, parede, dá passagem a carro)."""
    out = []
    for op, side, off in openings:
        if op["kind"] == "janela":
            continue
        cx, cz = wall_point(room, side, off, DOOR_DEPTH / 2)
        half_w, half_d = float(op["width"]) / 2 + 0.05, DOOR_DEPTH / 2
        rect = (cx - half_w, cz - half_d, cx + half_w, cz + half_d) if side in ("n", "s") else (cx - half_d, cz - half_w, cx + half_d, cz + half_w)
        out.append((*rect, side, op["kind"] in ("portao", "vao") and float(op["width"]) >= WIDE))
    return out


def _embedded_in(it: dict, solid: list[dict]) -> dict | None:
    """O balcão em que `it` está embutido — o forno sob o cooktop, a lava-louças sob o tampo: quase toda a pegada dele cai na do
    balcão e ele fica abaixo do tampo. Embutido não se desencaixa do balcão (empurrado para o lado, ia parar na porta): vai junto."""
    hx, hz = footprint(it)
    top = float(it.get("y") or 0.0) + float(it["h"])
    for host in solid:
        if host is it or host["type"] not in _COUNTERS or host["w"] * host["d"] <= it["w"] * it["d"]:
            continue
        bx, bz = footprint(host)
        ox = min(it["x"] + hx, host["x"] + bx) - max(it["x"] - hx, host["x"] - bx)
        oz = min(it["z"] + hz, host["z"] + bz) - max(it["z"] - hz, host["z"] - bz)
        if ox > 0 and oz > 0 and ox * oz >= 0.6 * 4 * hx * hz and top <= float(host.get("y") or 0.0) + float(host["h"]) + 0.05:
            return host
    return None


def _cut(it: dict, zone: tuple) -> tuple[float, float]:
    """Quanto o móvel invade a faixa (x, z): os dois positivos é invasão."""
    hx, hz = footprint(it)
    return min(it["x"] + hx, zone[2]) - max(it["x"] - hx, zone[0]), min(it["z"] + hz, zone[3]) - max(it["z"] - hz, zone[1])


def _escape(it: dict, room: dict, zones: list[tuple], can_x: bool, can_z: bool) -> None:
    """Tira o móvel das faixas `zones` pelo caminho mais curto que livra todas — ou pelo que menos deixa dentro: cada lado de cada
    faixa, nos eixos em que ele pode andar (o encostado na parede só corre ao longo dela), sem sair do cômodo. Empurrar faixa por
    faixa deixava o móvel indo e vindo entre duas (o patamar empurra para um lado, o vão da escada para o outro)."""
    hx, hz = footprint(it)
    x0, z0 = it["x"], it["z"]
    xs = {x0} | ({q[0] - hx for q in zones} | {q[2] + hx for q in zones} if can_x else set())
    zs = {z0} | ({q[1] - hz for q in zones} | {q[3] + hz for q in zones} if can_z else set())
    best = None
    for x in sorted(xs):
        for z in sorted(zs):
            it["x"], it["z"] = x, z
            _clamp_item(it, room)
            left = sum(a * b for a, b in (_cut(it, q) for q in zones) if a > 0.02 and b > 0.02)
            cost = (round(left, 4), round(abs(it["x"] - x0) + abs(it["z"] - z0), 4))
            if best is None or cost < best[0]:
                best = (cost, it["x"], it["z"])
    it["x"], it["z"] = best[1], best[2]


def _narrow(zone: tuple, items: list[dict]) -> bool:
    """A porta (a faixa `zone` de `_door_zones`) fica sem passagem com o que entra nela (`items`: os móveis sólidos do cômodo):
    o maior trecho livre da largura dela é menor que 0,7 m (ou que a largura menos 10 cm, na porta estreita) — cada um entrando
    pouco, de um lado e do outro, ou a vassoura no meio."""
    if len(zone) < 6 or zone[4] is None:
        return False
    along_x = zone[4] in ("n", "s")
    a0, a1 = ((zone[0], zone[2]) if along_x else (zone[1], zone[3]))
    a0, a1 = a0 + 0.05, a1 - 0.05  # a faixa tem 5 cm de folga em cada ponta da porta
    cuts = []
    for it in items:  # (o baixo não barra; o carro parado no portão é dele — a garagem e a vaga são para ele)
        if it["h"] <= LOW or it["type"] in ("carro", "moto"):
            continue
        ox, oz = _cut(it, zone)
        if ox > 0.02 and oz > 0.02:
            hx, hz = footprint(it)
            cuts.append((it["x"] - hx, it["x"] + hx) if along_x else (it["z"] - hz, it["z"] + hz))
    free, at = 0.0, a0
    for lo, hi in sorted(cuts):
        free, at = max(free, lo - at), max(at, hi)
    return max(free, a1 - at) < min(0.7, a1 - a0 - 0.1)


def _clash(a: dict, b: dict) -> tuple[float, float] | None:
    """Quanto dois móveis sólidos se pisam (x, z), ou None quando não se pisam: separados no chão, um acima do outro (o vaso no
    peitoril, por cima do balcão) ou as duas pernas de uma bancada em L, que dividem o canto."""
    ahx, ahz = footprint(a)
    bhx, bhz = footprint(b)
    ox = min(a["x"] + ahx, b["x"] + bhx) - max(a["x"] - ahx, b["x"] - bhx)
    oz = min(a["z"] + ahz, b["z"] + bhz) - max(a["z"] - ahz, b["z"] - bhz)
    if ox <= 0.02 or oz <= 0.02:
        return None
    ay, by = float(a.get("y") or 0.0), float(b.get("y") or 0.0)
    if ay >= by + float(b["h"]) - 0.01 or by >= ay + float(a["h"]) - 0.01:
        return None
    if a["type"] in _COUNTERS and b["type"] in _COUNTERS and a.get("wall") and b.get("wall") and (a["wall"] in ("n", "s")) != (b["wall"] in ("n", "s")):
        ns, lo = (a, b) if a["wall"] in ("n", "s") else (b, a)
        if ox <= lo["d"] + 0.05 and oz <= ns["d"] + 0.05:  # só o quadrado do canto
            return None
    return ox, oz


def _blocks(it: dict, zone: tuple) -> bool:
    """O móvel tapa a faixa: na frente de uma porta, cobrindo pelo menos um quarto da largura dela (a quina da estante que entra
    uns centímetros não tapa); no vão ou no patamar de uma escada, qualquer pedaço."""
    ox, oz = _cut(it, zone)
    if ox <= 0.02 or oz <= 0.02:
        return False
    if len(zone) < 6 or zone[4] is None:
        return True
    along, width = (ox, zone[2] - zone[0]) if zone[4] in ("n", "s") else (oz, zone[3] - zone[1])
    return along >= 0.25 * (width - 0.1)


def _pack_wall(row: list[dict], room: dict, side: str, zones: list[tuple], fixed: list[dict]) -> bool:
    """Arruma de novo uma parede cheia (`row`: os móveis encostados nela): cada um no trecho livre entre as faixas `zones` (a
    frente das portas) onde estava, na mesma ordem e sem pisar no vizinho; se o trecho não comporta todos, os de tamanho que
    varia (balcão, armário, mureta — não a geladeira) encolhem ao longo da parede até SHRINK; e se nem assim, o da ponta passa
    para o trecho vizinho. `fixed` (a escada) também ocupa a parede. Sem jeito, nada muda. Devolve se coube."""
    along_x = side in ("n", "s")
    pos, length = ("x", room["w"]) if along_x else ("z", room["d"])
    cross = "z" if along_x else "x"

    def half(it: dict) -> float:
        return footprint(it)[0 if along_x else 1]

    def band(it: dict) -> tuple[float, float]:
        h = footprint(it)[1 if along_x else 0]
        return it[cross] - h, it[cross] + h

    def least(group: list[dict]) -> float:
        """O menor comprimento de parede que o grupo ocupa, com o que dá para encolher já encolhido."""
        return sum(2 * half(o) * (1.0 if o["type"] in _RIGID else SHRINK) for o in group) + 0.01 * max(0, len(group) - 1)

    lo_b, hi_b = min(band(it)[0] for it in row), max(band(it)[1] for it in row)
    blocked = []
    for z in zones:  # só a faixa que entra de verdade na dos móveis (a folga de 5 cm nas pontas da porta não conta)
        z_lo, z_hi = (z[1], z[3]) if along_x else (z[0], z[2])
        if z_lo < hi_b - 0.06 and z_hi > lo_b + 0.06:
            blocked.append((z[0], z[2]) if along_x else (z[1], z[3]))
    for it in fixed:
        b = band(it)
        if b[0] < hi_b - 0.02 and b[1] > lo_b + 0.02:
            blocked.append((it[pos] - half(it), it[pos] + half(it)))
    free = [(WALL_T, length - WALL_T)]
    for a0, a1 in sorted(blocked):
        free = [piece for s0, s1 in free for piece in ((s0, min(s1, a0)), (max(s0, a1), s1)) if piece[1] - piece[0] > 0.05]
    if not free:
        return False
    saved = [(it, it["x"], it["z"], it["w"]) for it in row]
    groups: list[list[dict]] = [[] for _ in free]
    for it in sorted(row, key=lambda o: o[pos]):  # o trecho onde ele está, ou o mais perto
        k = min(range(len(free)), key=lambda i: 0.0 if free[i][0] <= it[pos] <= free[i][1] else min(abs(it[pos] - free[i][0]), abs(it[pos] - free[i][1])))
        groups[k].append(it)
    for i in range(len(free) - 1):  # o que não cabe nem encolhido passa para o trecho vizinho, se lá couber
        while groups[i] and least(groups[i]) > free[i][1] - free[i][0] and least(groups[i + 1] + groups[i][-1:]) <= free[i + 1][1] - free[i + 1][0]:
            groups[i + 1].insert(0, groups[i].pop())
        while groups[i + 1] and least(groups[i + 1]) > free[i + 1][1] - free[i + 1][0] and least(groups[i] + groups[i + 1][:1]) <= free[i][1] - free[i][0]:
            groups[i].append(groups[i + 1].pop(0))
    if any(least(g) > s1 - s0 + 1e-6 for (s0, s1), g in zip(free, groups) if g):
        return False
    for (s0, s1), group in zip(free, groups):
        if not group:
            continue
        rigid = sum(2 * half(o) for o in group if o["type"] in _RIGID)
        soft = sum(2 * half(o) for o in group if o["type"] not in _RIGID)
        room_left = s1 - s0 - 0.01 * (len(group) - 1) - rigid
        k = min(1.0, room_left / soft) if soft > 0 else 1.0
        for it in group:
            if k < 1.0 and it["type"] not in _RIGID:
                it["w"] = round(it["w"] * k - 5e-4, 3)  # (para baixo: o arredondamento não devolve o que faltou)
        cursor = s0
        for it in group:  # da ponta para a outra, cada um empurra o seguinte; e de volta, para nada passar do fim
            it[pos] = max(it[pos], cursor + half(it))
            cursor = it[pos] + half(it) + 0.01
        cursor = s1
        for it in reversed(group):
            it[pos] = min(it[pos], cursor - half(it))
            cursor = it[pos] - half(it) - 0.01
    if any(o[pos] - half(o) < s0 - 1e-6 for (s0, _s1), g in zip(free, groups) for o in g[:1]):
        for it, x, z, w in saved:
            it["x"], it["z"], it["w"] = x, z, w
        return False
    return True


def _relax_items(items: list[dict], room: dict, doors: list[tuple], wells: list[tuple] | tuple = (), keep: set[int] | frozenset[int] = frozenset()) -> None:
    """Tira os móveis de cima uns dos outros e da frente das portas. Quem está encostado numa parede só corre ao longo dela.
    `keep` (o id() dos móveis que o croqui devolveu como estavam na planta): esses não cedem quando dois se pisam — cede o novo
    ou o mudado; da frente de porta e do vão de escada eles saem como os outros. O croqui devolvido igual não mexe em nada.

    `doors`: a faixa na frente de cada porta, vão ou portão (`_door_zones`; quatro números também servem). Ali não fica móvel que
    barre a passagem — o baixo (tapete, bandeja) pode. O carro numa vaga curta demais para livrar as duas pontas fica na
    passagem larga atrás dele (a entrada por onde veio), nunca no portão da frente nem numa porta de pedestre. `wells`:
    (x0, z0, x1, z1, é o vão?) — o vão e o patamar de uma escada que chega neste cômodo: no vão não fica nada (nem o tapete),
    no patamar nada que barre. A escada é da casa e não sai do lugar: os outros saem da frente dela. O forno embutido sob o
    tampo vai junto com o balcão (`_embedded_in`). Uma parede cheia demais para a porta ficar livre é arrumada de novo
    (`_pack_wall`)."""
    zones = [tuple(z) if len(z) > 4 else (*z, None, False) for z in doors]
    floor = [it for it in items if CATALOG[it["type"]].mount == "piso" and not it.get("on_raw")]
    for it in items:  # todos para dentro do cômodo: o quadro e o toalheiro perto do canto também não atravessam a parede do lado
        _clamp_item(it, room)
    every = [it for it in floor if CATALOG[it["type"]].solid]
    inside: dict[int, tuple[dict, dict, float, float]] = {}
    for it in every:
        host = _embedded_in(it, every)
        if host is not None:
            inside[id(it)] = (it, host, it["x"] - host["x"], it["z"] - host["z"])
    solid = [it for it in every if id(it) not in inside]
    still = {id(it) for it in solid if it["type"] == "escada"}

    def keep_out(it: dict) -> list[tuple]:
        """As faixas que este móvel deixa livres."""
        out = [w for w in wells if w[4]] if id(it) not in still else []
        if not CATALOG[it["type"]].solid or it["h"] <= LOW or id(it) in still or id(it) in inside:
            return out
        out += [w for w in wells if not w[4]]
        skip = None
        q = round(float(it.get("rot") or 0.0) / 90.0)
        if it["type"] == "carro" and abs(float(it.get("rot") or 0.0) - 90.0 * q) < 1.0:
            front = {0: "s", 1: "l", 2: "n", 3: "o"}[q % 4]
            ns = front in ("n", "s")
            span = room["d"] if ns else room["w"]
            lane = (it["x"] - footprint(it)[0], it["x"] + footprint(it)[0]) if ns else (it["z"] - footprint(it)[1], it["z"] + footprint(it)[1])
            ahead = any(z[4] == front and min(lane[1], z[2] if ns else z[3]) - max(lane[0], z[0] if ns else z[1]) > 0.02 for z in zones)
            if ahead and 2 * footprint(it)[1 if ns else 0] + 2 * DOOR_DEPTH + 2 * WALL_T > span:
                skip = OPPOSITE[front]  # a vaga não livra as duas pontas: a passagem larga de trás fica com ele
        return out + [z for z in zones if not (skip and z[4] == skip and z[5])]

    limits = {id(it): keep_out(it) for it in floor}

    def slide_axes(it: dict) -> tuple[bool, bool]:
        if id(it) in still:
            return False, False
        if it.get("wall") in ("n", "s"):
            return True, False
        if it.get("wall") in ("l", "o"):
            return False, True
        return True, True

    def settle(rounds: int, frozen: set[int]) -> None:
        for _ in range(rounds):
            moved = False
            narrow = {z for z in zones if _narrow(z, solid)}
            for it in floor:  # frente das portas livre (e o vão da escada que chega aqui)
                # só o que tapa (`_blocks`, a mesma conta da conferência) ou entra na porta que ficou sem passagem (`_narrow`: a
                # vassoura no meio dela, ou um pouco de cada lado): a quina que entra uns centímetros num vão largo fica — empurrada,
                # ela brigava com o vizinho a cada volta e o resultado dependia de onde as voltas paravam
                if id(it) in frozen or id(it) in inside or not any(_blocks(it, q) or (q in narrow and min(_cut(it, q)) > 0.02) for q in limits[id(it)]):
                    continue
                can_x, can_z = slide_axes(it)
                q = round(float(it.get("rot") or 0.0) / 90.0)
                if it["type"] == "carro" and abs(float(it.get("rot") or 0.0) - 90.0 * q) < 1.0:
                    # o carro recua ou avança na vaga dele, encostado ou não (no vai e volta pelo croqui ele volta "encostado" na
                    # parede de trás); de lado, só para livrar porta de pedestre
                    along_z = q % 2 == 0
                    _escape(it, room, limits[id(it)], not along_z, along_z)
                    if any(_blocks(it, z) for z in limits[id(it)] if len(z) > 5 and not z[5]):
                        _escape(it, room, limits[id(it)], True, True)
                elif can_x or can_z:
                    _escape(it, room, limits[id(it)], can_x, can_z)
                moved = True
            for i, a in enumerate(solid):
                for b in solid[i + 1:]:
                    clash = _clash(a, b)
                    if clash is None:
                        continue
                    ox, oz = clash
                    # o menor cede; se ele não pode andar nesse eixo, cede o outro
                    small, big = (a, b) if a["w"] * a["d"] <= b["w"] * b["d"] else (b, a)
                    for mover, other in ((small, big), (big, small)):
                        if id(mover) in frozen or id(mover) in keep:
                            continue
                        can_x, can_z = slide_axes(mover)
                        if can_x and (ox <= oz or not can_z):
                            mover["x"] += (ox + 0.02) * (1 if mover["x"] >= other["x"] else -1)
                        elif can_z:
                            mover["z"] += (oz + 0.02) * (1 if mover["z"] >= other["z"] else -1)
                        else:
                            continue
                        _clamp_item(mover, room)
                        moved = True
                        break
            if not moved:
                break

    settle(60, set())
    # parede cheia demais para a porta ficar livre (o balcão comprido do lado da porta), ou para os móveis dela caberem sem um
    # entrar no outro (o que o modelo mediu passa do comprimento da parede): arrumada de novo, e o resto se acomoda
    packed: set[int] = set()
    narrow = {z for z in zones if _narrow(z, solid)}
    for side in ("n", "s", "l", "o"):
        row = [it for it in solid if it.get("wall") == side and id(it) not in still and it["h"] > LOW]
        if any(_blocks(it, z) or (z in narrow and min(_cut(it, z)) > 0.02) for it in row for z in limits[id(it)]) or any(
                _clash(a, b) and not (id(a) in keep and id(b) in keep) for i, a in enumerate(row) for b in row[i + 1:]):
            _pack_wall(row, room, side, [z for it in row for z in limits[id(it)]], [it for it in solid if id(it) in still])
            packed |= {id(it) for it in row}
    if packed:
        settle(30, packed)
    for it, host, dx, dz in inside.values():  # o embutido volta para dentro do balcão
        it["x"], it["z"] = host["x"] + dx, host["z"] + dz
        _clamp_item(it, room)


def _stack_items(items: list[dict]) -> None:
    """`sobre`: o objeto vai para cima do móvel de apoio (mesma posição; vários no mesmo apoio se espalham na largura)."""
    by_raw = {str(it.get("raw_id")): it for it in items if it.get("raw_id")}
    by_id = {it["id"]: it for it in items}
    groups: dict[str, list[dict]] = {}
    for it in items:
        ref = it.pop("on_raw", None)
        base = by_raw.get(str(ref)) or by_id.get(str(ref)) if ref else None
        if base is None and ref:  # "sobre a bancada": procura pelo tipo/nome no mesmo cômodo
            key, said = resolve_type(str(ref), ""), norm_key(str(ref))
            # (um "sobre" sem letra nenhuma, "?!", não pode casar com o primeiro móvel que aparecer)
            base = next((o for o in items if o is not it and (o["type"] == key or (said and said in norm_key(o["label"])))), None)
        if base is not None and base is not it:
            it["on"] = base["id"]
            groups.setdefault(base["id"], []).append(it)
        elif ref:
            it["_lost_on"] = True  # disse sobre o quê, mas não se acha: não vai parar no tampo que estiver por perto (`_ground_loose`)
            it["_said_on"] = True  # (e não é de parede: `_hold_up`)
    for base_id, riders in groups.items():
        base = by_id[base_id]
        rot = math.radians(base["rot"])
        ux, uz = math.cos(rot), -math.sin(rot)  # eixo da largura do apoio, já girado
        n = len(riders)
        for i, it in enumerate(riders):
            t = 0.0 if n == 1 else (i / (n - 1) - 0.5) * max(0.0, base["w"] - it["w"] - 0.1)
            it["x"], it["z"] = base["x"] + ux * t, base["z"] + uz * t
            it["rot"] = base["rot"]
            # em cima do tampo: um apoio de piso suspenso (o rack com `altura_do_chao`) também conta a altura em que ele está
            it["y"] = base.get("y", 0.0 if CATALOG[base["type"]].mount == "piso" else CATALOG[base["type"]].y) + base["h"]
            it["wall"] = None


_RAILING = ("guarda corpo", "corrimao", "grade", "balaustrada", "parapeito")
_STAIRWAY = ("escada", "lance", "degrau", "recorte", "vao", "subir", "sobe", "subida")


def _stair_railings(items: list[dict], room: dict, wells: list[tuple], warnings: list[str]) -> list[dict]:
    """O guarda-corpo da escada que o modelo listou à parte — o painel alto em cima da caixa da escada, no cômodo dela, ou o que o
    texto diz ser da escada ("acompanha a borda do recorte da escada") em volta do vão dela, no de cima: o desenho da escada e o
    do vão já trazem o deles, e o listado ficava atravessando os degraus ou no patamar de quem chega. Sai, com aviso. O corrimão
    baixo preso na parede fica (o desenho não faz corrimão do lado da parede), e o guarda-corpo da varanda também."""
    areas = []
    for it in items:
        if it["type"] == "escada" and not it.get("on_raw"):
            hx, hz = footprint(it)
            areas.append((it["x"] - hx, it["z"] - hz, it["x"] + hx, it["z"] + hz, False))
    areas += [(w[0] - 0.3, w[1] - 0.3, w[2] + 0.3, w[3] + 0.3, True) for w in wells if w[4]]
    if not areas:
        return items
    out = []
    for it in items:
        said = norm_key(f"{it['label']} {it.get('details') or ''}")
        # (o corrimão fino, preso na parede da escada, também sai: no desenho ele é uma barra reta na altura dita, que fica enterrada
        # nos degraus de cima e solta no ar sobre os de baixo — a escada sobe e ele não acompanha)
        if it["type"] in ("objeto", "mureta") and (float(it["h"]) > LOW or "corrimao" in said) and any(w in said for w in _RAILING):
            hx, hz = footprint(it)
            near = [q for q in areas if not q[4] or any(w in said for w in _STAIRWAY)]
            if any(a * b >= 0.5 * 4 * hx * hz for a, b in (_cut(it, q) for q in near) if a > 0 and b > 0):
                warnings.append(f"{room['name']}: o guarda-corpo {_quote(it['label'])} é o da escada, que já vem desenhado com ela — saiu da lista de móveis.")
                continue
        out.append(it)
    return out


def _fence_railings(items: list[dict], room: dict, facade: dict[str, list[tuple[float, float]]], warnings: list[str]) -> list[dict]:
    """A varanda lá em cima ganha o cercado de grade (house.js) nos lados que dão para fora: o guarda-corpo que o modelo listou como
    móvel, encostado num desses lados, ficava em pé meio metro para dentro, ao lado da grade — dois guarda-corpos. Sai, com aviso.
    (O que fica junto da fachada, ou solto no meio do piso, fica.)"""
    if room.get("fence") != "grade" or _covered(room):
        return items
    out = []
    for it in items:
        said = norm_key(f"{it['label']} {it.get('details') or ''}")
        side = it.get("wall")
        if it["type"] in ("objeto", "mureta") and side and any(w in said for w in _RAILING) and not facade.get(side):
            warnings.append(f"{room['name']}: o guarda-corpo {_quote(it['label'])} é o da beira da varanda, que já vem desenhado — saiu da lista de móveis.")
            continue
        out.append(it)
    return out


_ON_FLOOR = ("no chao", "no piso", "ao chao")
_ON_WALL = ("fixad", "pendurad", "suporte de parede", "presa na parede", "preso na parede", "presa a parede", "preso a parede",
            "montad", "parafusad", "na parede acima", "alto da parede")


_SUPPORTS = frozenset(("rack", "aparador", "mesa_centro", "mesa_lateral", "mesa_jantar", "mesa_redonda", "mesa_externa", "bancada", "ilha", "comoda",
                        "criado_mudo", "escrivaninha", "penteadeira", "armario_baixo", "freezer", "bau", "pia_banheiro", "pia_cozinha"))  # tampos


def _ground_loose(items: list[dict]) -> None:
    """Um objeto de pôr em cima de outro (a TV, o micro-ondas: montagem 'sobre') que ficou sem apoio — o croqui não disse sobre o
    quê, ou o apoio não existe — não flutua na altura do catálogo: fica no tampo que está embaixo dele (o micro-ondas "no canto
    da bancada", posto na parede dela), senão vai ao chão, ou fica na parede se o texto disser que é de parede ("fixada na
    parede"). "Encostado na parede" e "no chão" são no chão. Altura dita pelo modelo fica."""
    for it in items:
        lost = it.pop("_lost_on", False)
        if CATALOG[it["type"]].mount != "sobre" or it.get("on") or "y" in it:
            continue
        said = norm_key(f"{it['label']} {it.get('details') or ''}")
        floor = any(w in said for w in _ON_FLOOR)
        wall = not floor and any(w in said for w in _ON_WALL)
        host = None if floor or wall or lost else next(
            (o for o in items if o is not it and o["type"] in _SUPPORTS and not o.get("on") and CATALOG[o["type"]].mount == "piso"
             and abs(it["x"] - o["x"]) <= footprint(o)[0] and abs(it["z"] - o["z"]) <= footprint(o)[1]), None)
        if host is not None:
            it["on"], it["y"] = host["id"], float(host.get("y") or 0.0) + _rest_top(host)
        else:
            it["y"] = CATALOG[it["type"]].y if wall else 0.0


_WALL_SAID = _ON_WALL + ("na parede", "da parede", "suspens", "parede")  # o texto diz que é de parede (e não "encostado na parede")
# o que é de chão no catálogo mas pode estar preso na parede, no alto, quando o croqui diz a parede e a altura (a caixa de cartas, a
# arandela, o chuveiro, o nicho e a rede do gato, o vaso no peitoril); a cama, a geladeira, o sofá a 2 m do chão não: vão ao chão
_HANGS = frozenset(("objeto", "planta", "pet", "rack", "estante", "armario", "armario_baixo", "bancada", "pia_banheiro", "criado_mudo",
                    "escrivaninha", "caixa_som", "cesto", "caixas", "prateleiras_aco", "aparador", "ventilador", "luminaria_piso"))
_FLAT_DECOR = ("enfeite", "placa", "relevo", "quadro", "adorno", "decorac", "letreiro", "plaqueta", "arandela", "caixa de cartas", "caixa de correio")
FENCE_H = {"muro": 1.8, "grade": 1.2, "nenhum": 0.0}  # a altura do cercado de uma área externa (house.js)


def _facade(room: dict, covered: list[dict]) -> dict[str, list[tuple[float, float]]]:
    """Os trechos de cada parede de `room` (em metros, a partir do canto) em que ele encosta num cômodo fechado (`covered`)."""
    out: dict[str, list[tuple[float, float]]] = {}
    for side in ("n", "l", "s", "o"):
        origin = room["x"] if side in ("n", "s") else room["z"]
        for other in covered:
            seg = _shared(room, side, other)
            if seg is not None:
                out.setdefault(side, []).append((seg[0] - origin, seg[1] - origin))
    return out


_SEATS = frozenset(("sofa", "sofa_canto", "poltrona"))


def _rest_top(base: dict) -> float:
    """Onde se pousa algo em cima de `base`, contado da base dele: o tampo — no sofá e na poltrona, o assento (o notebook "sobre o
    assento" ficava no alto do encosto). Igual a `topOf` do painel (viewer-edit.js)."""
    return min(0.47, float(base["h"]) * 0.55) if base["type"] in _SEATS else float(base["h"])


def _hold_up(items: list[dict], room: dict, openings: list[tuple[dict, str, float]], facade: dict[str, list[tuple[float, float]]]) -> None:
    """A última conferência de cada móvel acima do chão (y > 0): nada flutua. Fica no alto só o que está
    (a) em cima de um apoio que existe, com o centro dentro da pegada dele e sem furar o teto — o que fura o teto em cima de um
        armário de parede (o micro-ondas "no nicho dos aéreos") desce para o tampo que há embaixo dele, se houver;
    (b) encostado numa parede, se é de parede (o tipo, ou o texto: "fixada", "suspensa", "na parede") — o que estava solto no meio
        do cômodo vai para a parede mais perto; o que caiu na frente de uma porta ou vão desliza para o pedaço de parede ao lado;
        numa área externa, acima do cercado só onde há a fachada de um cômodo fechado (`facade`: lado → trechos, em metros);
    (c) no teto, se é de teto.
    O resto vai para o tampo que estiver embaixo dele ou para o chão. `openings`: (abertura, parede do cômodo, offset nela)."""
    by_id = {it["id"]: it for it in items}
    tops = [o for o in items if CATALOG[o["type"]].mount == "piso" and CATALOG[o["type"]].solid and not o.get("on") and o["type"] != "escada"]

    def under(it: dict, below: float) -> dict | None:
        """O tampo de piso embaixo do centro de `it`, com o topo até `below`."""
        best = None
        for o in tops:
            hx, hz = footprint(o)
            top = float(o.get("y") or 0.0) + _rest_top(o)
            if o is not it and abs(it["x"] - o["x"]) <= hx and abs(it["z"] - o["z"]) <= hz and top <= below + 0.05 and (best is None or top > best[0]):
                best = (top, o)
        return best[1] if best else None

    def wall_gap(it: dict, side: str) -> float:
        hx, hz = footprint(it)
        return {"o": it["x"] - hx, "l": room["w"] - it["x"] - hx, "n": it["z"] - hz, "s": room["d"] - it["z"] - hz}[side]

    def to_wall(it: dict, side: str) -> None:
        it["rot"] = inward_rot(side)
        hx, hz = footprint(it)
        if side in ("n", "s"):
            it["z"] = WALL_T + hz if side == "n" else room["d"] - WALL_T - hz
        else:
            it["x"] = WALL_T + hx if side == "o" else room["w"] - WALL_T - hx
        it["wall"] = side
        _clamp_item(it, room)

    def wall_ok(it: dict, side: str, along: float) -> bool:
        """Há parede de verdade atrás do móvel nesse ponto e nessa altura (não uma porta, nem só o cercado baixo)?"""
        half = footprint(it)[0 if side in ("n", "s") else 1]
        y0 = float(it.get("y") or 0.0)
        for op, s2, off in openings:
            if s2 == side and op["kind"] != "janela" and min(along + half, off + op["width"] / 2) - max(along - half, off - op["width"] / 2) > half:
                if y0 < num(op.get("height"), 2.1, 0.5, 6.0):
                    return False
        if room.get("outdoor") or not _covered(room):
            if y0 + float(it["h"]) > FENCE_H.get(room.get("fence") or "muro", 1.8) + 0.05:
                return any(lo - 0.05 <= along <= hi + 0.05 for lo, hi in facade.get(side, ()))
        return True

    def slide(it: dict, side: str) -> bool:
        """O móvel de parede vai para o ponto mais perto da mesma parede em que ela existe; senão, de outra parede."""
        saved = {k: it[k] for k in ("x", "z", "rot", "wall")}
        here = it["x"] if side in ("n", "s") else it["z"]
        for cand_side in [side] + [s for s in ("n", "l", "s", "o") if s != side]:
            length = room["w"] if cand_side in ("n", "s") else room["d"]
            if cand_side != side:
                to_wall(it, cand_side)
                here = it["x"] if cand_side in ("n", "s") else it["z"]
            spots = sorted((abs(t / 20 * length - here), t / 20 * length) for t in range(1, 20))
            for _d, at in spots:
                if wall_ok(it, cand_side, at):
                    if cand_side in ("n", "s"):
                        it["x"] = at
                    else:
                        it["z"] = at
                    _clamp_item(it, room)
                    return True
        it.update(saved)  # parede nenhuma serve (a área externa sem fachada): fica onde o croqui disse
        return False

    for it in items:
        kind = CATALOG[it["type"]]
        y = float(it.get("y") or 0.0)
        said_on = it.pop("_said_on", False)
        said_wall = it.pop("_said_wall", True)  # o croqui disse a parede (e não é a "do fundo" de quem não disse nenhuma)
        if it["type"] == "escada" or (y <= 0.02 and not it.get("on")):
            continue
        base = by_id.get(it.get("on")) if it.get("on") else None
        if it.get("on") and base is None:
            it["on"] = None
        if base is not None:  # (a)
            bhx, bhz = footprint(base)
            hx, hz = footprint(it)
            it["x"] = min(max(it["x"], base["x"] - max(0.0, bhx - hx)), base["x"] + max(0.0, bhx - hx))
            it["z"] = min(max(it["z"], base["z"] - max(0.0, bhz - hz)), base["z"] + max(0.0, bhz - hz))
            it["y"] = float(base.get("y") or 0.0) + _rest_top(base)
            if it["y"] + float(it["h"]) > float(room["h"]) - 0.02:
                low = under(it, float(base.get("y") or 0.0)) if float(base.get("y") or 0.0) > 0.3 else None
                if low is not None:
                    it["on"], it["y"] = low["id"], float(low.get("y") or 0.0) + _rest_top(low)
                else:
                    it["y"] = max(float(base.get("y") or 0.0), float(room["h"]) - float(it["h"]) - 0.02)
            continue
        if kind.mount == "teto":  # (c)
            continue
        said = norm_key(f"{it['label']} {it.get('details') or ''}")
        # de parede: o tipo, o texto, ou a altura dita junto de uma parede dita (o croqui que diz "sobre" algo, mesmo que o apoio
        # não exista, não fala de parede: a parede "do fundo" é só o lugar padrão de quem não disse parede nenhuma)
        walled = kind.mount == "parede" or (any(w in said for w in _WALL_SAID) and not any(w in said for w in _ON_FLOOR)) or \
            (bool(it.get("wall")) and not said_on and said_wall and (kind.mount != "piso" or it["type"] in _HANGS))
        if walled:  # (b)
            side = it.get("wall") or min(("n", "l", "s", "o"), key=lambda s: wall_gap(it, s))
            if it["type"] == "pet" and y > 0.3:
                # a rede, o nicho, o degrau do gato preso na parede: o desenho do "cantinho do pet" é a caminha com os potes no chão
                # — no alto ele ficava com os potes no ar. É uma prateleira (o rótulo continua dizendo o que é)
                it["type"], it["d"], it["h"] = "prateleira", min(float(it["d"]), 0.45), min(float(it["h"]), 0.35)
            elif it["type"] == "objeto" and float(it["d"]) > 0.15 and any(w in said for w in _FLAT_DECOR):
                it["d"] = 0.08  # o enfeite, a placa, o quadro em relevo: rente à parede (o croqui chuta 0,5 m e ele entrava na escada)
            if wall_gap(it, side) > WALL_T + 0.12 or not it.get("wall"):
                to_wall(it, side)
            if not wall_ok(it, side, it["x"] if side in ("n", "s") else it["z"]):
                slide(it, side)
            continue
        low = under(it, y)
        if low is not None:
            it["on"], it["y"] = low["id"], float(low.get("y") or 0.0) + _rest_top(low)
        else:
            it["y"] = 0.0


# ----------------------------------------------------------------------------- pavimentos e escadas
def _covered(room: dict) -> bool:
    """Cômodo fechado (com teto): o que o croqui disse, senão o normal do tipo (varanda, quintal e garagem aberta não são)."""
    return not (room["outdoor"] if room.get("outdoor") is not None else ROOM_TYPES[room["type"]][3])


def _typical_h(rooms: list[dict]) -> float:
    """O pé-direito TÍPICO de um pavimento: a mediana dos cômodos fechados, sem as caixas de escada e sem os pés-direitos
    duplos (acima de 3,6 m) — nenhum dos dois diz onde fica o piso de cima. Sem nenhum cômodo assim, o padrão."""
    heights = [float(r["h"]) for r in rooms if _covered(r) and r["type"] != "escada" and float(r["h"]) <= DOUBLE_H]
    return round(statistics.median(heights), 3) if heights else DEFAULT_H


def _levels(levels: list[dict], rooms: list[dict]) -> dict[str, float]:
    """Põe a `elevation` de cada pavimento (de baixo para cima): o de cima fica sobre o pé-direito típico do de baixo mais a
    laje — a caixa de escada de pé-direito duplo não empurra o andar de cima para o céu. A caixa de escada mais alta que o
    típico do pavimento fica com o típico: a escada atravessa o teto até o piso de cima (o vão no piso de cima é o desenho
    da casa que abre). Devolve, de cada pavimento que tem outro acima, a distância do piso dele ao piso do de cima."""
    elevation = 0.0
    typical: dict[str, float] = {}
    for lv in levels:
        typical[lv["id"]] = _typical_h([r for r in rooms if r["level"] == lv["id"]])
        lv["elevation"] = round(elevation, 3)
        elevation += typical[lv["id"]] + SLAB
    for room in rooms:
        if room["type"] == "escada" and room["level"] in typical and float(room["h"]) > typical[room["level"]]:
            room["h"] = typical[room["level"]]
    return _rises(levels)


def _rises(levels: list[dict]) -> dict[str, float]:
    """{pavimento: do piso dele ao piso do pavimento logo acima} — só os que têm um acima."""
    out: dict[str, float] = {}
    for lv in levels:
        here = float(lv.get("elevation") or 0.0)
        above = [float(o.get("elevation") or 0.0) for o in levels if float(o.get("elevation") or 0.0) > here + 1e-6]
        if above:
            out[lv["id"]] = round(min(above) - here, 3)
    return out


# ----------------------------------------------------------------------------- escadas: a contada duas vezes e a chegada lá em cima
def _plan_stair(it: dict) -> dict:
    """O item de escada como a planta vai guardá-lo (o material em slug, as medidas arredondadas): é com isso que o desenho do
    painel decide a forma e a chegada, e a conta daqui (`stairs.arrival`) tem de partir do mesmo."""
    return {**it, "material": slug(it.get("material") or "", "") if it.get("material") else "",
            **{k: r2(it[k]) for k in ("x", "z", "w", "d", "h", "rot")}}


def _stairs_of(room: dict, rect: dict, rise: float | None) -> list[dict]:
    """As escadas do croqui de um cômodo já posto (`rect`), na conta de `_item_from` e com o encaixe no cômodo de `_relax_items`
    (que não as move): [{room, idx (no croqui), item, box (na planta), lay (`stairs.arrival`)}]."""
    probe = {**room, "x": rect["x"], "z": rect["z"], "w": round(rect["w"], 2), "d": round(rect["d"], 2), "heading": rect["heading"]}
    out = []
    for idx, raw in enumerate(room["items"]):
        it = _item_from(raw, probe, set(), rise)
        if it is None or it["type"] != "escada" or it.get("on_raw"):
            continue
        _clamp_item(it, probe)
        lay = stair_arrival(_plan_stair(it), (probe["x"], probe["z"]))
        out.append({"room": room["id"], "idx": idx, "item": it, "box": lay["box"], "lay": lay})
    return out


def _turn_stair(c: dict, rooms: dict[str, dict], rect: dict, want: str, rise: float | None, links: list[dict]) -> bool:
    """O vídeo mediu para onde olha quem chega lá em cima (`want`) e a escada desenhada (`c`, de `_stairs_of`; `rect`, o cômodo
    dela já posto) chega olhando para outro lado: o croqui erra o giro da escada mais que o lado para que ela vira (que o texto
    diz). Vira a escada solta no cômodo (meia-volta, ou um quarto de volta se ela couber assim sem encolher) até a chegada dar
    para `want`; a encostada numa parede fica — e a que, virada, ficaria com o pé contra uma parede sem passagem (a meia-volta
    na caixa justa) também: aí quem erra é o lado para que ela vira, e só o aviso fica. Mexe em `c` e no croqui do cômodo
    (`_rot`, que `_item_from` respeita) → virou?"""
    it = c["item"]
    if it.get("wall"):
        return False
    room = rooms[c["room"]]
    raw = room["items"][c["idx"]]
    probe = {**room, "x": rect["x"], "z": rect["z"], "w": round(rect["w"], 2), "d": round(rect["d"], 2), "heading": rect["heading"]}
    for delta in (180.0, 90.0, 270.0):
        turned = {**raw, "_rot": (float(it["rot"]) + delta) % 360.0}
        it2 = _item_from(turned, probe, set(), rise)
        if it2 is None or abs(it2["w"] - it["w"]) > 0.1 or abs(it2["d"] - it["d"]) > 0.1:
            continue  # de lado ela não cabe no cômodo sem encolher: seria outra escada
        _clamp_item(it2, probe)
        lay = stair_arrival(_plan_stair(it2), (probe["x"], probe["z"]))
        if lay["exit"] == want and _foot_reachable(lay, rect, c["room"], rooms, links):
            room["items"][c["idx"]] = turned
            c.update(item=it2, box=lay["box"], lay=lay)
            return True
    return False


def _foot_reachable(lay: dict, rect: dict, rid: str, rooms: dict[str, dict], links: list[dict]) -> bool:
    """Chega-se ao pé da escada (`lay`, de `stairs.arrival`; `rect`, o cômodo dela)? O chão à frente do primeiro degrau fica quase
    todo dentro do cômodo, ou passa por uma parede dele que tem passagem para um cômodo do mesmo pavimento."""
    open_sides = set()
    for ln in links:
        for key, other in (("a", "b"), ("b", "a")):
            if ln[key] == rid and ln[f"{key}_wall"] and rooms[ln[other]]["level"] == rooms[rid]["level"]:
                open_sides.add(local_to_side(rect["heading"], ln[f"{key}_wall"]))
    x0, z0, x1, z1 = _rect_box(rect)
    for fx0, fz0, fx1, fz1 in lay["foot"]:
        area = max(1e-6, (fx1 - fx0) * (fz1 - fz0))
        inside = max(0.0, min(fx1, x1) - max(fx0, x0)) * max(0.0, min(fz1, z1) - max(fz0, z0))
        if inside >= 0.5 * area:
            return True
        out = {"o": fx0 < x0 - 0.05, "l": fx1 > x1 + 0.05, "n": fz0 < z0 - 0.05, "s": fz1 > z1 + 0.05}
        if any(out[side] for side in open_sides):
            return True
    return False


def _doors_to_stair_feet(openings: list[dict], rooms: dict[str, dict], feet: dict[str, list[tuple]]) -> None:
    """A passagem do cômodo da escada que dá para o pé dela fica em frente ao primeiro degrau: o croqui chuta a posição dela na
    parede ("no meio") e, com a escada em L que começa num canto, quem chegava pela passagem dava na lateral dos degraus — o
    caminhar ia pela rampa de reserva. `feet`: cômodo → de cada escada dele, o chão à frente do primeiro degrau (na planta).
    A porta da rua não sai do lugar por isso."""
    for op in openings:
        if op["kind"] == "janela" or not op.get("to"):
            continue
        for rid, side in ((op["room"], op["wall"]), (op["to"], OPPOSITE[op["wall"]])):
            if rid not in feet:
                continue
            room = rooms[rid]
            line = {"n": room["z"], "s": room["z"] + room["d"], "o": room["x"], "l": room["x"] + room["w"]}[side]

            def inside(f: tuple) -> float:
                return max(0.0, min(f[2], room["x"] + room["w"]) - max(f[0], room["x"])) * max(0.0, min(f[3], room["z"] + room["d"]) - max(f[1], room["z"]))

            # o pé que fica no chão do próprio cômodo (a escada solta na sala, ou a do canto, que se pega pela frente) se alcança
            # por dentro: as portas ficam onde estão
            outer = [f for one in feet[rid] if not any(inside(g) >= 0.5 * (g[2] - g[0]) * (g[3] - g[1]) for g in one) for f in one]
            for fx0, fz0, fx1, fz1 in outer:
                near = {"n": fz0 - line, "s": line - fz1, "o": fx0 - line, "l": line - fx1}[side]  # do pé até a parede
                if near > 0.6 or near < -1.0:
                    continue  # o pé não dá para esta parede
                lo, hi = (fx0, fx1) if side in ("n", "s") else (fz0, fz1)
                owner = rooms[op["room"]]
                origin = owner["x"] if op["wall"] in ("n", "s") else owner["z"]
                c0 = origin + op["offset"]
                if min(hi, c0 + op["width"] / 2) - max(lo, c0 - op["width"] / 2) >= min(0.6, hi - lo) - 0.02:
                    break  # já fica em frente
                want = min(max((lo + hi) / 2, origin + op.get("_lo", 0.0) + op["width"] / 2 + 0.06),
                           origin + op.get("_hi", wall_len(owner, op["wall"])) - op["width"] / 2 - 0.06)
                op["offset"] = want - origin
                break


def _stair_score(c: dict, rooms: dict[str, dict]) -> tuple:
    """A escada mais completa: a mais alta, depois a de descrição mais longa, depois a da caixa da escada."""
    it = c["item"]
    return round(float(it["h"]), 1), len(it["label"]) + len(it.get("details") or ""), rooms[c["room"]]["type"] == "escada"


def _quote(label: str, limit: int = 48) -> str:
    short = clip(label, limit)
    return f"“{short}…”" if len(short) < len(label) else f"“{label}”"


def _merge_stairs(cands: list[dict], rooms: dict[str, dict], linked: dict[frozenset, list[tuple[str, float, float]]],
                  warnings: list[str]) -> dict[tuple[str, int], dict]:
    """A escada que o modelo contou duas vezes vira uma só: no mesmo cômodo e uma por cima da outra, ou em cômodos vizinhos — a
    escada vista da sala pela passagem e de novo de dentro da caixa dela. Entre cômodos, só com tudo isso: a menos de DUP_GAP uma
    da outra, as duas na frente da mesma passagem (`linked`: o par de cômodos → o trecho de cada passagem entre eles, (eixo, de,
    até)), o pedaço com pelo menos DUP_MIN_H (degraus entre dois ambientes não são o começo da escada), a mesma forma com curva
    ou o pedaço falando da subida, e nenhum destino diferente no texto ("sobe para o terraço" não é "sobe para os quartos").
    Fica a mais completa (`_stair_score`) e a outra sai, com um aviso; escada longe da outra fica. `cands`: as de UM pavimento.
    → {(cômodo, índice no croqui) da que saiu: a que ficou}."""
    def faces(span: tuple[str, float, float], box: tuple) -> bool:
        axis, lo, hi = span
        b0, b1 = (box[0], box[2]) if axis == "x" else (box[1], box[3])
        return min(hi, b1) - max(lo, b0) > -0.2

    def same(a: dict, b: dict) -> bool:
        ax0, az0, ax1, az1 = a["box"]
        bx0, bz0, bx1, bz1 = b["box"]
        ox, oz = min(ax1, bx1) - max(ax0, bx0), min(az1, bz1) - max(az0, bz0)
        if a["room"] == b["room"]:
            return ox > 0 and oz > 0 and ox * oz >= 0.2 * min((ax1 - ax0) * (az1 - az0), (bx1 - bx0) * (bz1 - bz0))
        spans = linked.get(frozenset((a["room"], b["room"])))
        if not spans or math.hypot(max(0.0, -ox), max(0.0, -oz)) > DUP_GAP or not any(faces(s, a["box"]) and faces(s, b["box"]) for s in spans):
            return False
        piece, full = sorted((a, b), key=lambda c: _stair_score(c, rooms))
        if float(piece["item"]["h"]) < DUP_MIN_H:
            return False
        said, other = hint_of(piece["item"]), hint_of(full["item"])
        to_a, to_b = ({w for w in _WHERE_TO if w in t} for t in (said, other))
        if to_a and to_b and not to_a & to_b:
            return False
        return stair_shape(said) == stair_shape(other) != "reta" or any(w in said for w in _CLIMB_WORDS)

    groups: list[list[dict]] = []
    for c in cands:
        hit = [g for g in groups if any(same(c, o) for o in g)]
        groups = [g for g in groups if all(g is not h for h in hit)] + [[o for g in hit for o in g] + [c]]
    out: dict[tuple[str, int], dict] = {}
    for group in groups:
        group.sort(key=lambda c: cands.index(c))
        best = max(group, key=lambda c: _stair_score(c, rooms))
        for c in group:
            if c is best:
                continue
            out[(c["room"], c["idx"])] = best
            here, there = rooms[c["room"]]["name"], rooms[best["room"]]["name"]
            if c["room"] != best["room"]:
                warnings.append(f"{here}: a escada {_quote(c['item']['label'])} é a mesma de {there}, contada duas vezes — ficou só a de lá.")
            else:
                warnings.append(f"{here}: duas escadas no mesmo lugar — ficou só a mais completa, {_quote(best['item']['label'])}.")
    return out


def _reaches(start: str, targets: set[str], links: list[dict]) -> bool:
    """`start` chega a algum dos `targets` pelas portas e passagens `links` (as de um pavimento)?"""
    seen, todo = {start}, [start]
    while todo:
        rid = todo.pop()
        if rid in targets:
            return True
        for ln in links:
            if rid in (ln["a"], ln["b"]):
                other = ln["b"] if ln["a"] == rid else ln["a"]
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
    return False


def _wall_depths(above: dict, heading: str) -> dict[str, float]:
    """O móvel que o croqui encosta numa parede do patamar ou da passagem toma piso dela: {lado da planta: a fundura do mais fundo}
    — ela cresce esse tanto."""
    deep: dict[str, float] = {}
    for raw in above["items"]:
        kind = CATALOG[resolve_type(raw.get("tipo") or raw.get("descricao") or raw.get("nome"))]
        wall = _wall(raw.get("parede"), "fundo") if raw.get("parede") else None
        side = local_to_side(heading, wall) if wall in ("entrada", "fundo", "esquerda", "direita") else None
        if side and not raw.get("sobre") and kind.solid and kind.mount == "piso" and num(raw.get("altura"), kind.h, 0.0, 8.0) > LOW:
            depth = num(raw.get("profundidade"), kind.d, 0.0, 1.2) + num(raw.get("afastamento"), 0.0, 0.0, 1.0)
            deep[side] = max(deep.get(side, 0.0), depth)
    return deep


def _landing(above: dict, lay: dict, link_wall: str | None, link_pos: float, doors: list[tuple[str, float, float]], heading: str | None = None,
             support: list[tuple] | None = None) -> dict:
    """O retângulo do cômodo onde a escada chega (`lay`: a chegada dela na planta, `stairs.arrival`). Ele cobre a caixa da escada
    com WELL_GAP de folga (o piso dele leva o vão; parede nenhuma em cima dela) e passa da borda de chegada: LANDING de piso à
    frente dela, de parede a parede, e PASSAGE ao lado do vão até as portas (`doors`: (parede do croqui, fração, largura)) que
    não dão nesse patamar — a porta na parede de trás, a da escada, fica nessa passagem, que então tem a largura dela
    (`_steer_back_doors`). Fica virado como quem chega pela escada — o croqui dele foi escrito assim, "de quem entra" por ela —
    e, ao longo da borda, a escada chega onde a ligação diz (`link_wall`, `link_pos`). As medidas do modelo valem quando cabem
    (a profundidade dele começa atrás da caixa); senão o cômodo cresce. A escada nunca sai do lugar. → o retângulo, com
    `heading`, `grown` (cresceu) e `aisles` (a passagem de cada lado do vão). `heading` dado (o giro medido no vídeo) manda no
    giro; se ele não põe a parede da escada atrás de quem chega, a escada chega no meio da borda. `support` (o pavimento de baixo,
    quando ele é a base deste): o cômodo mais largo que a caixa desliza ao longo da borda para o lado que tem casa embaixo."""
    exit_side = lay["exit"]
    heading = heading or _heading_for(link_wall or "entrada", OPPOSITE[exit_side])
    if link_wall is not None and local_to_side(heading, link_wall) != OPPOSITE[exit_side]:
        link_wall = None
    w_m, d_m = _dims(above, heading)
    along_x = exit_side in ("l", "o")
    sign = 1.0 if exit_side in ("l", "s") else -1.0  # `a`: para a frente da chegada, 0 na borda; `t`: ao longo dela (o eixo da planta)
    bx0, bz0, bx1, bz1 = lay["box"]
    ex0, ez0, ex1, ez1 = lay["edge"]
    line = (ex0 + ex1) / 2 if along_x else (ez0 + ez1) / 2
    a_back = min(sign * (bx0 - line), sign * (bx1 - line)) if along_x else min(sign * (bz0 - line), sign * (bz1 - line))
    t_lo, t_hi = (bz0, bz1) if along_x else (bx0, bx1)
    t_arr = (ez0 + ez1) / 2 if along_x else (ex0 + ex1) / 2
    long_m, wide_m = (w_m, d_m) if along_x else (d_m, w_m)
    deep = _wall_depths(above, heading)
    back = a_back - WELL_GAP
    front = max(LANDING + WELL_GAP + deep.get(exit_side, 0.0), back + long_m)
    side_back = OPPOSITE[exit_side]
    g = 0.5 if link_wall is None else (link_pos if side_back in ("n", "l") else 1.0 - link_pos)  # onde a escada chega na parede de trás
    lo_side, hi_side = ("n", "s") if along_x else ("o", "l")

    def rect_for(need: dict[str, float]) -> dict:
        lo_req = t_lo - WELL_GAP - need[lo_side]
        hi_req = t_hi + WELL_GAP + need[hi_side]
        a0, a1 = (line + back, line + front) if sign > 0 else (line - front, line - back)

        def at(t0: float) -> dict:
            if along_x:
                return {"x": a0, "z": t0, "w": a1 - a0, "d": wide, "heading": heading}
            return {"x": t0, "z": a0, "w": wide, "d": a1 - a0, "heading": heading}

        if wide_m >= hi_req - lo_req:
            wide = wide_m
            t0 = min(max(t_arr - wide * g, hi_req - wide), lo_req)
            if support:  # o que sobra da largura vai para o lado que tem casa embaixo (o croqui chuta onde a escada chega)
                steps = int((lo_req - (hi_req - wide)) / 0.05)
                opts = [hi_req - wide + (lo_req - (hi_req - wide)) * i / max(1, steps) for i in range(steps + 1)]
                best = max(opts, key=lambda t: (round(_supported(at(t), support), 2), -abs(t - t0)))
                if _supported(at(best), support) > _supported(at(t0), support) + 0.05:
                    t0 = best
        else:
            wide, t0 = hi_req - lo_req, lo_req
        return at(t0)

    need = {lo_side: 0.0, hi_side: 0.0}  # quanto de piso, além da folga, ao lado do vão de cada lado
    rect = rect_for(need)
    for _ in range(3):  # as portas que não dão no patamar pedem a passagem do lado delas (a posição delas muda com o cômodo)
        want = dict(need)
        for wall, pos, width in doors:
            side = local_to_side(heading, wall)
            if side is None or side == exit_side:
                continue
            px, pz = wall_point(rect, side, frac_to_offset(rect, side, pos))
            px, pz = rect["x"] + px, rect["z"] + pz
            if side == side_back:  # na parede de trás, ao lado do vão: a passagem tem a largura da porta, que fica nela
                key = lo_side if (pz if along_x else px) < (t_lo + t_hi) / 2 else hi_side
                want[key] = max(want[key], PASSAGE + deep.get(key, 0.0), width + 0.2)
            elif sign * ((px if along_x else pz) - line) - width / 2 < 0.0:
                want[side] = max(want[side], PASSAGE + deep.get(side, 0.0))
        if want == need:
            break
        need = want
        rect = rect_for(need)
    long_r, wide_r = (rect["w"], rect["d"]) if along_x else (rect["d"], rect["w"])
    return {**rect, "grown": long_r > long_m + 0.01 or wide_r > wide_m + 0.01, "aisles": (lo_side, need[lo_side], hi_side, need[hi_side])}


def _steer_back_doors(links: list[dict], room_id: str, rect: dict, lay: dict, aisles: tuple) -> None:
    """A porta que o croqui põe na parede de trás do cômodo de chegada, atrás do vão da escada, vai para a passagem que
    `_landing` deixou do lado dele — antes de o vizinho ser encaixado por ela: atrás do vão ninguém chega a pé."""
    back = OPPOSITE[lay["exit"]]
    along_x = back in ("n", "s")
    bx0, bz0, bx1, bz1 = lay["box"]
    t_lo, t_hi = (bx0, bx1) if along_x else (bz0, bz1)
    origin, length = (rect["x"], rect["w"]) if along_x else (rect["z"], rect["d"])
    lo_side, lo_w, hi_side, hi_w = aisles
    for ln in links:
        if room_id not in (ln["a"], ln["b"]):
            continue
        key = "a" if ln["a"] == room_id else "b"
        wall = ln[f"{key}_wall"]
        if wall is None or local_to_side(rect["heading"], wall) != back:
            continue
        t = origin + frac_to_offset(rect, back, ln[f"{key}_pos"])
        half = (ln["width"] or 0.82) / 2
        if t + half <= t_lo - WELL_GAP or t - half >= t_hi + WELL_GAP:
            continue
        spots = ([t_lo - WELL_GAP - lo_w / 2] if lo_w > 0 else []) + ([t_hi + WELL_GAP + hi_w / 2] if hi_w > 0 else [])
        if not spots:
            continue
        off = min(spots, key=lambda s: abs(s - t)) - origin
        ln[f"{key}_pos"] = off / length if back in ("n", "l") else 1.0 - off / length


def _shaft_said(value: Any) -> bool | None:
    """O que o dono disse do vão da escada que chega no cômodo (`vao_escada` no croqui dele): fechado, entre paredes (True), ou
    aberto, com guarda-corpo em volta (False). Sem dizer, None."""
    t = norm_key(str(value or ""))
    if not t:
        return None
    if any(w in t for w in ("fechad", "parede", "poco")):
        return True
    if any(w in t for w in ("abert", "guarda", "galeria", "mezanino")):
        return False
    return None


def _closed_shaft(above: dict, link: dict, lay: dict, below: dict) -> bool:
    """A escada sobe num poço próprio, entre paredes, e desemboca por um vão na parede do cômodo de cima (`above`) — e não no meio
    do piso dele, com o vão aberto e guarda-corpo em volta (a galeria, o mezanino)? O dono pode dizer (`vao_escada` no croqui do
    cômodo de cima); senão vale o croqui dele: fechado, ele mede a abertura por onde a escada chega (`link`, a ligação com o
    cômodo da escada) com a largura do lance, até SHAFT_FIT a mais — uma passagem numa parede, não um lado inteiro aberto. O
    cômodo que não diz a largura da chegada fica como galeria. Varanda e escada de fora, abertas, nunca têm poço."""
    if above.get("shaft") is not None:
        return bool(above["shaft"])
    if not _covered(above) or not _covered(below):
        return False
    said = (link.get("widths") or {}).get(above["id"], 0.0)
    return 0.4 <= said <= max(float(lay.get("fw") or 0.9), 0.8) + SHAFT_FIT


def _shaft_landing(above: dict, lay: dict, link_wall: str | None, link_pos: float, doors: list[tuple[str, float, float]],
                   heading: str | None = None, under: dict | None = None) -> dict | None:
    """A chegada da escada que sobe num poço fechado (`_closed_shaft`). O poço é a caixa da escada com WELL_GAP de folga até a
    linha de chegada: um cômodo à parte lá em cima, entre paredes, sem piso. O cômodo de chegada fica todo à frente dessa linha,
    com as medidas do croqui (o corredor de 3,4 × 1,3 m é a faixa que liga a chegada às portas, não um salão em volta do vão),
    virado como quem chega, e a escada chega nele onde a ligação diz (`link_wall`, `link_pos`), por um vão na parede de trás.
    Ao longo da borda, a ponta da faixa que passa do poço menos que END_SNAP — ou nem chega nele — vai até a linha dele (atrás
    de uma ponta curta não cabe cômodo: ficava uma tira sem piso ao lado do poço); a que leva uma porta da parede de trás (o
    quarto ao lado do poço) passa dele o bastante para ela. `under`: o cômodo de baixo onde a escada está — o poço continua as
    paredes dele (a que fica a menos de 30 cm da caixa, e não em cima dela, é a mesma parede lá em cima). → o retângulo, com
    `heading`, `grown` e `well` (o do poço), ou None se a escada não chega por uma borda da caixa."""
    exit_side = lay["exit"]
    heading = heading or _heading_for(link_wall or "entrada", OPPOSITE[exit_side])
    if link_wall is not None and local_to_side(heading, link_wall) != OPPOSITE[exit_side]:
        link_wall = None
    w_m, d_m = _dims(above, heading)
    along_x = exit_side in ("l", "o")
    sign = 1.0 if exit_side in ("l", "s") else -1.0  # `a`: para a frente da chegada, 0 na borda; `t`: ao longo dela
    bx0, bz0, bx1, bz1 = lay["box"]
    ex0, ez0, ex1, ez1 = lay["edge"]
    line = (ex0 + ex1) / 2 if along_x else (ez0 + ez1) / 2
    ahead = (sign * (bx0 - line), sign * (bx1 - line)) if along_x else (sign * (bz0 - line), sign * (bz1 - line))
    if max(ahead) > 0.05:
        return None  # a caixa passa da borda de chegada (a escada sai de dentro dela): não há lado de poço para encostar
    t_lo, t_hi = (bz0, bz1) if along_x else (bx0, bx1)
    e_lo, e_hi = sorted((ez0, ez1) if along_x else (ex0, ex1))
    t_arr = (e_lo + e_hi) / 2
    long_m, wide_m = (w_m, d_m) if along_x else (d_m, w_m)
    front = max(LANDING + _wall_depths(above, heading).get(exit_side, 0.0), long_m)
    side_back = OPPOSITE[exit_side]
    g = 0.5 if link_wall is None else (link_pos if side_back in ("n", "l") else 1.0 - link_pos)
    lo_side, hi_side = ("n", "s") if along_x else ("o", "l")
    # o poço: a caixa com WELL_GAP de folga — ou a parede do cômodo de baixo, quando ela corre junto da caixa sem pisar nela
    wb = {"x0": bx0 - WELL_GAP, "z0": bz0 - WELL_GAP, "x1": bx1 + WELL_GAP, "z1": bz1 + WELL_GAP}
    if under is not None:
        ux0, uz0, ux1, uz1 = _rect_box(under)
        for key, got, edge, out in (("x0", ux0, bx0, -1), ("z0", uz0, bz0, -1), ("x1", ux1, bx1, 1), ("z1", uz1, bz1, 1)):
            if WALL_T - 1e-6 <= out * (got - edge) <= 0.3:
                wb[key] = got
    w_lo, w_hi = (wb["z0"], wb["z1"]) if along_x else (wb["x0"], wb["x1"])
    a0, a1 = (line, line + front) if sign > 0 else (line - front, line)

    def rect(t0: float, t1: float) -> dict:
        box = {"x": a0, "z": t0, "w": a1 - a0, "d": t1 - t0} if along_x else {"x": t0, "z": a0, "w": t1 - t0, "d": a1 - a0}
        return {**box, "heading": heading}

    wide = max(wide_m, e_hi - e_lo + 0.6)
    t0 = t_arr - wide * g
    probe = rect(t0, t0 + wide)
    need = {lo_side: 0.0, hi_side: 0.0}  # a porta na parede de trás fica do lado do poço mais perto de onde o croqui a pôs
    for wall, pos, width in doors:
        if local_to_side(heading, wall) != side_back:
            continue
        px, pz = wall_point(probe, side_back, frac_to_offset(probe, side_back, pos))
        t = probe["z"] + pz if along_x else probe["x"] + px
        key = lo_side if t < (w_lo + w_hi) / 2 else hi_side
        need[key] = max(need[key], width + 2 * DOOR_SIDE)
    over = {lo_side: w_lo - t0, hi_side: t0 + wide - w_hi}
    for key in (lo_side, hi_side):
        if need[key] > 0.0:
            over[key] = max(over[key], need[key])
        elif over[key] < END_SNAP:
            over[key] = 0.0
    out = rect(w_lo - over[lo_side], w_hi + over[hi_side])
    far = {"o": wb["x0"], "l": wb["x1"], "n": wb["z0"], "s": wb["z1"]}[side_back]  # a parede do fundo do poço
    wa0, wa1 = sorted((far, line))
    well = {"x": wa0, "z": w_lo, "w": wa1 - wa0, "d": w_hi - w_lo} if along_x else {"x": w_lo, "z": wa0, "w": w_hi - w_lo, "d": wa1 - wa0}
    long_r, wide_r = (out["w"], out["d"]) if along_x else (out["d"], out["w"])
    return {**out, "grown": long_r > long_m + 0.01 or wide_r > wide_m + 0.01, "well": well}


def _steer_off_shaft(links: list[dict], room_id: str, rect: dict, lay: dict, well: dict, shaft_id: str | None = None) -> None:
    """A porta que o croqui põe na parede de trás do cômodo de chegada, no trecho do poço da escada (atrás dele não há onde
    chegar), vai para o lado do poço mais perto, na ponta da faixa que `_shaft_landing` deixou para ela."""
    back = OPPOSITE[lay["exit"]]
    along_x = back in ("n", "s")
    w_lo, w_hi = (well["x"], well["x"] + well["w"]) if along_x else (well["z"], well["z"] + well["d"])
    origin, length = (rect["x"], rect["w"]) if along_x else (rect["z"], rect["d"])
    for ln in links:
        if room_id not in (ln["a"], ln["b"]) or shaft_id in (ln["a"], ln["b"]):
            continue
        key = "a" if ln["a"] == room_id else "b"
        wall = ln[f"{key}_wall"]
        if wall is None or local_to_side(rect["heading"], wall) != back:
            continue
        t = origin + frac_to_offset(rect, back, ln[f"{key}_pos"])
        half = (ln["width"] or 0.82) / 2
        if t + half <= w_lo or t - half >= w_hi:
            continue
        spots = [c for c in (w_lo - half - DOOR_SIDE, w_hi + half + DOOR_SIDE) if origin + half <= c <= origin + length - half]
        if not spots:
            continue
        off = min(spots, key=lambda c: abs(c - t)) - origin
        ln[f"{key}_pos"] = off / length if back in ("n", "l") else 1.0 - off / length


def _shaft_room(low: dict, above: dict, well: dict, heading: str, used: set[str]) -> dict:
    """O poço da escada lá em cima, como cômodo do pavimento de cima: a caixa da escada de baixo continuando até o teto daqui, com
    as paredes e o destaque dela (o verde que acompanha a lateral dos degraus sobe junto), sem piso (house.js abre o vão nele
    inteiro) e sem móveis."""
    rid = unique_id(slug(f"{low['raw_id']}_poco", "poco_escada"), used)
    big, deep = (well["w"], well["d"]) if heading in ("n", "s") else (well["d"], well["w"])
    return {"id": rid, "raw_id": rid, "name": clip(f"{low['name']} (poço)", 60), "type": "escada", "level": above["level"], "outdoor": False,
            "W": big, "D": deep, "said": (big, deep), "h": above["h"], "from": None, "floor": dict(low["floor"]), "wall": dict(low["wall"]),
            "accent": low["accent"], "ceiling": dict(above["ceiling"]), "fence": None, "shaft": None, "openings": [], "items": [], "times": [],
            "frames": [], "notes": "", "confidence": low["confidence"], "shaft_of": low["id"]}


def _shaft_of(plan: dict, room: dict, lay: dict) -> dict | None:
    """O poço fechado (um cômodo de escada do pavimento de `room`, sem escada própria) da escada de chegada `lay`, na planta."""
    own = {it["room"] for it in plan.get("items") or [] if it.get("type") == "escada" and not it.get("on")}
    bx0, bz0, bx1, bz1 = lay["box"]
    area = max(1e-6, (bx1 - bx0) * (bz1 - bz0))
    for r in plan.get("rooms") or []:
        if r is room or r.get("level") != room.get("level") or r.get("type") != "escada" or r["id"] in own or not _covered(r):
            continue
        got = max(0.0, min(bx1, r["x"] + r["w"]) - max(bx0, r["x"])) * max(0.0, min(bz1, r["z"] + r["d"]) - max(bz0, r["z"]))
        if got >= 0.5 * area:
            return r
    return None


def _shaft_link(well_id: str, well: dict, room_id: str, rect: dict, lay: dict) -> dict:
    """O vão por onde a escada desemboca no cômodo de chegada: na parede entre o poço e ele, na borda de chegada, com a largura
    do lance."""
    exit_side = lay["exit"]
    ex0, ez0, ex1, ez1 = lay["edge"]
    along_x = exit_side in ("l", "o")
    t_arr, width = ((ez0 + ez1) / 2, abs(ez1 - ez0)) if along_x else ((ex0 + ex1) / 2, abs(ex1 - ex0))

    def frac(r: dict, side: str) -> float:
        return offset_to_frac(r, side, t_arr - (r["z"] if along_x else r["x"]))

    back = OPPOSITE[exit_side]
    return {"a": well_id, "b": room_id, "one_sided": False, "a_wall": side_to_local(well["heading"], exit_side), "a_pos": frac(well, exit_side),
            "b_wall": side_to_local(rect["heading"], back), "b_pos": frac(rect, back), "said": {}, "kind": "vao", "width": round(width, 2), "widths": {},
            "height": None, "style": None, "label": "chegada da escada", "shaft": True}


def _stair_feet(stairs: list[dict]) -> list[tuple]:
    """O chão à frente do primeiro degrau de cada escada do cômodo (`stairs`: os itens da planta, no referencial dele), onde
    quem vai subir para (`stairs.arrival`): os móveis saem dali como do patamar lá em cima — o sofá encostado no pé da escada
    deixava o pavimento de cima sem caminho. (x0, z0, x1, z1, False)"""
    return [(*rect, False) for it in stairs for rect in stair_arrival(it)["foot"]]


def _arrivals_in(room: dict, stairs: list[tuple[dict, dict]], levels: dict[str, float]) -> list[tuple[dict, dict]]:
    """As escadas que sobem até o pavimento de `room` e chegam nele (a caixa delas cai no retângulo dele, na regra com que a casa
    abre o vão lá em cima, house.js; ou, a que sobe num poço fechado, o piso logo depois da borda de chegada é dele): `stairs`:
    (item da planta, cômodo do item) → [(a chegada, `stairs.arrival`; o cômodo de baixo)]."""
    here = levels.get(room["level"], 0.0)
    out = []
    for it, low in stairs:
        foot = levels.get(low["level"], 0.0) + float(it.get("y") or 0.0)
        if here <= foot + 1.5 or abs(here - foot - float(it["h"])) > 0.35:
            continue
        lay = stair_arrival(it, (float(low["x"]), float(low["z"])))
        bx0, bz0, bx1, bz1 = lay["box"]
        ox, oz = float(room["x"]), float(room["z"])
        ex0, ez0, ex1, ez1 = lay["edge"]
        nx, nz = HEADING_VEC[lay["exit"]]
        px, pz = (ex0 + ex1) / 2 + nx * LANDING / 2, (ez0 + ez1) / 2 + nz * LANDING / 2
        if not (bx1 <= ox or bx0 >= ox + room["w"] or bz1 <= oz or bz0 >= oz + room["d"]) or (ox < px < ox + room["w"] and oz < pz < oz + room["d"]):
            out.append((lay, low))
    return out


def _stair_wells(room: dict, stairs: list[tuple[dict, dict]], levels: dict[str, float]) -> list[tuple]:
    """O vão e o patamar de chegada, no referencial de `room`, das escadas que sobem até o pavimento dele e chegam nele
    (`stairs`: (item da planta, cômodo do item); a mesma regra com que a casa abre o vão lá em cima, em house.js) — para os móveis
    não ficarem em cima do buraco nem na frente de quem chega. (x0, z0, x1, z1, é o vão?)"""
    out: list[tuple] = []
    for lay, _low in _arrivals_in(room, stairs, levels):
        bx0, bz0, bx1, bz1 = lay["box"]
        ox, oz = float(room["x"]), float(room["z"])
        ex0, ez0, ex1, ez1 = lay["edge"]
        nx, nz = HEADING_VEC[lay["exit"]]
        xs, zs = (min(ex0, ex1), max(ex0, ex1)), (min(ez0, ez1), max(ez0, ez1))
        if nx:
            pad = (xs[0], xs[0] + LANDING) if nx > 0 else (xs[0] - LANDING, xs[0])
            step = (pad[0] - ox, zs[0] - oz, pad[1] - ox, zs[1] - oz, False)
        else:
            pad = (zs[0], zs[0] + LANDING) if nz > 0 else (zs[0] - LANDING, zs[0])
            step = (xs[0] - ox, pad[0] - oz, xs[1] - ox, pad[1] - oz, False)
        # o vão um pouco para dentro da caixa (o desenho só abre sobre os degraus altos): o guarda-corpo encostado na parede, ao
        # lado dele, fica onde está
        out += [(bx0 - ox + WALL_T, bz0 - oz + WALL_T, bx1 - ox - WALL_T, bz1 - oz - WALL_T, True), step]
    return out


# ----------------------------------------------------------------------------- a montagem
def assemble(sketch: dict) -> dict:
    """Croqui → planta normalizada (`schema.normalize_plan`), com `meta.warnings` para o que não encaixou."""
    sketch = sketch if isinstance(sketch, dict) else {}
    warnings: list[str] = []
    level_ids: list[str] = []
    levels_out: list[dict] = []
    level_alias: dict[str, str] = {}  # como os cômodos podem chamar o pavimento (pelo id ou pelo nome) → o id que ficou
    for i, lv in enumerate(seq(sketch.get("pavimentos"))):
        if isinstance(lv, dict):
            lid = slug(lv.get("id") or lv.get("nome") or f"nivel_{i}", f"nivel_{i}")
            if lid not in level_ids:
                level_ids.append(lid)
                levels_out.append({"id": lid, "name": text(lv.get("nome"), 40) or ("Térreo" if i == 0 else f"{i}º andar")})
            for said in (slug(lv.get("id"), ""), slug(lv.get("nome"), "")):
                if said:
                    level_alias.setdefault(said, lid)
    if not level_ids:
        level_ids, levels_out = ["terreo"], [{"id": "terreo", "name": "Térreo"}]

    used: set[str] = set()
    rooms: dict[str, dict] = {}
    alias: dict[str, str] = {}
    for raw in seq(sketch.get("comodos")):
        if isinstance(raw, dict) and slug(raw.get("pavimento"), "") in level_alias:
            raw = {**raw, "pavimento": level_alias[slug(raw.get("pavimento"), "")]}
        room = _parse_room(raw, used, level_ids)
        if room is None:
            continue
        rooms[room["id"]] = room
        alias[room["id"]] = room["id"]
        alias.setdefault(str(room["raw_id"]), room["id"])  # id repetido no croqui: "sala" continua sendo o primeiro, não o último
        if norm_key(room["name"]):
            alias.setdefault(norm_key(room["name"]), room["id"])
    if not rooms:
        return normalize_plan({"name": sketch.get("nome"), "meta": {"warnings": ["o modelo não encontrou nenhum cômodo no vídeo"]}})
    for room in rooms.values():  # "de onde entrou" pode vir pelo id ou pelo nome ("Garagem"), como o `leva_a` das portas
        said = room["from"] or ""
        room["from"] = (alias.get(said) or alias.get(slug(said, "")) or alias.get(norm_key(said))) if said else None

    links, outside, windows = _connections(rooms, {**alias, **{norm_key(k): v for k, v in alias.items()}}, warnings)
    path = [alias[p] for p in seq(sketch.get("percurso")) if isinstance(p, str) and p in alias]
    order = list(dict.fromkeys([*path, *rooms.keys()]))
    traj = _trajectory(sketch.get("trajetoria"), {**alias, **{norm_key(k): v for k, v in alias.items()}}, order[0])

    # --- pavimentos: a altura de cada um, o pé-direito das caixas de escada e até onde cada escada sobe. Vem antes do encaixe:
    # a altura da escada muda o desenho dela, e o desenho diz onde ela chega lá em cima
    rise = _levels(levels_out, list(rooms.values()))
    _fit_contents(rooms, links, outside, warnings)

    # --- cada pavimento é encaixado sozinho; o de cima nasce na chegada da escada que sobe do de baixo
    placed: dict[str, dict] = {}
    kept_stairs: list[dict] = []                    # as escadas de cada pavimento já encaixado, já sem as contadas duas vezes
    dropped: dict[tuple[str, int], dict] = {}       # (cômodo, índice no croqui) da escada repetida → a que ficou no lugar dela
    landings: dict[str, dict] = {}                  # cômodo onde uma escada chega → a chegada dela (o vão e o patamar)
    shafts: dict[str, dict] = {}                    # o poço fechado de uma escada, lá em cima (um cômodo dele) → a chegada dela
    strips: set[str] = set()                        # os cômodos de chegada que ficam à frente de um poço (não cobrem a caixa)
    for li, lid in enumerate(level_ids):
        ids = [rid for rid in order if rooms[rid]["level"] == lid]
        if not ids:
            continue
        level_links = [ln for ln in links if rooms[ln["a"]]["level"] == lid and rooms[ln["b"]]["level"] == lid]
        # o pavimento de baixo como base deste: quando a área fechada dele dá para segurar este (a garagem embaixo de uma casa
        # bem maior que ela, no terreno em declive, não é base: a casa está no chão)
        under = next((level_ids[k] for k in range(li - 1, -1, -1) if any(rooms[r]["level"] == level_ids[k] for r in placed)), None)
        lower = [rid for rid in placed if rooms[rid]["level"] == under] if under else []
        base = [placed[r] for r in lower if _covered(rooms[r]) and float(rooms[r]["h"]) <= DOUBLE_H]
        if not base or sum(p["w"] * p["d"] for p in base) < FLOOR_OVER * sum(rooms[r]["W"] * rooms[r]["D"] for r in ids if _covered(rooms[r])):
            base = []
        support = [_rect_box(placed[r], SUPPORT_PAD) for r in lower]  # (o quarto em cima da varanda coberta também está apoiado)
        seed: dict[str, dict] = {}
        full: list[dict] = []                       # as escadas do pavimento de baixo que vencem o andar: chegam neste
        if li > 0:
            ups = [ln for ln in links if {rooms[ln["a"]]["level"], rooms[ln["b"]]["level"]} == {lid, level_ids[li - 1]}
                   and (ln["a"] in placed or ln["b"] in placed)]
            below_rise = rise.get(level_ids[li - 1]) or 0.0
            full = [c for c in kept_stairs if rooms[c["room"]]["level"] == level_ids[li - 1] and c["item"]["h"] >= STAIR_PIECE * below_rise]
            climbs = []
            for ln in ups:  # a escada de cada ligação: a do cômodo de baixo que vence o andar (ou a do vizinho, se ela foi contada lá)
                low = ln["a"] if ln["a"] in placed else ln["b"]
                mine = [c for c in kept_stairs if c["room"] == low] + [b for (rid, _i), b in dropped.items() if rid == low]
                mine = [c for c in mine if c["item"]["h"] >= STAIR_PIECE * below_rise]
                if mine:
                    climbs.append((ln, max(mine, key=lambda c: _stair_score(c, rooms))))
                    continue
                # a ligação sai de um cômodo sem escada nenhuma: ela foi descrita no vizinho (a caixa ao lado da sala) — a mais perto
                # da porta da ligação, ou do cômodo, se o croqui não disse onde ela fica
                near = {o for ln2 in links if low in (ln2["a"], ln2["b"]) for o in (ln2["a"], ln2["b"]) if o != low and rooms[o]["level"] == rooms[low]["level"]}
                wall, pos = (ln["a_wall"], ln["a_pos"]) if ln["a"] == low else (ln["b_wall"], ln["b_pos"])
                box = placed[low]
                if wall:
                    side = local_to_side(box["heading"], wall)
                    px, pz = wall_point(box, side, frac_to_offset(box, side, pos))
                    box = {"x": box["x"] + px, "z": box["z"] + pz, "w": 0.0, "d": 0.0}
                def far(c: dict, box: dict = box) -> float:
                    bx0, bz0, bx1, bz1 = c["box"]
                    return math.hypot(max(0.0, bx0 - box["x"] - box["w"], box["x"] - bx1), max(0.0, bz0 - box["z"] - box["d"], box["z"] - bz1))
                mine = [c for c in full if c["room"] in near]
                climbs.append((ln, min(mine, key=lambda c: (round(far(c), 2), -float(c["item"]["h"]))) if mine else None))
            taken: set[int] = set()
            for up, stair in sorted(climbs, key=lambda t: t[1] is None):
                below_id, above_id = (up["a"], up["b"]) if up["a"] in placed else (up["b"], up["a"])
                if above_id in seed or (stair is not None and id(stair) in taken):
                    continue
                # uma segunda escada que chega num cômodo que as portas já ligam ao primeiro vai com ele (a conferência depois do
                # encaixe avisa se ela chegar fora); o cômodo solto, sem porta para os outros daqui, nasce na chegada dela
                if seed and (stair is None or _reaches(above_id, set(seed), level_links)):
                    continue
                if stair is not None:
                    taken.add(id(stair))
                below, above = placed[below_id], rooms[above_id]
                # para onde olha quem chega, medido no vídeo: a virada desde que se entrou no cômodo da escada (no mesmo trecho
                # contínuo da medida — a escada de fora, entre paredes e borrada, é onde a grade escorrega 90°)
                low_id = below_id if stair is None else stair["room"]
                want, sure = _measured_want(traj, above_id, low_id, placed[low_id]["heading"])
                if stair is None:  # sem escada no croqui de baixo: o de cima fica centrado no cômodo de onde ela sobe
                    w, d = _dims(above, want or below["heading"])
                    seed[above_id] = {"x": below["x"] + (below["w"] - w) / 2, "z": below["z"] + (below["d"] - d) / 2, "w": w, "d": d,
                                      "heading": want or below["heading"]}
                    _traj_placed(traj, above_id, seed[above_id]["heading"])
                    warnings.append(f"{above['name']}: pus o pavimento de cima alinhado com {rooms[below_id]['name']} — confira a posição da escada.")
                else:
                    trusted = True
                    if want is not None and stair["lay"]["exit"] != want:
                        drawn = stair["lay"]["exit"]
                        if sure >= TRAJ_TURN and _turn_stair(stair, rooms, placed[stair["room"]], want, below_rise or None, links):
                            warnings.append(f"{rooms[stair['room']]['name']}: virei a escada {_quote(stair['item']['label'])} para ela chegar em "
                                            f"{above['name']} como o vídeo mostra (olhando para {_DIR_PT[want]}) — confira o desenho dela.")
                        else:
                            # a escada fica como desenhada — e quem sobe por ela sai olhando para onde ela chega: o cômodo de cima fica
                            # virado assim (virado como o vídeo, o patamar e o guarda-corpo do croqui dele ficavam de lado para o vão)
                            warnings.append(f"{above['name']}: o vídeo mostra quem chega pela escada olhando para {_DIR_PT[want]}, mas a escada "
                                            f"desenhada chega olhando para {_DIR_PT[drawn]} — fiquei com o desenho; confira para que lado ela vira.")
                            want, trusted = None, False
                    mine_wall, mine_pos = (up["b_wall"], up["b_pos"]) if up["b"] == above_id else (up["a_wall"], up["a_pos"])
                    doors = [(ln["a_wall"], ln["a_pos"], ln["width"] or 0.82) if ln["a"] == above_id else (ln["b_wall"], ln["b_pos"], ln["width"] or 0.82)
                             for ln in level_links if above_id in (ln["a"], ln["b"])]
                    doors += [(h["wall"], h["pos"], h["width"] or 0.9) for h in outside if h["room"] == above_id and h["kind"] != "janela"]
                    low_room = rooms[stair["room"]]
                    shaft = None
                    if _closed_shaft(above, up, stair["lay"], low_room):
                        shaft = _shaft_landing(above, stair["lay"], mine_wall, mine_pos, [dr for dr in doors if dr[0]], heading=want,
                                               under=placed[stair["room"]])
                    if shaft is not None:
                        rect, well = shaft, shaft.pop("well")
                    else:
                        rect, well = _landing(above, stair["lay"], mine_wall, mine_pos, [dr for dr in doors if dr[0]], heading=want,
                                              support=support if base else None), None
                    if any(_overlap(rect, other) > 1e-3 for other in seed.values()) or (well and any(_overlap(well, o) > 1e-3 for o in seed.values())):
                        continue  # a segunda chegada pisaria na primeira (duas escadas chegando juntas): vai pelas portas, com o aviso
                    grown = rect.pop("grown")
                    old = (above["W"], above["D"])
                    from_name = low_room["name"]
                    if well is not None:
                        # o poço fechado: um cômodo daqui, sobre a caixa, virado como o de baixo (o destaque dele fica na mesma parede)
                        well["heading"] = placed[stair["room"]]["heading"]
                        shaft_room = _shaft_room(low_room, above, well, well["heading"], used)
                        rooms[shaft_room["id"]] = shaft_room
                        ids.append(shaft_room["id"])
                        order.append(shaft_room["id"])
                        seed[shaft_room["id"]] = well
                        shafts[shaft_room["id"]] = stair["lay"]
                        strips.add(above_id)
                        _steer_off_shaft(level_links, above_id, rect, stair["lay"], well)
                        vlink = _shaft_link(shaft_room["id"], well, above_id, rect, stair["lay"])
                        links.append(vlink)
                        level_links.append(vlink)
                        accent = above.get("accent")
                        if low_room.get("accent") and isinstance(accent, dict) and mine_wall and _wall(accent.get("parede"), "fundo") == mine_wall:
                            # a cor que o croqui de cima põe na parede da chegada é a do poço, vista pelo vão: fica no poço
                            above["accent"] = None
                            warnings.append(f"{above['name']}: a cor de destaque que o croqui põe na parede da chegada é a do poço da escada, vista "
                                            f"pelo vão — ficou nas paredes do poço; confira.")
                    else:
                        _steer_back_doors(level_links, above_id, rect, stair["lay"], rect.pop("aisles"))
                    above["W"], above["D"] = (rect["w"], rect["d"]) if rect["heading"] in ("n", "s") else (rect["d"], rect["w"])
                    seed[above_id] = rect
                    _traj_placed(traj, above_id, rect["heading"], trusted)
                    landings[above_id] = stair["lay"]
                    if well is not None:
                        warnings.append(f"{above['name']}: a escada que sobe de {from_name} chega por um vão na parede, entre as paredes do poço dela "
                                        f"(fechei os lados do vão até o teto) — {above['name']} ficou à frente da chegada"
                                        + (f", aumentado de {old[0]:.1f} × {old[1]:.1f} m para {above['W']:.1f} × {above['D']:.1f} m para alcançar as portas"
                                           if grown else f", com {above['W']:.1f} × {above['D']:.1f} m") + "; confira.")
                    elif grown:
                        warnings.append(f"{above['name']}: aumentei de {old[0]:.1f} × {old[1]:.1f} m para {above['W']:.1f} × {above['D']:.1f} m, para caber "
                                        f"o vão da escada que sobe de {from_name} e o patamar de chegada — confira as medidas.")
                    else:
                        warnings.append(f"{above['name']}: pus o pavimento de cima onde chega a escada de {from_name} — confira.")
        solved = _solve_level(ids, rooms, level_links, warnings, seed, traj)
        relocated: set[str] = set()
        if base:
            relocated = _onto_support(ids, rooms, solved, level_links, support, set(seed), warnings, slide=(traj["used"] & set(ids)) - set(seed))
            for rid in sorted(set(landings) & set(seed) - strips):
                if _trim_landing(rid, solved[rid], landings[rid], level_links, outside, support):
                    rooms[rid]["W"], rooms[rid]["D"] = _dims({"W": solved[rid]["w"], "D": solved[rid]["d"]}, solved[rid]["heading"])
        arrived = (set(landings) | set(shafts)) & set(seed)  # a chegada da escada e o poço dela não saem do lugar
        _refine_level(ids, rooms, solved, [part for ln in level_links for part in _through(ln)], set(seed) or set(ids[:1]),
                      pinned=arrived | relocated, traj=traj)
        for a_id, b_id in _push_apart(ids, solved, arrived | relocated):
            if _unstick(a_id, b_id, rooms, solved, level_links, support if base else [], arrived, warnings):
                continue
            warnings.append(f"{rooms[a_id]['name']} e {rooms[b_id]['name']} ficaram um por cima do outro — separe os dois no editor.")
        _close_gaps(ids, solved, fixed=set(shafts) & set(ids))
        name = next(lv["name"] for lv in levels_out if lv["id"] == lid)
        for c in full:  # cada escada que vence o andar de baixo chega num cômodo daqui: logo depois da borda de chegada, há piso
            ex0, ez0, ex1, ez1 = c["lay"]["edge"]
            nx, nz = HEADING_VEC[c["lay"]["exit"]]
            px, pz = (ex0 + ex1) / 2 + nx * LANDING / 2, (ez0 + ez1) / 2 + nz * LANDING / 2
            if not any(p["x"] < px < p["x"] + p["w"] and p["z"] < pz < p["z"] + p["d"] for p in solved.values()):
                warnings.append(f"{rooms[c['room']]['name']}: a escada {_quote(c['item']['label'])} chega em {name} fora de qualquer cômodo — "
                                "confira onde ela fica e o cômodo onde ela chega.")
        for rid in ids:
            w0, d0 = _dims(rooms[rid], solved[rid]["heading"])
            if abs(solved[rid]["w"] / w0 - 1) > 0.25 or abs(solved[rid]["d"] / d0 - 1) > 0.25:
                warnings.append(f"{rooms[rid]['name']}: as medidas foram ajustadas para encaixar nos vizinhos "
                                f"(de {w0:.1f} × {d0:.1f} m para {solved[rid]['w']:.1f} × {solved[rid]['d']:.1f} m) — confira.")
        if base:
            _fill_over(ids, rooms, solved, [_rect_box(p, SUPPORT_PAD) for p in base], warnings, name)
            for rid in ids:
                if _covered(rooms[rid]) and _supported(solved[rid], support) < 0.5:
                    warnings.append(f"{rooms[rid]['name']}: ficou quase todo sem pavimento embaixo — confira onde ele fica.")
        placed.update(solved)
        # as escadas deste pavimento, já no lugar: a contada duas vezes sai; a que sobe dá o lugar do pavimento de cima
        found = [c for rid in ids for c in _stairs_of(rooms[rid], solved[rid], rise.get(lid))]
        passages: dict[frozenset, list[tuple[str, float, float]]] = {}  # o trecho de cada passagem, na parede do croqui
        for ln in level_links:
            side = local_to_side(solved[ln["a"]]["heading"], ln["a_wall"] or "fundo")
            mid = _door_axis(solved[ln["a"]], side, ln["a_pos"])
            half = (ln["width"] if ln["width"] >= 0.4 else {"vao": 1.4, "portao": 2.6}.get(ln["kind"], 0.82)) / 2
            passages.setdefault(frozenset((ln["a"], ln["b"])), []).append(("x" if side in ("n", "s") else "z", mid - half, mid + half))
        gone = _merge_stairs(found, rooms, passages, warnings)
        dropped.update(gone)
        kept_stairs.extend(c for c in found if (c["room"], c["idx"]) not in gone)

    min_x = min(p["x"] for p in placed.values())
    min_z = min(p["z"] for p in placed.values())
    for rid, p in placed.items():
        p["x"], p["z"] = round(p["x"] - min_x, 2), round(p["z"] - min_z, 2)
        p["w"], p["d"] = round(p["w"], 2), round(p["d"], 2)
        rooms[rid].update({"x": p["x"], "z": p["z"], "w": p["w"], "d": p["d"], "heading": p["heading"]})

    # --- aberturas
    openings: list[dict] = []
    for ln in [part for ln in links for part in _through(ln)]:
        a, b = rooms[ln["a"]], rooms[ln["b"]]
        if a["level"] != b["level"]:
            continue  # escada: fica só como ligação do percurso
        side = local_to_side(a["heading"], ln["a_wall"] or "fundo")
        seg = _shared(a, side, b)
        if seg is None:  # o encaixe final pôs os dois encostados por outra parede?
            for other in ("n", "l", "s", "o"):
                seg = _shared(a, other, b)
                if seg is not None:
                    side = other
                    break
        default_w = {"porta": 0.82, "vao": 1.4, "portao": 2.6}.get(ln["kind"], 0.82)
        width = ln["width"] if ln["width"] >= 0.4 else default_w
        if seg is None:
            warnings.append(f"A passagem entre {a['name']} e {b['name']} não encaixou (os dois não ficaram encostados) — arrume no editor.")
            continue
        lo, hi = seg
        width = min(width, hi - lo - 0.12)
        if width < 0.45:
            warnings.append(f"A passagem entre {a['name']} e {b['name']} ficou estreita demais e foi deixada de fora.")
            continue
        want = _door_axis(a, side, ln["a_pos"])
        if not ln.get("one_sided") and ln.get("b_wall") and local_to_side(b["heading"], ln["b_wall"]) == OPPOSITE[side]:
            want = (want + _door_axis(b, OPPOSITE[side], ln["b_pos"])) / 2  # os dois lados falaram: fica no meio do que disseram
        center = min(max(want, lo + width / 2 + 0.06), hi - width / 2 - 0.06)
        origin = a["x"] if side in ("n", "s") else a["z"]
        openings.append({**({"_through": True} if ln.get("through") else {}),
                         "kind": "vao" if ln["kind"] == "escada" else ln["kind"], "room": a["id"], "wall": side, "offset": center - origin, "width": width,
                         "height": ln.get("height"), "to": b["id"], "style": ln.get("style"), "label": ln.get("label"), "_lo": lo - origin, "_hi": hi - origin})
    main_set = False
    root_id = next((rid for rid in order if rid in rooms), None)
    outside.sort(key=lambda h: (h["room"] != root_id, not h["entry"], h["wall"] != "entrada"))
    for half in outside:
        room = rooms[half["room"]]
        side = local_to_side(room["heading"], half["wall"])
        kind = "vao" if half["kind"] == "escada" else half["kind"]
        width = half["width"] if half["width"] >= 0.4 else {"porta": 0.9, "vao": 1.4, "portao": 2.8}.get(kind, 0.9)
        is_main = not main_set and room["id"] == root_id
        main_set = main_set or is_main
        openings.append({"kind": kind, "room": room["id"], "wall": side, "offset": frac_to_offset(room, side, half["pos"]), "width": width,
                         "height": half.get("height"), "to": None, "style": half.get("style"), "main": is_main, "label": half.get("label")})
    if not main_set and root_id:  # ninguém falou da porta da rua: ela existe, no meio da parede de entrada do primeiro cômodo
        root = rooms[root_id]
        side = local_to_side(root["heading"], "entrada")
        if not any(o["room"] == root_id and o["wall"] == side for o in openings):
            openings.append({"kind": "portao" if root.get("outdoor") or root["type"] in ("garagem", "quintal", "jardim") else "porta", "room": root_id,
                             "wall": side, "offset": wall_len(root, side) / 2, "width": 0.0, "to": None, "main": True})
    # porta para fora só no trecho da parede que dá para fora: colada num cômodo coberto, ela abria para dentro do vizinho (para a
    # garagem aberta, o quintal ou o jardim, pode). Se a parede dita é toda do vizinho, a saída passa para outra parede de fora
    covered = [r for r in rooms.values() if not (r["outdoor"] if r["outdoor"] is not None else ROOM_TYPES[r["type"]][3])]
    for op in openings:
        if op["to"] is not None:
            continue
        room = rooms[op["room"]]
        width = op["width"] if op["width"] >= 0.4 else {"porta": 0.9, "vao": 1.4, "portao": 2.8}.get(op["kind"], 0.9)
        around = [r for r in covered if r["level"] == room["level"] and r["id"] != room["id"]]
        span = _exterior_span(room, op["wall"], around, op["offset"], width)
        if span is None:
            spot = _nearest_exit(room, op["wall"], op["offset"], width, around)
            if spot is not None:
                op["wall"], op["offset"], span = spot
                warnings.append(f"{room['name']}: {_KIND_PT[op['kind']]} para fora dava para dentro de outro cômodo — passou para outra parede; confira.")
        if span is not None:
            op["_lo"], op["_hi"] = span
    for half in windows:
        room = rooms[half["room"]]
        side = local_to_side(room["heading"], half["wall"])
        width = half["width"] if half["width"] >= 0.3 else 1.4
        want = frac_to_offset(room, side, half["pos"])
        around = [r for r in rooms.values() if r["level"] == room["level"] and r["id"] != room["id"] and "x" in r]
        closed = [r for r in around if _covered(r)]
        if not room.get("outdoor") and _exterior_span(room, side, closed, want, min(width, 0.6)) is None:
            # a parede inteira encosta num cômodo fechado (o quarto que o encaixe pôs ao lado do banheiro): a janela abria dentro dele,
            # em cima do box. Vai para a parede de fora mais perto (a janela que dá para a varanda, aberta, fica)
            spot = _nearest_exit(room, side, want, width, closed)
            if spot is not None:
                side, want = spot[0], spot[1]
                warnings.append(f"{room['name']}: a janela da parede {_WALL_PT[half['wall']]} dava para dentro de outro cômodo — passou para a parede "
                                f"{_WALL_PT.get(side_to_local(room['heading'], side), 'de fora')}; confira.")
        span = _exterior_span(room, side, around, want, width)
        openings.append({"kind": "janela", "room": room["id"], "wall": side, "offset": want, "width": width, "height": half.get("height"),
                         "sill": half.get("sill"), "to": None, "style": half.get("style"), "label": half.get("label"),
                         **({"_lo": span[0], "_hi": span[1]} if span else {})})
    _merge_through(openings)
    _merge_windows(openings, rooms)
    feet: dict[str, list[tuple]] = {}
    for c in kept_stairs:
        if rooms[c["room"]]["level"] in rise:  # (só a que sobe para outro pavimento)
            feet.setdefault(c["room"], []).append([(f[0] - min_x, f[1] - min_z, f[2] - min_x, f[3] - min_z) for f in c["lay"]["foot"]])
    _doors_to_stair_feet(openings, rooms, feet)
    _doors_off_wells(openings, rooms, {rid: (lay["box"][0] - min_x, lay["box"][1] - min_z, lay["box"][2] - min_x, lay["box"][3] - min_z)
                                       for rid, lay in landings.items()}, skip=set(shafts))
    for op in openings:
        if not op.get("width") or op["width"] < 0.3:
            op["width"] = {"porta": 0.82, "janela": 1.4, "vao": 1.4, "portao": 2.8}[op["kind"]]
    by_wall: dict[tuple[str, str], list[dict]] = {}
    for op in openings:
        by_wall.setdefault((op["room"], op["wall"]), []).append(op)
    for (rid, side), ops in by_wall.items():
        for lost in _fit_openings(ops, wall_len(rooms[rid], side)):
            warnings.append(f"{rooms[rid]['name']}: {_KIND_PT[lost['kind']]} não coube na parede e ficou de fora — confira no editor.")
    openings = [op for ops in by_wall.values() for op in ops]

    # --- móveis (sem a escada que foi contada duas vezes; no cômodo onde uma escada chega, nada no vão nem no patamar dela)
    items: list[dict] = []
    used_items: set[str] = set()
    climbing = []  # as escadas como vão ficar (o encaixe não as move): o vão delas lá em cima já se sabe antes dos móveis de lá
    for room in rooms.values():
        for i, raw in enumerate(room["items"]):
            it = _item_from(raw, room, set(), rise.get(room["level"])) if (room["id"], i) not in dropped else None
            if it is not None and it["type"] == "escada" and not it.get("on_raw"):
                _clamp_item(it, room)
                climbing.append((_plan_stair(it), room))
    elevation = {lv["id"]: float(lv["elevation"]) for lv in levels_out}
    for room in rooms.values():
        if room["fence"] not in FENCE_H and not _covered(room) and elevation.get(room["level"], 0.0) > 0.5:
            room["fence"] = "grade"  # a varanda lá em cima tem guarda-corpo, não o muro de 1,8 m da rua (dela se vê a rua e o carro)
    for room in rooms.values():
        mine = [it for it in (_item_from(raw, room, used_items, rise.get(room["level"])) for i, raw in enumerate(room["items"])
                              if (room["id"], i) not in dropped) if it is not None]
        touching: list[tuple[dict, str, float]] = []
        for op in openings:
            if op["room"] == room["id"]:
                touching.append((op, op["wall"], op["offset"]))
            elif op.get("to") == room["id"]:
                owner = rooms[op["room"]]
                side = OPPOSITE[op["wall"]]
                gx, gz = wall_point(owner, op["wall"], op["offset"])
                touching.append((op, side, (owner["x"] + gx - room["x"]) if side in ("n", "s") else (owner["z"] + gz - room["z"])))
        holes = _stair_wells(room, climbing, elevation)
        mine = _stair_railings(mine, room, holes, warnings)
        mine = _fence_railings(mine, room, _facade(room, [r for r in rooms.values() if r is not room and r["level"] == room["level"] and _covered(r)]), warnings)
        _relax_items(mine, room, _door_zones(room, touching), holes + _stair_feet([it for it, low in climbing if low is room]))
        _stack_items(mine)
        _ground_loose(mine)
        _hold_up(mine, room, touching, _facade(room, [r for r in rooms.values() if r is not room and r["level"] == room["level"] and _covered(r)]))
        items.extend(mine)

    plan_rooms = []
    for rid in order:
        room = rooms[rid]
        accent = None
        if isinstance(room["accent"], dict) and room["accent"].get("cor"):
            accent = {"side": local_to_side(room["heading"], _wall(room["accent"].get("parede"), "fundo")), "color": room["accent"].get("cor")}
        plan_rooms.append({"id": room["id"], "name": room["name"], "type": room["type"], "level": room["level"], "x": room["x"], "z": room["z"],
                           "w": room["w"], "d": room["d"], "h": room["h"], "heading": room["heading"],
                           **({"outdoor": room["outdoor"]} if room["outdoor"] is not None else {}),
                           "floor": room["floor"], "wall": {"color": room["wall"]["color"], "accent": accent}, "ceiling": room["ceiling"],
                           "fence": room["fence"], "frames": room["frames"], "times": room["times"], "notes": room["notes"], "confidence": room["confidence"]})
    return normalize_plan({
        "name": sketch.get("nome"), "levels": levels_out, "rooms": plan_rooms, "openings": openings, "items": items, "path": path,
        "meta": {"warnings": list(dict.fromkeys(warnings)), "summary": sketch.get("resumo")},
    })


# ----------------------------------------------------------------------------- um cômodo de volta ao croqui (ajustes por texto)
def _room_openings(plan: dict, room: dict) -> list[tuple[dict, str, float, str | None]]:
    """As aberturas que tocam o cômodo: (abertura, parede do cômodo, offset nessa parede, cômodo do outro lado)."""
    rooms = {r["id"]: r for r in plan.get("rooms") or []}
    out = []
    for op in plan.get("openings") or []:
        if op["room"] == room["id"]:
            out.append((op, op["wall"], float(op["offset"]), op.get("to")))
        elif op.get("to") == room["id"] and op["room"] in rooms:
            owner = rooms[op["room"]]
            side = OPPOSITE[op["wall"]]
            gx, gz = wall_point(owner, op["wall"], float(op["offset"]))
            off = (owner["x"] + gx - room["x"]) if side in ("n", "s") else (owner["z"] + gz - room["z"])
            out.append((op, side, off, op["room"]))
    return out


def room_to_sketch(plan: dict, room_id: str) -> dict:
    """O cômodo da planta escrito como o modelo de visão o escreve (de quem entra) — é o que ele recebe para corrigir."""
    from .schema import offset_to_frac, point_to_local, side_to_local

    room = next(r for r in plan["rooms"] if r["id"] == room_id)
    heading = room["heading"]
    big, deep = (room["w"], room["d"]) if heading in ("n", "s") else (room["d"], room["w"])
    sketch: dict = {"id": room["id"], "nome": room["name"], "tipo": room["type"], "largura": big, "profundidade": deep, "pe_direito": room["h"],
                    "piso": {"material": room["floor"]["material"], "cor": room["floor"].get("color")}, "paredes": {"cor": room["wall"]["color"]},
                    "aberturas": [], "moveis": []}
    accent = room["wall"].get("accent")
    if accent:
        sketch["paredes"]["destaque"] = {"parede": side_to_local(heading, accent["side"]), "cor": accent["color"]}
    for op, side, off, other in _room_openings(plan, room):
        local = side_to_local(heading, side) or "fundo"
        entry = {"tipo": op["kind"], "parede": local, "posicao": round(_wall_frac(local, offset_to_frac(room, side, off)), 3), "largura": op["width"]}
        if op["kind"] == "janela":
            entry.update({"altura": op["height"], "peitoril": op["sill"]})
        else:
            entry["leva_a"] = other or "rua"
        if op.get("style"):
            entry["estilo"] = op["style"]
        sketch["aberturas"].append(entry)
    for it in plan.get("items") or []:
        if it["room"] != room_id:
            continue
        kind = CATALOG[it["type"]]
        entry = {"id": it["id"], "tipo": it["type"], "descricao": it["label"], "largura": it["w"], "profundidade": it["d"], "altura": it["h"]}
        for src, dst in (("color", "cor"), ("color2", "cor2"), ("details", "detalhes"), ("seats", "lugares"), ("material", "material")):
            if it.get(src):
                entry[dst] = it[src]
        if it.get("on"):
            entry["sobre"] = it["on"]
            sketch["moveis"].append(entry)
            continue
        hx, hz = footprint(it)
        gaps = {"o": it["x"] - hx, "l": room["w"] - it["x"] - hx, "n": it["z"] - hz, "s": room["d"] - it["z"] - hz}
        side = it.get("wall") or min(gaps, key=gaps.get)
        if kind.mount == "parede" or it.get("y"):
            entry["altura_do_chao"] = it.get("y", 0.0)
        # perto de uma parede só vira "encostado nela" se estiver de costas para ela: o carro de frente para o fundo da garagem
        # ou a árvore no canto do quintal ficam soltos (com `voltado_para`), senão a ida e volta pelo croqui os giraria
        backed = abs((float(it.get("rot") or 0.0) - inward_rot(side) + 180.0) % 360.0 - 180.0) < 1.0
        if kind.mount != "teto" and (it.get("wall") or (gaps[side] <= 0.25 and backed)):
            local = side_to_local(heading, side) or "fundo"
            along = it["x"] if side in ("n", "s") else it["z"]
            entry.update({"parede": local, "posicao": round(_wall_frac(local, offset_to_frac(room, side, along)), 3),
                          "afastamento": round(max(0.0, gaps[side] - WALL_T), 2)})
        else:
            fx, fy = point_to_local(room, it["x"], it["z"])
            faces = {0: "s", 90: "l", 180: "n", 270: "o"}[int(round(float(it.get("rot") or 0.0) / 90.0)) % 4 * 90]
            entry.update({"parede": "centro", "posicao_x": round(fx, 3), "posicao_y": round(fy, 3), "voltado_para": side_to_local(heading, faces)})
        sketch["moveis"].append(entry)
    return sketch


def apply_room_sketch(plan: dict, room_id: str, sketch: dict) -> dict:
    """Aplica o croqui corrigido de UM cômodo sobre a planta: móveis e janelas são trocados pelos do croqui; portas mudam de
    lugar na parede que os dois cômodos dividem; o resto da casa não é tocado. Devolve a planta nova (normalizada)."""
    import copy

    from .schema import SIDES, side_to_local

    plan = copy.deepcopy(plan)
    rooms = {r["id"]: r for r in plan["rooms"]}
    room = rooms[room_id]
    warnings = list((plan.get("meta") or {}).get("warnings") or [])
    sketch = sketch if isinstance(sketch, dict) else {}
    heading = room["heading"]
    old_name = room["name"]
    if text(sketch.get("nome"), 60):
        room["name"] = text(sketch.get("nome"), 60)
    if sketch.get("tipo"):
        room["type"] = resolve_room_type(sketch.get("tipo"))
    big, deep = num(sketch.get("largura"), 0.0, 0.0, 30.0), num(sketch.get("profundidade"), 0.0, 0.0, 30.0)
    levels = {lv["id"]: float(lv.get("elevation") or 0.0) for lv in plan.get("levels") or []}
    alias = {r["id"]: r["id"] for r in plan["rooms"]} | {norm_key(r["name"]): r["id"] for r in plan["rooms"]}
    below = [(it, rooms[it["room"]]) for it in plan["items"] if it["type"] == "escada" and not it.get("on") and it["room"] in rooms and it["room"] != room_id]
    landed = _arrivals_in(room, below, levels) if big >= 0.8 and deep >= 0.8 else []

    def lands_here(lay: dict) -> bool:
        ex0, ez0, ex1, ez1 = lay["edge"]
        nx, nz = HEADING_VEC[lay["exit"]]
        px, pz = (ex0 + ex1) / 2 + nx * LANDING / 2, (ez0 + ez1) / 2 + nz * LANDING / 2
        return room["x"] < px < room["x"] + room["w"] and room["z"] < pz < room["z"] + room["d"]

    # o cômodo de chegada é o que tem o piso logo depois da borda de chegada (a conta da montagem): o banheiro que só encosta na
    # caixa da escada não é refeito. E o croqui que volta com as mesmas medidas (o "Ajustar com palavras" que só mexeu nos móveis)
    # não tira o cômodo do lugar — refeito do zero, ele perdia o que a montagem acertou depois (paredes em comum, portas)
    now_big, now_deep = (room["w"], room["d"]) if heading in ("n", "s") else (room["d"], room["w"])
    landed = [(lay, low) for lay, low in landed if lands_here(lay)]
    shaft_lay = landed[0][0] if landed else None
    shaft = _shaft_of(plan, room, shaft_lay) if landed else None
    if landed and abs(big - now_big) <= 0.05 and abs(deep - now_deep) <= 0.05:
        landed = []  # (e o `elif` de baixo deixa as medidas como estão)
    if landed:
        # o cômodo onde a escada chega: o modelo mede de novo só o patamar — refeito como na montagem (`_landing`), com as medidas
        # novas, cobrindo a caixa da escada e com o patamar à frente; a escada não sai do lugar, e o cômodo fica onde estava ao
        # longo da borda de chegada
        lay, low = landed[0]
        back = OPPOSITE[lay["exit"]]
        ex0, ez0, ex1, ez1 = lay["edge"]
        t_arr, t0, wide = ((ez0 + ez1) / 2, room["z"], room["d"]) if lay["exit"] in ("l", "o") else ((ex0 + ex1) / 2, room["x"], room["w"])
        g = min(1.0, max(0.0, (t_arr - t0) / wide))
        doors = []
        for raw in seq(sketch.get("aberturas")):
            if not isinstance(raw, dict) or _kind(raw.get("tipo")) == "janela":
                continue
            dest = str(raw.get("leva_a") or "")
            target = alias.get(dest) or alias.get(slug(dest, "")) or alias.get(norm_key(dest))
            if target is not None and rooms[target].get("level") != room.get("level"):
                continue  # por onde a escada sobe (o percurso), não porta na parede
            local = _wall(raw.get("parede"), "fundo")
            local = "fundo" if local == "centro" else local
            doors.append((local, _wall_frac(local, _frac(raw.get("posicao"))), num(raw.get("largura"), 0.0, 0.0, 12.0) or 0.82, target))
        under = [_rect_box(r, SUPPORT_PAD) for r in plan["rooms"] if r.get("level") == low.get("level") and _covered(r)]
        probe = {"W": big, "D": deep, "items": [m for m in seq(sketch.get("moveis")) if isinstance(m, dict)]}
        link_wall, link_pos = side_to_local(heading, back), g if back in ("n", "l") else 1.0 - g
        rect = None
        if shaft is not None:  # a escada sobe num poço fechado: o cômodo fica à frente dele, como na montagem
            rect = _shaft_landing(probe, lay, link_wall, link_pos, [dr[:3] for dr in doors if dr[3] != shaft["id"]], heading=heading, under=low)
            if rect is not None:
                well = rect.pop("well")
                shaft.update({k: round(well[k], 2) for k in ("x", "z", "w", "d")})
        if rect is None:
            shaft = None
            rect = _landing(probe, lay, link_wall, link_pos, [dr[:3] for dr in doors], heading=heading, support=under or None)
        # a parede que tem porta para um vizinho do mesmo pavimento fica onde está (senão a porta perde a parede em comum)
        x0, z0, x1, z1 = _rect_box(rect)
        for _op, side, _off, other in _room_openings(plan, room):
            if other is None or other not in rooms or rooms[other].get("level") != room.get("level"):
                continue
            if side == "o":
                x0 = room["x"]
            elif side == "l":
                x1 = room["x"] + room["w"]
            elif side == "n":
                z0 = room["z"]
            else:
                z1 = room["z"] + room["d"]
        rect.update(x=x0, z=z0, w=max(0.8, x1 - x0), d=max(0.8, z1 - z0))
        room.update({k: round(rect[k], 2) for k in ("x", "z", "w", "d")})
        if shaft is not None:
            big_now, deep_now = (room["w"], room["d"]) if heading in ("n", "s") else (room["d"], room["w"])
            warnings = [w for w in warnings if not (w.startswith(f"{old_name}: a escada que sobe de ") and "poço" in w)]
            warnings.append(f"{room['name']}: a escada que sobe de {low['name']} chega por um vão na parede, entre as paredes do poço dela "
                            f"(fechei os lados do vão até o teto) — {room['name']} ficou à frente da chegada"
                            + (f", aumentado de {big:.1f} × {deep:.1f} m para {big_now:.1f} × {deep_now:.1f} m para alcançar as portas"
                               if rect["grown"] else f", com {big_now:.1f} × {deep_now:.1f} m") + "; confira.")
        elif rect["grown"]:
            big_now, deep_now = (room["w"], room["d"]) if heading in ("n", "s") else (room["d"], room["w"])
            warnings = [w for w in warnings if not (w.startswith(f"{old_name}: aumentei de ") and "vão da escada" in w)]
            warnings.append(f"{room['name']}: aumentei de {big:.1f} × {deep:.1f} m para {big_now:.1f} × {deep_now:.1f} m, para caber o vão da "
                            f"escada que sobe de {low['name']} e o patamar de chegada — confira as medidas.")
    elif big >= 0.8 and deep >= 0.8:
        room["w"], room["d"] = (big, deep) if heading in ("n", "s") else (deep, big)
    if sketch.get("pe_direito"):
        room["h"] = num(sketch.get("pe_direito"), room["h"], 2.1, 6.0)
        if room["type"] == "escada":  # a caixa de escada refeita volta ao pé-direito do pavimento, como na montagem
            room["h"] = min(room["h"], _typical_h([r for r in plan["rooms"] if r.get("level") == room.get("level")]))
    piso = sketch.get("piso") if isinstance(sketch.get("piso"), dict) else {}
    if piso.get("material") or piso.get("cor"):
        room["floor"] = {"material": piso.get("material") or room["floor"]["material"], "color": piso.get("cor") or room["floor"].get("color")}
    paredes = sketch.get("paredes") if isinstance(sketch.get("paredes"), dict) else {}
    if paredes.get("cor"):
        room["wall"]["color"] = paredes["cor"]
    if "destaque" in paredes:
        dq = paredes.get("destaque")
        room["wall"]["accent"] = ({"side": local_to_side(heading, _wall(dq.get("parede"), "fundo")), "color": dq.get("cor")}
                                  if isinstance(dq, dict) and dq.get("cor") else None)
        accent = room["wall"]["accent"]
        if shaft is not None and accent and accent["side"] == OPPOSITE[shaft_lay["exit"]] and (shaft.get("wall") or {}).get("accent"):
            room["wall"]["accent"] = None  # a cor da parede da chegada é a do poço, vista pelo vão (como na montagem)

    # --- aberturas. Um croqui sem a lista (resposta pela metade, ou um número no lugar dela) não fala das aberturas: as do cômodo
    # ficam como estão — antes, todas as portas dele sumiam e o cômodo se soltava da casa
    said = sketch.get("aberturas")
    touching = _room_openings(plan, room) if isinstance(said, list) else []
    keep = [op for op in plan["openings"] if not any(op is t[0] for t in touching)]
    doors_left = [t for t in touching if t[0]["kind"] != "janela"]
    for raw in seq(said):
        if not isinstance(raw, dict):
            continue
        kind = _kind(raw.get("tipo"))
        local = _wall(raw.get("parede"), "fundo")
        local = "fundo" if local == "centro" else local
        side = local_to_side(heading, local)
        pos = _wall_frac(local, _frac(raw.get("posicao")))
        width = num(raw.get("largura"), 0.0, 0.0, 12.0)
        if kind == "janela":
            keep.append({"kind": "janela", "room": room_id, "wall": side, "offset": frac_to_offset(room, side, pos), "width": width or 1.4,
                         "height": raw.get("altura"), "sill": raw.get("peitoril"), "to": None, "style": raw.get("estilo")})
            continue
        dest = str(raw.get("leva_a") or "")
        target = alias.get(dest) or alias.get(slug(dest, "")) or alias.get(norm_key(dest))
        target = target if target != room_id else None
        if target is not None and rooms[target].get("level") != room.get("level"):
            continue  # a escada para o outro pavimento (o cômodo de chegada diz por onde se sobe): é ligação do percurso, não porta
        kind = "vao" if kind == "escada" else kind
        match = next((t for t in doors_left if t[3] == target), None)
        if match is not None:
            doors_left.remove(match)
        if target is None:  # saída para fora: fica na parede dita
            old = match[0] if match else {}
            keep.append({**old, "kind": kind, "room": room_id, "wall": side, "offset": frac_to_offset(room, side, pos),
                         "width": width or old.get("width") or 0.9, "to": None, "style": raw.get("estilo") or old.get("style")})
            continue
        other = rooms[target]
        seg_side = next((s for s in ([side] + [s for s in SIDES if s != side]) if _shared(room, s, other) is not None), None)
        if seg_side is None:
            warnings.append(f"{room['name']}: não há parede em comum com {other['name']} para pôr a passagem — arraste os cômodos no editor.")
            continue
        lo, hi = _shared(room, seg_side, other)
        old = match[0] if match else {}
        w = min(width or old.get("width") or 0.82, hi - lo - 0.12)
        if w < 0.45:
            continue
        want = _door_axis(room, seg_side, pos) if seg_side == side else (lo + hi) / 2
        center = min(max(want, lo + w / 2 + 0.06), hi - w / 2 - 0.06)
        origin = room["x"] if seg_side in ("n", "s") else room["z"]
        keep.append({**{k: v for k, v in old.items() if k in ("id", "hinge", "label", "main", "height")}, "kind": kind, "room": room_id, "wall": seg_side,
                     "offset": center - origin, "width": w, "to": target, "style": raw.get("estilo") or old.get("style")})
    for lay_s, _low in _arrivals_in(room, below, levels):  # o vão por onde a escada do poço chega aqui não some com o croqui novo
        shaft_r = _shaft_of(plan, room, lay_s)
        if shaft_r is None:
            continue
        keep = [op for op in keep if {op["room"], op.get("to")} != {room_id, shaft_r["id"]}]
        ln = _shaft_link(shaft_r["id"], shaft_r, room_id, room, lay_s)
        side = lay_s["exit"]
        if _shared(shaft_r, side, room) is not None:
            keep.append({"kind": "vao", "room": shaft_r["id"], "wall": side, "offset": frac_to_offset(shaft_r, side, ln["a_pos"]), "width": ln["width"],
                         "to": room_id, "label": ln["label"]})
    plan["openings"] = keep

    # --- móveis (sem a lista no croqui, os do cômodo ficam; uma lista vazia, sim, tira todos)
    if isinstance(sketch.get("moveis"), list):
        others = [it for it in plan["items"] if it["room"] != room_id]
        used = {it["id"] for it in others}
        rise = _rises(plan.get("levels") or []).get(room.get("level"))
        mine = [it for it in (_item_from(raw, room, used, rise) for raw in sketch["moveis"] if isinstance(raw, dict)) if it is not None]
        own = []  # a escada que o modelo pôs duas vezes no mesmo lugar vira uma, como na montagem
        for i, it in enumerate(mine):
            if it["type"] == "escada" and not it.get("on_raw"):
                probe = {**it}
                _clamp_item(probe, room)
                own.append({"room": room_id, "idx": i, "item": it, "plan": _plan_stair(probe),
                            "box": stair_arrival(_plan_stair(probe), (room["x"], room["z"]))["box"]})
        gone = _merge_stairs(own, rooms, {}, warnings)
        mine = [it for i, it in enumerate(mine) if (room_id, i) not in gone]
        stairs_below = [(it, rooms[it["room"]]) for it in others if it["type"] == "escada" and not it.get("on") and it["room"] in rooms]
        holes = _stair_wells(room, stairs_below, levels)
        mine = _stair_railings(mine, room, holes, warnings)
        feet = _stair_feet([c["plan"] for c in own if (room_id, c["idx"]) not in gone])
        before = {it["id"]: it for it in plan["items"] if it["room"] == room_id}  # o que o croqui devolveu como estava não cede
        kept = {id(it) for it in mine if it["id"] in before and before[it["id"]]["type"] == it["type"]
                and all(abs(float(before[it["id"]][k]) - float(it[k])) <= 0.011 for k in ("x", "z", "w", "d", "h"))
                and abs((float(before[it["id"]]["rot"]) - float(it["rot"]) + 180.0) % 360.0 - 180.0) < 0.5}
        _relax_items(mine, room, _door_zones(room, [(op, side, off) for op, side, off, _other in _room_openings(plan, room)]), holes + feet, kept)
        _stack_items(mine)
        _ground_loose(mine)
        _hold_up(mine, room, [(op, side, off) for op, side, off, _other in _room_openings(plan, room)],
                 _facade(room, [r for r in plan["rooms"] if r is not room and r.get("level") == room.get("level") and _covered(r)]))
        plan["items"] = others + mine
    plan.setdefault("meta", {})["warnings"] = list(dict.fromkeys(warnings))
    return normalize_plan(plan)
