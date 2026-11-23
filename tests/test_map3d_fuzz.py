"""Casa 3D — a montagem (`map3d/layout.py`) posta à prova com casas aleatórias de planta conhecida.

Cada casa é um retângulo cortado em cômodos; dela sai o croqui que um modelo de visão perfeito escreveria (cômodo a cômodo,
"de quem entra", portas declaradas dos dois lados) e, em seguida, o mesmo croqui com o erro que um modelo de verdade comete:
medidas ±10%, posição das portas ±5% da parede, portas que só um dos lados menciona. O que se cobra da montagem:

- croqui perfeito → a planta de volta, exata;
- croqui com erro → uma casa parecida (IoU médio dos cômodos, depois de alinhar as duas plantas), sem cômodos se pisando,
  e toda passagem que ela abrir tem de estar numa parede que os dois cômodos realmente dividem.

Os números mínimos têm folga sobre o que a montagem faz hoje: servem para pegar regressão, não para apertar o parafuso.
"""

import random
import statistics

from brain.map3d.layout import _overlap, _wall_frac, assemble
from brain.map3d.schema import OPPOSITE, offset_to_frac, opening_xz, side_to_local


def _split(rect, n, rng):
    """Corta o retângulo em até `n` cômodos (cortes de ponta a ponta, nenhum cômodo com menos de 1,7 m)."""
    rooms = [rect]
    for _ in range(200):
        if len(rooms) >= n:
            break
        i = max(range(len(rooms)), key=lambda k: rooms[k][2] * rooms[k][3] * rng.uniform(0.6, 1.4))
        x, z, w, d = rooms[i]
        if w >= d and w >= 3.4 or (d < 3.4 <= w):
            c = round(rng.uniform(1.7, w - 1.7) * 10) / 10
            rooms[i:i + 1] = [(x, z, c, d), (x + c, z, w - c, d)]
        elif d >= 3.4:
            c = round(rng.uniform(1.7, d - 1.7) * 10) / 10
            rooms[i:i + 1] = [(x, z, w, c), (x, z + c, w, d - c)]
        else:
            break
    return rooms


def _shared(a, b):
    """(lado de a, início, fim) do trecho de parede que a e b dividem, ou None."""
    ax, az, aw, ad = a
    bx, bz, bw, bd = b
    for side, line_a, line_b, lo, hi in (("l", ax + aw, bx, max(az, bz), min(az + ad, bz + bd)), ("o", ax, bx + bw, max(az, bz), min(az + ad, bz + bd)),
                                         ("s", az + ad, bz, max(ax, bx), min(ax + aw, bx + bw)), ("n", az, bz + bd, max(ax, bx), min(ax + aw, bx + bw))):
        if abs(line_a - line_b) < 1e-6 and hi - lo >= 1.3:
            return side, lo, hi
    return None


def make_house(rng, n_rooms):
    """Uma casa de verdade: (retângulos, ids, cômodo da entrada, para onde se anda ao entrar em cada um, ordem da visita, portas)."""
    width, depth = round(rng.uniform(7, 13), 1), round(rng.uniform(6, 11), 1)
    rects = _split((0.0, 0.0, width, depth), n_rooms, rng)
    ids = [f"c{i}" for i in range(len(rects))]
    root = rng.choice([i for i, r in enumerate(rects) if abs(r[1] + r[3] - depth) < 1e-6])  # a entrada é pela frente (sul)
    adj = {}
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            seg = _shared(rects[i], rects[j])
            if seg:
                adj[(i, j)] = seg
    heading, order, doors, queue = {root: "n"}, [root], [], [root]
    while queue:  # o passeio: de cada cômodo, entra nos vizinhos ainda não visitados
        i = queue.pop(0)
        around = [(b if a == i else a, (a, b)) for (a, b) in adj if i in (a, b)]
        rng.shuffle(around)
        for j, key in around:
            if j in heading:
                continue
            side, lo, hi = adj[key]
            side = side if key[0] == i else OPPOSITE[side]
            doors.append((i, j, side, rng.uniform(lo + 0.6, hi - 0.6)))
            heading[j] = side
            order.append(j)
            queue.append(j)
    for key, (side, lo, hi) in adj.items():  # algumas portas a mais fecham ciclos
        if rng.random() < 0.25 and not any({a, b} == set(key) for a, b, _s, _c in doors):
            doors.append((key[0], key[1], side, rng.uniform(lo + 0.6, hi - 0.6)))
    return rects, ids, root, heading, order, doors


def sketch_of(house, rng, noise_dim=0.0, noise_pos=0.0, drop=0.0):
    """O croqui que o modelo escreveria dessa casa, com erro nas medidas, nas posições e portas ditas por um lado só."""
    rects, ids, root, heading, order, doors = house
    rooms = {}
    for i in order:
        _x, _z, w, d = rects[i]
        wide, deep = (w, d) if heading[i] in ("n", "s") else (d, w)
        rooms[i] = {"id": ids[i], "nome": f"Cômodo {i}", "tipo": "quarto", "largura": round(wide * (1 + rng.gauss(0, noise_dim)), 2),
                    "profundidade": round(deep * (1 + rng.gauss(0, noise_dim)), 2), "entrada": {"de": "rua"}, "aberturas": [], "moveis": []}

    def declare(i, side, along, to, entry=False):
        x, z, w, d = rects[i]
        local = side_to_local(heading[i], side)
        frac = offset_to_frac({"x": x, "z": z, "w": w, "d": d}, side, along - (x if side in ("n", "s") else z))
        pos = min(0.97, max(0.03, _wall_frac(local, frac) + rng.gauss(0, noise_pos)))
        rooms[i]["aberturas"].append({"tipo": "porta", "parede": local, "posicao": round(pos, 3), "largura": 0.8, "leva_a": to, **({"e_entrada": True} if entry else {})})

    x, _z, w, _d = rects[root]
    declare(root, "s", x + w / 2, "rua", True)
    entered = set()
    for a, b, side, along in doors:
        tree = heading.get(b) == side and b not in entered and b != root and order.index(a) < order.index(b)
        if tree:
            entered.add(b)
            rooms[b]["entrada"] = {"de": ids[a]}
        if tree or rng.random() >= drop:
            declare(a, side, along, ids[b])
        if tree or rng.random() >= drop:
            declare(b, OPPOSITE[side], along, ids[a], entry=tree)
    return {"nome": "casa de teste", "comodos": [rooms[i] for i in order], "percurso": [ids[i] for i in order]}


def _iou(a, b):
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iz = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return ix * iz / (a[2] * a[3] + b[2] * b[3] - ix * iz)


def survey(n, seed=7, **noise):
    """Monta `n` casas e mede: IoU médio, casas com cômodos se pisando, portas pedidas, portas perdidas, avisos por casa."""
    rng = random.Random(seed)
    ious, overlapping, wanted, lost, warnings = [], 0, 0, 0, 0
    for _ in range(n):
        house = make_house(rng, rng.randint(4, 10))
        rects, ids, _root, _heading, order, doors = house
        plan = assemble(sketch_of(house, rng, **noise))
        rooms = {r["id"]: r for r in plan["rooms"]}
        assert set(rooms) == set(ids)
        got = {rid: (r["x"], r["z"], r["w"], r["d"]) for rid, r in rooms.items()}
        # alinha as duas plantas pela média dos centros: o que importa é a forma da casa, não onde caiu a origem
        dx = statistics.mean(got[ids[i]][0] + got[ids[i]][2] / 2 - rects[i][0] - rects[i][2] / 2 for i in order)
        dz = statistics.mean(got[ids[i]][1] + got[ids[i]][3] / 2 - rects[i][1] - rects[i][3] / 2 for i in order)
        ious.append(statistics.mean(_iou((got[ids[i]][0] - dx, got[ids[i]][1] - dz, got[ids[i]][2], got[ids[i]][3]), rects[i]) for i in order))
        listed = plan["rooms"]
        overlapping += any(_overlap(a, b) > 1e-3 for k, a in enumerate(listed) for b in listed[k + 1:])
        want = {frozenset((ids[a], ids[b])) for a, b, _s, _c in doors}
        have = {frozenset((o["room"], o["to"])) for o in plan["openings"] if o["to"]}
        wanted += len(want)
        lost += len(want - have)
        warnings += len(plan["meta"]["warnings"])
        for o in plan["openings"]:  # passagem aberta = parede dividida de verdade: o ponto dela está na borda dos DOIS cômodos
            if not o["to"]:
                continue
            a, b = rooms[o["room"]], rooms[o["to"]]
            px, pz = opening_xz(a, o)
            on_edge = min(abs(px - b["x"]), abs(px - b["x"] - b["w"]), abs(pz - b["z"]), abs(pz - b["z"] - b["d"])) < 0.05
            inside = b["x"] - 0.05 <= px <= b["x"] + b["w"] + 0.05 and b["z"] - 0.05 <= pz <= b["z"] + b["d"] + 0.05
            assert on_edge and inside, f"passagem {o['id']} fora da parede de {b['id']}"
            half = o["width"] / 2  # e cabe inteira no trecho em que os dois se encostam
            lo, hi = (max(a["x"], b["x"]), min(a["x"] + a["w"], b["x"] + b["w"])) if o["wall"] in ("n", "s") else (max(a["z"], b["z"]), min(a["z"] + a["d"], b["z"] + b["d"]))
            along = px if o["wall"] in ("n", "s") else pz
            assert lo - 0.03 <= along - half and along + half <= hi + 0.03, f"passagem {o['id']} mais larga que a parede dividida"
    return {"iou": statistics.mean(ious), "overlapping": overlapping, "wanted": wanted, "lost": lost, "warnings": warnings / n}


def test_perfect_sketch_gives_the_house_back():
    got = survey(60)
    assert got["iou"] > 0.99 and got["overlapping"] == 0 and got["lost"] == 0 and got["warnings"] == 0


def test_small_measuring_errors_barely_move_the_house():
    got = survey(60, noise_dim=0.05)
    assert got["iou"] > 0.88 and got["overlapping"] == 0 and got["lost"] <= 0.03 * got["wanted"]


def test_realistic_errors_still_give_a_recognizable_house():
    """±10% nas medidas e ±5% na posição das portas: o erro é repartido pela casa (mínimos quadrados), não acumulado."""
    got = survey(80, noise_dim=0.10, noise_pos=0.05)
    assert got["iou"] > 0.74, got
    assert got["overlapping"] <= 2 and got["lost"] <= 0.06 * got["wanted"], got


def test_doors_mentioned_by_one_room_only():
    got = survey(60, noise_dim=0.10, noise_pos=0.05, drop=0.3)
    assert got["iou"] > 0.72 and got["overlapping"] <= 3, got


def test_wild_errors_never_break_the_assembly():
    """Com ±25% a casa sai torta, mas sai: sem exceção, com todos os cômodos e só passagens em paredes de verdade."""
    got = survey(40, noise_dim=0.25, noise_pos=0.15, drop=0.2)
    assert got["iou"] > 0.4
