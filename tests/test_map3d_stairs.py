"""Casa 3D — a escada que chega na parede, e o que mais atrapalhava andar pela casa.

O que a casa de três pavimentos do dono mostrou: o pavimento de cima nascia CENTRADO sobre o cômodo de onde a escada sobe, sem
olhar onde ela chega — o último degrau da escada em L terminava embaixo da parede do corredor de cima, e quem subia dava de cara
com ela; a escada reta encostada na parede subia para dentro da parede; o modelo contava a mesma escada duas vezes (vista da sala
e de dentro da caixa dela); bancada e fogão ficavam na frente da porta da cozinha, o carro tapava o portão da garagem e a TV "no
chão" flutuava. As casas daqui são inventadas, e nenhum teste fala com modelo nenhum.

O pavimento de cima agora é posto na chegada da escada, que é o desenho do painel quem decide (stairLayout, em
web/static/casa3d/furniture/decor_geral.js); `brain/map3d/stairs.py` é o porte dessa decisão, e o teste cruzado aqui confere as
duas em centenas de escadas (pula sem o Node).
"""

from __future__ import annotations

import json
import math
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from brain.map3d.catalog import CATALOG
from brain.map3d.layout import LANDING, PASSAGE, WELL_GAP, apply_room_sketch, assemble, room_to_sketch
from brain.map3d.schema import OPPOSITE, footprint, normalize_plan, wall_point
from brain.map3d.stairs import arrival, stair_layout

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="sem o Node no PATH")


# =============================================================================== o porte confere com o desenho do painel
TEXTS = [
    "escada reta de concreto", "escada reta encostada na parede", "escada reta, sobe para a esquerda", "Escada reta que sobe da esquerda para a direita",
    "escada reta; o pé da escada fica à direita", "escada reta solta no meio da sala", "escada reta entre paredes", "escada reta de madeira com corrimão dos dois lados",
    "Escada em L, vira à direita de quem sobe, degraus em leque na curva, do térreo ao andar dos quartos", "escada em L com patamar",
    "escada em L à esquerda", "escada com curva de 90° à direita", "escada que muda de direção para a esquerda", "Escada em “L”, metálica, degraus em leque à direita",
    "escada em L com parede à esquerda", "escada em L entre paredes", "escada em L solta no meio do cômodo", "escada em L, 1 m de largura útil, gira à direita",
    "Escada em L, com cerca de 1 m de largura útil. Quem vem da sala sobe junto à parede branca da direita; degraus em leque fazem a curva de 90° à esquerda.",
    "escada em U com patamar", "escada em U de concreto com corrimão de vidro", "escada de meia-volta à direita", "escada que gira 180 graus",
    "escada em U, largura de 90 cm", "escada caracol de ferro", "escada caracol de madeira girando à direita", "escada helicoidal no canto",
    "escada em espiral, sentido anti-horário", "degraus", "Escada balanceada em L, degraus de granito",
]
DETAILS = ["", "Os degraus têm espelhos fechados e bordas salientes.", "O primeiro lance sobe rente à parede da direita.",
           "No alto, os degraus mudam de direção para a esquerda, junto à parede verde.", "Sobe para a direita de quem olha da sala."]


def stair_items(n: int, seed: int = 11) -> list[dict]:
    """Escadas de todo tipo: formas e textos, caixas mais largas e mais fundas, alturas de pedaço a andar alto, os quatro giros
    e posições junto das paredes norte e oeste (as que o desenho enxerga) ou longe delas."""
    rng = random.Random(seed)
    out = []
    for i in range(n):
        w = rng.choice([0.7, 0.95, 1.0, 1.2, 1.5, 1.76, 2.0, 2.15, 2.6, 3.0, 3.56, 4.0, round(rng.uniform(0.6, 4.5), 2)])
        d = rng.choice([0.6, 0.95, 1.0, 1.81, 2.0, 2.76, 2.8, 3.3, 4.1, round(rng.uniform(0.6, 4.5), 2)])
        rot = rng.choice([0, 90, 180, 270])
        hx, hz = (w / 2, d / 2) if rot in (0, 180) else (d / 2, w / 2)
        x = rng.choice([hx + 0.06, hx + 0.2, hx + 0.35, hx + 1.7])
        z = rng.choice([hz + 0.06, hz + 0.25, hz + 1.3])
        out.append({"id": f"e{i}", "type": "escada", "label": rng.choice(TEXTS), "details": rng.choice(DETAILS), "material": rng.choice(["", "granito", "madeira"]),
                    "w": w, "d": d, "h": rng.choice([0.9, 1.15, 2.1, 2.6, 2.7, 2.8, 2.9, 3.0, 3.3, round(rng.uniform(1.0, 3.5), 3)]),
                    "x": round(x, 3), "z": round(z, 3), "rot": rot, "ox": round(rng.uniform(-3, 12), 2), "oz": round(rng.uniform(-3, 12), 2)})
    return out


def _center(e) -> tuple[float, float]:
    return (e[0] + e[2]) / 2, (e[1] + e[3]) / 2


@needs_node
def test_the_python_arrival_matches_the_drawing(tmp_path):
    """A borda por onde se chega lá em cima e o lado de saída, do porte em Python e do stairLayout() do painel, em 600 escadas:
    a mesma forma, o mesmo número de degraus e largura de lance, o centro da borda a menos de 1 cm (no referencial da caixa e na
    planta) e o mesmo sentido de saída."""
    items = stair_items(600)
    src = tmp_path / "escadas.json"
    src.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    out = subprocess.run([NODE, "tests/js/stair_arrival.mjs", str(src)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-3000:]
    js = json.loads(out.stdout)
    assert len(js) == len(items)
    shapes = set()
    for it, j in zip(items, js):
        py, world = stair_layout(it), arrival(it, (it["ox"], it["oz"]))
        tag = f"{it['id']}: {it['label'][:50]} {it['w']}×{it['d']}×{it['h']} rot {it['rot']}"
        assert (py["shape"], py["n"]) == (j["shape"], j["n"]), tag
        assert py["fw"] == pytest.approx(j["fw"], abs=1e-9), tag
        assert math.dist(_center(py["edges"][0]), _center(j["edge"])) < 0.01, tag
        assert tuple(py["exit"]) == tuple(j["exit"]), tag
        assert math.dist(_center(world["edge"]), _center(j["world"])) < 0.01, tag
        a = math.radians(it["rot"])
        gx, gz = j["exit"][0] * math.cos(a) + j["exit"][1] * math.sin(a), -j["exit"][0] * math.sin(a) + j["exit"][1] * math.cos(a)
        assert world["exit"] == {(1, 0): "l", (-1, 0): "o", (0, 1): "s", (0, -1): "n"}[(round(gx), round(gz))], tag
        # o pé: na reta deitada, a ponta do primeiro degrau; nas outras, o primeiro degrau cabe no trecho da frente que o porte guarda
        if "end" in py:
            assert math.copysign(1, j["firstMid"][0]) == py["end"] and abs(j["firstMid"][0]) > it["w"] / 2 - 0.35, tag
        else:
            assert py["first"][0] - 0.01 <= j["first"][0] and j["first"][1] <= py["first"][1] + 0.01, tag
        shapes.add((j["shape"], j["exit"][0] != 0))
    # o sorteio cobriu as quatro formas, e a reta subindo ao longo de X (a deitada na parede) e de Z
    assert {s for s, _x in shapes} == {"reta", "l", "u", "caracol"} and {("reta", True), ("reta", False)} <= shapes


@needs_node
def test_the_straight_stair_on_a_wall_runs_along_it_in_the_drawing(tmp_path):
    """A escada reta de 3 × 1 m encostada na parede (como a montagem a deixa: a largura ao longo dela, de costas para ela) corre
    ao longo da parede, com o guarda-corpo do lado do cômodo (+Z) e nenhum do lado da parede. Numa ponta no canto (a parede oeste,
    que o desenho enxerga), o pé fica nela e a chegada vai para longe do canto; longe dos cantos, o pé fica em +X. Os degraus
    curtos e largos entre dois ambientes (a fundura dá um lance confortável) continuam subindo pela fundura."""
    cases = [("escada reta de concreto", 3.0, 1.0, 2.9, 2.2, (-1, 0)), ("escada reta", 3.0, 1.0, 2.9, 1.56, (1, 0)),
             ("três degraus entre a sala de estar e a de jantar", 2.4, 0.9, 0.5, 2.2, (0, -1)),
             ("degraus largos de acesso ao deck", 3.0, 1.2, 0.6, 2.2, (0, -1)), ("dois degraus", 1.2, 0.6, 0.34, 2.2, (0, -1))]
    items = [{"id": f"r{i}", "type": "escada", "label": label, "w": w, "d": d, "h": h, "x": x, "z": d / 2 + 0.06, "rot": 0}
             for i, (label, w, d, h, x, _exit) in enumerate(cases)]
    src = tmp_path / "retas.json"
    src.write_text(json.dumps(items), encoding="utf-8")
    probe = ("import fs from 'node:fs'; import { register } from 'node:module'; import { pathToFileURL } from 'node:url';"
             "register(pathToFileURL('tests/js/casa3d_hooks.mjs').href, pathToFileURL('./').href);"
             "const { stairLayout } = await import(pathToFileURL('brain/web/static/casa3d/furniture/decor_geral.js').href);"
             f"const items = JSON.parse(fs.readFileSync({json.dumps(str(src))}, 'utf8'));"
             "console.log(JSON.stringify(items.map((it) => { const lay = stairLayout(it), r = lay.rails(0.05);"
             " return { first: lay.steps[0].pts, last: lay.steps[lay.n - 1].pts, rails: r.rails.map((q) => q.pts) }; })));")
    out = subprocess.run([NODE, "--input-type=module", "-e", probe], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-3000:]
    for (label, w, d, _h, _x, (ex, ez)), lay, it in zip(cases, json.loads(out.stdout), items):
        mean = [sum(p[k] for p in pts) / len(pts) for pts in (lay["first"], lay["last"]) for k in (0, 1)]
        assert (math.copysign(1, mean[2] - mean[0]) if ex else 0, math.copysign(1, mean[3] - mean[1]) if ez else 0) == (ex, ez), label
        assert stair_layout(it)["exit"] == (ex, ez), label  # o porte em Python sabe o mesmo
        if ex:  # deitada: cada degrau atravessa a caixa de 1 m, e um guarda-corpo só, do lado do cômodo
            assert all(abs(p[1]) <= d / 2 + 1e-9 for p in lay["first"] + lay["last"]), label
            assert len(lay["rails"]) == 1 and all(p[2] > 0.3 for p in lay["rails"][0]), label
        else:  # pela fundura: o degrau tem a largura da caixa
            assert max(p[0] for p in lay["first"]) - min(p[0] for p in lay["first"]) == pytest.approx(w), label


def test_the_straight_stair_climbs_along_the_longer_side():
    """Mais funda que larga, a reta continua subindo para −Z (ao longo da profundidade); mais larga que funda, ao longo de X,
    com o pé em +X (longe de parede que se conheça)."""
    deep = stair_layout({"label": "escada reta", "w": 1.0, "d": 3.0, "h": 2.9})
    wide = stair_layout({"label": "escada reta", "w": 3.0, "d": 1.0, "h": 2.9})
    assert deep["exit"] == (0, -1) and deep["fw"] == 1.0 and _center(deep["edges"][0])[1] == pytest.approx(-1.5)
    assert wide["exit"] == (-1, 0) and wide["fw"] == 1.0 and _center(wide["edges"][0])[0] == pytest.approx(-1.5)


# =============================================================================== sobrados inventados
def ab(tipo: str, parede: str, posicao, leva_a: str | None = None, **kw) -> dict:
    return {"tipo": tipo, "parede": parede, "posicao": posicao, **({"leva_a": leva_a} if leva_a else {}), **kw}


L_LEFT = ("Escada em L, com 1 m de largura útil. Quem vem da sala sobe junto à parede da direita; degraus em leque fazem a curva de 90° à "
          "esquerda e o lance de cima sobe reto até o corredor.")


def sobrado(corredor: tuple[float, float] = (3.0, 1.2), escada: dict | None = None, extra_sala: list[dict] | None = None) -> dict:
    """Dois pavimentos: a sala e a caixa da escada (de pé-direito duplo, com a escada em L que vira à esquerda) embaixo; em cima, o
    corredor onde ela chega, com o banheiro à direita de quem chega, o quarto à esquerda e o escritório na parede de trás (a da
    escada), do lado direito. `corredor`: as medidas que o modelo deu dele (largura × profundidade, de quem chega)."""
    stair = escada or {"tipo": "escada", "descricao": L_LEFT, "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5, "voltado_para": "entrada",
                       "largura": 3.6, "profundidade": 2.0, "altura": 2.9}
    return {
        "nome": "Sobrado de teste",
        "pavimentos": [{"id": "terreo", "nome": "Térreo"}, {"id": "cima", "nome": "Andar de cima"}],
        "percurso": ["sala", "caixa", "corredor", "banheiro", "corredor", "quarto", "corredor", "escritorio"],
        "comodos": [
            {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "largura": 5.0, "profundidade": 4.5, "pe_direito": 2.7,
             "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.8, "caixa")],
             "moveis": [{"tipo": "sofa", "descricao": "sofá cinza", "parede": "esquerda", "posicao": 0.5, "largura": 2.2}, *(extra_sala or [])]},
            {"id": "caixa", "nome": "Caixa da escada", "tipo": "escada", "pavimento": "terreo", "largura": 3.7, "profundidade": 2.1, "pe_direito": 5.5,
             "entrada": {"de": "sala", "como": "vao"}, "aberturas": [ab("vao", "entrada", 0.86, "sala", e_entrada=True), ab("vao", "esquerda", 0.7, "corredor")],
             "moveis": [stair]},
            {"id": "corredor", "nome": "Corredor de cima", "tipo": "corredor", "pavimento": "cima", "largura": corredor[0], "profundidade": corredor[1],
             "pe_direito": 2.6, "entrada": {"de": "caixa", "como": "escada"},
             "aberturas": [ab("vao", "entrada", 0.5, "caixa", e_entrada=True), ab("porta", "direita", 0.5, "banheiro"), ab("porta", "esquerda", 0.5, "quarto"),
                           ab("porta", "entrada", 0.85, "escritorio")],
             "moveis": [{"tipo": "tapete", "descricao": "passadeira", "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5, "largura": 2.0, "profundidade": 0.7},
                        {"tipo": "aparador", "descricao": "aparador de madeira", "parede": "fundo", "posicao": 0.5, "largura": 1.2}]},
            {"id": "banheiro", "nome": "Banheiro", "tipo": "banheiro", "pavimento": "cima", "largura": 2.0, "profundidade": 2.2,
             "entrada": {"de": "corredor"}, "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)]},
            {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "cima", "largura": 3.5, "profundidade": 3.4,
             "entrada": {"de": "corredor"}, "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)]},
            {"id": "escritorio", "nome": "Escritório", "tipo": "escritorio", "pavimento": "cima", "largura": 2.6, "profundidade": 2.6,
             "entrada": {"de": "corredor"}, "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)]},
        ],
    }


def by_id(rows: list[dict]) -> dict[str, dict]:
    return {r["id"]: r for r in rows}


def stair_of(plan: dict, room: str) -> dict:
    [it] = [it for it in plan["items"] if it["type"] == "escada" and it["room"] == room]
    return it


def world_arrival(plan: dict, it: dict) -> dict:
    low = by_id(plan["rooms"])[it["room"]]
    return arrival(it, (low["x"], low["z"]))


def front_gap(room: dict, lay: dict) -> float:
    """Quanto piso o cômodo tem à frente da borda de chegada (até a linha da parede)."""
    ex0, ez0, ex1, ez1 = lay["edge"]
    return {"o": min(ex0, ex1) - room["x"], "l": room["x"] + room["w"] - max(ex0, ex1),
            "n": min(ez0, ez1) - room["z"], "s": room["z"] + room["d"] - max(ez0, ez1)}[lay["exit"]]


# =============================================================================== 1. a escada chega no meio do cômodo de cima
def test_the_floor_above_starts_where_the_stair_arrives():
    """O corredor onde a escada chega cobre a caixa dela (o vão fica no piso dele, nenhuma parede em cima) e passa da borda de
    chegada: 0,9 m de piso à frente e 0,9 m de passagem ao lado do vão até as portas. É virado como quem chega (a escada em L que
    vira à esquerda sai para oeste) e as medidas do modelo (3,0 × 1,2 m) cresceram, com aviso."""
    plan = assemble(sobrado())
    rooms = by_id(plan["rooms"])
    lay = world_arrival(plan, stair_of(plan, "caixa"))
    corr = rooms["corredor"]
    bx0, bz0, bx1, bz1 = lay["box"]
    assert lay["shape"] == "l" and lay["exit"] == "o" and corr["heading"] == "o"
    assert corr["x"] <= bx0 - WELL_GAP + 0.02 and corr["z"] <= bz0 - WELL_GAP + 0.02
    assert corr["x"] + corr["w"] >= bx1 + WELL_GAP - 0.02 and corr["z"] + corr["d"] >= bz1 + WELL_GAP - 0.02
    assert front_gap(corr, lay) >= LANDING + 0.05
    # o banheiro (à direita de quem chega: norte) e o quarto (à esquerda: sul) ficam atrás da chegada: passagem dos dois lados
    assert bz0 - corr["z"] >= PASSAGE + 0.05 and corr["z"] + corr["d"] - bz1 >= PASSAGE + 0.05
    # nenhum outro cômodo de cima pisa na caixa da escada
    for r in plan["rooms"]:
        if r["level"] == "cima" and r["id"] != "corredor":
            assert min(bx1, r["x"] + r["w"]) - max(bx0, r["x"]) <= 0.01 or min(bz1, r["z"] + r["d"]) - max(bz0, r["z"]) <= 0.01, r["id"]
    assert any(w.startswith("Corredor de cima: aumentei de 3.0 × 1.2 m") and "escada que sobe de Caixa da escada" in w for w in plan["meta"]["warnings"])
    # o patamar e o vão ficam livres: o aparador sai da frente de quem chega, a passadeira sai de cima do vão
    items = [it for it in plan["items"] if it["room"] == "corredor"]
    for it in items:
        hx, hz = footprint(it)
        x0, z0, x1, z1 = corr["x"] + it["x"] - hx, corr["z"] + it["z"] - hz, corr["x"] + it["x"] + hx, corr["z"] + it["z"] + hz
        assert min(x1, bx1 - 0.06) - max(x0, bx0 + 0.06) <= 0.02 or min(z1, bz1 - 0.06) - max(z0, bz0 + 0.06) <= 0.02, it["id"]
    assert plan == normalize_plan(plan)


def test_a_room_big_enough_keeps_its_size():
    """O cômodo de chegada que já cabe a escada, o patamar e as passagens fica com as medidas do modelo — só vai para o lugar
    certo. A porta do escritório, na parede de trás (a da escada), fica na passagem ao lado do vão, que tem a largura dela."""
    plan = assemble(sobrado(corredor=(4.3, 5.2)))
    rooms = by_id(plan["rooms"])
    corr = rooms["corredor"]
    lay = world_arrival(plan, stair_of(plan, "caixa"))
    assert (corr["d"], corr["w"]) == pytest.approx((4.3, 5.2), abs=0.02) and front_gap(corr, lay) >= LANDING
    door = next(op for op in plan["openings"] if {op["room"], op["to"]} == {"corredor", "escritorio"})
    z = rooms[door["room"]]["z"] + door["offset"]  # na parede leste do corredor (a de trás de quem chega, para oeste)
    assert z + door["width"] / 2 <= lay["box"][1] - 0.05 or z - door["width"] / 2 >= lay["box"][3] + 0.05
    assert any(w == "Corredor de cima: pus o pavimento de cima onde chega a escada de Caixa da escada — confira." for w in plan["meta"]["warnings"])


def test_the_arrival_follows_the_drawing_of_each_shape():
    """A reta mais funda que larga, a mais larga que funda (deitada ao longo da caixa: o pé no canto oeste, que o desenho
    enxerga, e a chegada a leste), a em U e a caracol: cada uma chega por uma borda diferente da caixa, e o cômodo de cima vai
    junto (cobre a caixa e tem o patamar à frente da borda certa)."""
    for desc, exit_side, size in (("escada reta de madeira", "n", (1.0, 2.0)), ("escada reta de madeira", "l", (3.4, 1.0)),
                                  ("escada em U com patamar, vira à esquerda", "s", (2.2, 2.0)), ("escada caracol de ferro", None, (2.0, 2.0))):
        stair = {"tipo": "escada", "descricao": desc, "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5, "voltado_para": "entrada",
                 "largura": size[0], "profundidade": size[1]}
        plan = assemble(sobrado(escada=stair))
        corr, lay = by_id(plan["rooms"])["corredor"], world_arrival(plan, stair_of(plan, "caixa"))
        if exit_side:
            assert lay["exit"] == exit_side, desc
        bx0, bz0, bx1, bz1 = lay["box"]
        assert corr["x"] <= bx0 and corr["z"] <= bz0 and corr["x"] + corr["w"] >= bx1 and corr["z"] + corr["d"] >= bz1, desc
        assert front_gap(corr, lay) >= LANDING, desc
        assert corr["heading"] == lay["exit"], desc


def test_an_outdoor_stair_lands_on_the_porch_the_same_way():
    """A escada de fora (da rua à varanda) chega na varanda do mesmo jeito: a varanda cobre a caixa e tem o patamar à frente."""
    sk = {
        "pavimentos": [{"id": "rua"}, {"id": "casa"}],
        "percurso": ["entrada", "escada_ext", "varanda", "sala"],
        "comodos": [
            {"id": "entrada", "nome": "Entrada", "tipo": "outro", "externo": True, "pavimento": "rua", "largura": 4.0, "profundidade": 3.0,
             "aberturas": [ab("vao", "entrada", 0.5, "rua", e_entrada=True), ab("portao", "fundo", 0.2, "escada_ext")]},
            {"id": "escada_ext", "nome": "Escada de fora", "tipo": "escada", "externo": True, "pavimento": "rua", "largura": 2.0, "profundidade": 4.0,
             "entrada": {"de": "entrada"}, "aberturas": [ab("portao", "entrada", 0.3, "entrada", e_entrada=True), ab("vao", "direita", 0.9, "varanda")],
             "moveis": [{"tipo": "escada", "descricao": "escada em L, vira à direita de quem sobe, degraus em leque na curva, da rua à varanda",
                         "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.55, "largura": 1.8, "profundidade": 3.4, "altura": 2.1}]},
            {"id": "varanda", "nome": "Varanda", "tipo": "varanda", "externo": True, "pavimento": "casa", "largura": 3.0, "profundidade": 3.2,
             "entrada": {"de": "escada_ext", "como": "escada"}, "aberturas": [ab("vao", "entrada", 0.2, "escada_ext", e_entrada=True), ab("porta", "esquerda", 0.8, "sala")],
             "moveis": [{"tipo": "mureta", "descricao": "grade preta na borda do recorte da escada", "parede": "esquerda", "posicao": 0.3, "afastamento": 0.9,
                         "largura": 2.4, "profundidade": 0.08, "altura": 0.95},
                        {"tipo": "planta", "descricao": "vaso grande de planta", "parede": "esquerda", "posicao": 0.3, "afastamento": 0.9,
                         "largura": 0.6, "profundidade": 0.6, "altura": 1.2}]},
            {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "casa", "largura": 4.0, "profundidade": 4.0, "entrada": {"de": "varanda"},
             "aberturas": [ab("porta", "entrada", 0.5, "varanda", e_entrada=True)]},
        ],
    }
    plan = assemble(sk)
    rooms = by_id(plan["rooms"])
    lay = world_arrival(plan, stair_of(plan, "escada_ext"))
    var = rooms["varanda"]
    bx0, bz0, bx1, bz1 = lay["box"]
    assert lay["exit"] == "l" and var["heading"] == "l" and var["outdoor"]
    assert var["x"] <= bx0 and var["z"] <= bz0 and var["x"] + var["w"] >= bx1 and var["z"] + var["d"] >= bz1
    assert front_gap(var, lay) >= LANDING
    # a fachada (a sala) fica à esquerda de quem termina de subir: ao norte da varanda
    assert rooms["sala"]["z"] + rooms["sala"]["d"] == pytest.approx(var["z"], abs=0.02)
    # a grade "na borda do recorte da escada" é a do vão, que a casa já desenha: sai, com aviso; o vaso sai de cima do vão
    assert not any(it["type"] == "mureta" for it in plan["items"])
    assert any(w.startswith("Varanda: o guarda-corpo “grade preta na borda do recorte da escada” é o da escada") for w in plan["meta"]["warnings"])
    vaso = next(it for it in plan["items"] if it["type"] == "planta")
    hx, hz = footprint(vaso)
    gx0, gz0, gx1, gz1 = var["x"] + vaso["x"] - hx, var["z"] + vaso["z"] - hz, var["x"] + vaso["x"] + hx, var["z"] + vaso["z"] + hz
    assert min(gx1, bx1 - 0.06) - max(gx0, bx0 + 0.06) <= 0.02 or min(gz1, bz1 - 0.06) - max(gz0, bz0 + 0.06) <= 0.02


def test_without_a_stair_item_the_floor_above_stays_centered():
    """Sem item de escada no croqui de baixo não há chegada para alinhar: fica como era — o de cima nasce centrado no cômodo de
    baixo (o refino ainda o acerta uns centímetros com os vizinhos)."""
    sk = sobrado()
    by_id(sk["comodos"])["caixa"]["moveis"] = []
    plan = assemble(sk)
    rooms = by_id(plan["rooms"])
    caixa, corr = rooms["caixa"], rooms["corredor"]
    assert corr["x"] + corr["w"] / 2 == pytest.approx(caixa["x"] + caixa["w"] / 2, abs=0.15)
    assert corr["z"] + corr["d"] / 2 == pytest.approx(caixa["z"] + caixa["d"] / 2, abs=0.15)
    assert "Corredor de cima: pus o pavimento de cima alinhado com Caixa da escada — confira a posição da escada." in plan["meta"]["warnings"]


def test_a_stair_turned_off_the_axis_still_lets_the_rooms_above_be_adjusted():
    """O editor gira a escada de 15 em 15° (e o campo do giro aceita qualquer número): com ela fora do eixo, ajustar ou olhar de
    novo um cômodo de cima não cai — a saída vai para a parede mais perto do rumo dela (antes, arredondada nos dois eixos, ela
    caía num canto que não existe)."""
    plan = assemble(sobrado())
    for turn in (15, 30, 40, 45, 60, 135, 330):
        p = normalize_plan({**plan, "items": [{**it, "rot": (it["rot"] + turn) % 360} if it["type"] == "escada" else it for it in plan["items"]]})
        for rid in ("corredor", "quarto"):
            assert apply_room_sketch(p, rid, room_to_sketch(p, rid))["rooms"], (turn, rid)
        it = stair_of(p, "caixa")
        local, a = stair_layout(it)["exit"], math.radians(it["rot"])
        gx, gz = local[0] * math.cos(a) + local[1] * math.sin(a), -local[0] * math.sin(a) + local[1] * math.cos(a)
        assert world_arrival(p, it)["exit"] == (("l" if gx > 0 else "o") if abs(gx) >= abs(gz) else ("s" if gz > 0 else "n")), turn


def test_the_floor_above_finds_the_stair_described_in_the_room_next_door():
    """O corredor de cima diz que se chega a ele "da sala, pela escada", mas a escada está descrita na caixa ao lado da sala: o
    pavimento de cima nasce na chegada dela do mesmo jeito (antes, sem escada na sala, ele ficava centrado na sala)."""
    sk = sobrado()
    c = by_id(sk["comodos"])
    c["corredor"]["entrada"] = {"de": "sala", "como": "escada"}
    c["corredor"]["aberturas"][0]["leva_a"] = "sala"
    c["caixa"]["aberturas"] = [a for a in c["caixa"]["aberturas"] if a.get("leva_a") != "corredor"]
    c["sala"]["aberturas"].append(ab("vao", "fundo", 0.3, "corredor"))
    plan = assemble(sk)
    corr, lay = by_id(plan["rooms"])["corredor"], world_arrival(plan, stair_of(plan, "caixa"))
    bx0, bz0, bx1, bz1 = lay["box"]
    assert corr["x"] <= bx0 and corr["z"] <= bz0 and corr["x"] + corr["w"] >= bx1 and corr["z"] + corr["d"] >= bz1
    assert front_gap(corr, lay) >= LANDING
    assert not any("alinhado com Sala" in w for w in plan["meta"]["warnings"])


def test_looking_again_at_the_landing_room_keeps_it_over_the_stair():
    """Olhar de novo o corredor onde a escada chega: o modelo mede de novo só o patamar (3,0 × 1,2 m), e o cômodo é refeito
    como na montagem — continua cobrindo a caixa da escada, com o patamar à frente, e o aviso de que cresceu é um só. A escada
    que ele diz por onde se sobe não vira uma passagem sem parede (é do percurso, de outro pavimento)."""
    sk = sobrado()
    plan = assemble(sk)
    again = apply_room_sketch(plan, "corredor", by_id(sk["comodos"])["corredor"])
    corr, lay = by_id(again["rooms"])["corredor"], world_arrival(again, stair_of(again, "caixa"))
    bx0, bz0, bx1, bz1 = lay["box"]
    assert corr["x"] <= bx0 - WELL_GAP + 0.02 and corr["z"] <= bz0 - WELL_GAP + 0.02
    assert corr["x"] + corr["w"] >= bx1 + WELL_GAP - 0.02 and corr["z"] + corr["d"] >= bz1 + WELL_GAP - 0.02
    assert front_gap(corr, lay) >= LANDING
    assert (corr["x"], corr["z"], corr["w"], corr["d"]) == next((r["x"], r["z"], r["w"], r["d"]) for r in plan["rooms"] if r["id"] == "corredor")
    grown = [w for w in again["meta"]["warnings"] if w.startswith("Corredor de cima: aumentei de")]
    assert len(grown) == 1 and not any("parede em comum" in w for w in again["meta"]["warnings"])


def test_the_stair_stays_where_the_floor_above_was_aligned():
    """O encaixe dos móveis não tira a escada do lugar (ela é da casa: o pé dela fica na passagem da sala, e os outros é que saem
    da frente dela) — o pavimento de cima foi posto pela chegada dela, e o ajuste do cômodo pelo croqui mantém tudo."""
    plan = assemble(sobrado())
    lay = world_arrival(plan, stair_of(plan, "caixa"))
    again = apply_room_sketch(plan, "caixa", room_to_sketch(plan, "caixa"))
    assert world_arrival(again, stair_of(again, "caixa"))["edge"] == pytest.approx(lay["edge"], abs=0.02)
    again = apply_room_sketch(plan, "corredor", room_to_sketch(plan, "corredor"))  # os móveis de cima continuam fora do vão
    for it in plan["items"]:
        b = by_id(again["items"])[it["id"]]
        assert (b["x"], b["z"], b["w"], b["d"]) == pytest.approx((it["x"], it["z"], it["w"], it["d"]), abs=0.01), it["id"]


# =============================================================================== 3. a escada contada duas vezes
def test_the_same_stair_counted_twice_becomes_one():
    """O começo da escada visto da sala (um pedaço dela, ao lado da passagem para a caixa) é a escada da caixa contada de novo: sai,
    com aviso — fica a mais completa (a mais alta, a de descrição mais longa)."""
    piece = {"tipo": "escada", "descricao": "início da escada dos quartos, faz uma curva em L à esquerda", "parede": "fundo", "posicao": 0.8,
             "largura": 1.6, "profundidade": 0.9, "altura": 1.0}
    plan = assemble(sobrado(extra_sala=[piece]))
    stairs = [it for it in plan["items"] if it["type"] == "escada"]
    assert [it["room"] for it in stairs] == ["caixa"] and stairs[0]["h"] == pytest.approx(2.9)
    assert any(w.startswith("Sala: a escada “início da escada dos quartos") and "é a mesma de Caixa da escada" in w for w in plan["meta"]["warnings"])


def test_two_stairs_on_top_of_each_other_in_one_room_become_one():
    sk = sobrado()
    caixa = by_id(sk["comodos"])["caixa"]
    caixa["moveis"].append({"tipo": "escada", "descricao": "escada em L", "parede": "centro", "posicao_x": 0.45, "posicao_y": 0.5, "largura": 3.0, "profundidade": 1.8})
    plan = assemble(sk)
    [stair] = [it for it in plan["items"] if it["type"] == "escada"]
    assert stair["label"].startswith("Escada em L, com 1 m de largura útil")  # a de descrição mais longa
    assert any(w.startswith("Caixa da escada: duas escadas no mesmo lugar") for w in plan["meta"]["warnings"])


def test_a_stair_far_away_or_on_another_floor_stays():
    """Escada legítima fica: uma longe da primeira (do outro lado da sala) e a que sobe de outro pavimento."""
    far = {"tipo": "escada", "descricao": "escada reta para o mezanino", "parede": "entrada", "posicao": 0.1, "largura": 0.9, "profundidade": 2.4, "altura": 1.0}
    sk = sobrado(extra_sala=[far])
    by_id(sk["comodos"])["quarto"]["moveis"] = [{"tipo": "escada", "descricao": "escada caracol para o sótão", "parede": "fundo", "posicao": 0.5,
                                                   "largura": 1.4, "profundidade": 1.4}]
    plan = assemble(sk)
    assert sorted(it["room"] for it in plan["items"] if it["type"] == "escada") == ["caixa", "quarto", "sala"]
    assert not any("contada duas vezes" in w or "no mesmo lugar" in w for w in plan["meta"]["warnings"])


@pytest.mark.parametrize("desc,h", [("dois degraus que descem para a sala de TV rebaixada", 0.35), ("degrau de 18 cm para o estar", 0.18),
                                    ("escadinha de 3 degraus para o mezanino baixo", 0.55)])
def test_steps_by_the_passage_to_the_stair_are_not_the_stair(desc, h):
    """Os degraus entre dois ambientes, ao lado da passagem para a caixa da escada, são deles mesmos: ficam (baixos demais para
    serem o começo da escada, e sem falar da subida)."""
    plan = assemble(sobrado(extra_sala=[{"tipo": "escada", "descricao": desc, "parede": "fundo", "posicao": 0.8, "largura": 1.6, "profundidade": 0.6,
                                         "altura": h}]))
    assert sorted(it["room"] for it in plan["items"] if it["type"] == "escada") == ["caixa", "sala"]
    assert not any("contada duas vezes" in w for w in plan["meta"]["warnings"])


def back_to_back() -> dict:
    """Duas escadas de verdade, uma de cada lado da mesma parede: a da sala sobe aos quartos, a da garagem ao terraço; a porta
    entre os dois cômodos fica longe delas."""
    return {
        "pavimentos": [{"id": "terreo"}, {"id": "cima"}],
        "percurso": ["sala", "garagem", "corredor", "quarto", "terraco"],
        "comodos": [
            {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "largura": 5.0, "profundidade": 6.0, "pe_direito": 2.7,
             "aberturas": [ab("porta", "entrada", 0.3, "rua", e_entrada=True), ab("porta", "direita", 0.15, "garagem"), ab("vao", "direita", 0.6, "corredor")],
             "moveis": [{"tipo": "escada", "descricao": "escada reta de madeira que sobe para os quartos, encostada na parede da garagem",
                         "parede": "direita", "posicao": 0.6, "largura": 1.0, "profundidade": 3.4, "voltado_para": "entrada"}]},
            {"id": "garagem", "nome": "Garagem", "tipo": "garagem", "pavimento": "terreo", "largura": 3.2, "profundidade": 6.0, "entrada": {"de": "sala"},
             "aberturas": [ab("porta", "entrada", 0.85, "sala", e_entrada=True), ab("portao", "esquerda", 0.5, "rua", largura=2.6), ab("vao", "entrada", 0.4, "terraco")],
             "moveis": [{"tipo": "escada", "descricao": "escada reta de concreto que sobe para o terraço", "parede": "entrada", "posicao": 0.4,
                         "largura": 0.9, "profundidade": 3.4}]},
            {"id": "corredor", "nome": "Corredor", "tipo": "corredor", "pavimento": "cima", "largura": 3.0, "profundidade": 1.2, "entrada": {"de": "sala", "como": "escada"},
             "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True), ab("porta", "fundo", 0.5, "quarto")]},
            {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "cima", "largura": 3.5, "profundidade": 3.4, "entrada": {"de": "corredor"},
             "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)]},
            {"id": "terraco", "nome": "Terraço", "tipo": "varanda", "externo": True, "pavimento": "cima", "largura": 3.2, "profundidade": 4.0,
             "entrada": {"de": "garagem", "como": "escada"}, "aberturas": [ab("vao", "entrada", 0.3, "garagem", e_entrada=True)]},
        ],
    }


def test_two_real_stairs_back_to_back_in_neighboring_rooms_stay():
    """Duas escadas que sobem para lugares diferentes, costas com costas, com a porta entre os cômodos longe delas: nenhuma é a
    outra contada duas vezes."""
    plan = assemble(back_to_back())
    assert sorted(it["room"] for it in plan["items"] if it["type"] == "escada") == ["garagem", "sala"]
    assert not any("contada duas vezes" in w for w in plan["meta"]["warnings"])


def two_flights(linked: bool) -> dict:
    """A escada principal em L na caixa, até o corredor, e uma reta de serviço na cozinha, até a suíte — que tem porta para o
    corredor (`linked`) ou não."""
    comodos = [
        {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "largura": 5.0, "profundidade": 4.5, "pe_direito": 2.7,
         "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.8, "caixa"), ab("porta", "esquerda", 0.5, "cozinha")]},
        {"id": "caixa", "nome": "Caixa da escada", "tipo": "escada", "pavimento": "terreo", "largura": 3.7, "profundidade": 2.1, "pe_direito": 5.5,
         "entrada": {"de": "sala", "como": "vao"}, "aberturas": [ab("vao", "entrada", 0.86, "sala", e_entrada=True), ab("vao", "esquerda", 0.7, "corredor")],
         "moveis": [{"tipo": "escada", "descricao": L_LEFT, "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5, "voltado_para": "entrada",
                     "largura": 3.6, "profundidade": 2.0, "altura": 2.9}]},
        {"id": "cozinha", "nome": "Cozinha", "tipo": "cozinha", "pavimento": "terreo", "largura": 3.5, "profundidade": 4.0, "pe_direito": 2.7,
         "entrada": {"de": "sala"}, "aberturas": [ab("porta", "entrada", 0.5, "sala", e_entrada=True), ab("vao", "fundo", 0.5, "suite")],
         "moveis": [{"tipo": "escada", "descricao": "escada reta de serviço", "parede": "fundo", "posicao": 0.5, "largura": 0.9, "profundidade": 3.0, "altura": 2.9}]},
        {"id": "corredor", "nome": "Corredor de cima", "tipo": "corredor", "pavimento": "cima", "largura": 3.0, "profundidade": 1.2, "pe_direito": 2.6,
         "entrada": {"de": "caixa", "como": "escada"},
         "aberturas": [ab("vao", "entrada", 0.5, "caixa", e_entrada=True), ab("porta", "direita", 0.5, "quarto")] + ([ab("porta", "esquerda", 0.5, "suite")] if linked else [])},
        {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "cima", "largura": 3.5, "profundidade": 3.4, "entrada": {"de": "corredor"},
         "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)]},
        {"id": "suite", "nome": "Suíte", "tipo": "quarto", "pavimento": "cima", "largura": 3.4, "profundidade": 3.6, "pe_direito": 2.6,
         "entrada": {"de": "cozinha", "como": "escada"},
         "aberturas": [ab("vao", "entrada", 0.5, "cozinha", e_entrada=True)] + ([ab("porta", "direita", 0.5, "corredor")] if linked else [])},
    ]
    path = ["sala", "caixa", "corredor", "quarto", "corredor"] + (["suite"] if linked else []) + ["sala", "cozinha", "suite"]
    return {"pavimentos": [{"id": "terreo"}, {"id": "cima"}], "percurso": path, "comodos": comodos}


def test_a_second_stair_to_the_same_floor_lands_in_its_own_room():
    """A suíte que só se alcança pela escada de serviço (sem porta para o corredor) nasce na chegada dela, como o corredor na
    da principal: cada cômodo cobre a caixa da sua escada e tem o patamar à frente (antes, ela ia para o lado da casa)."""
    plan = assemble(two_flights(linked=False))
    rooms = by_id(plan["rooms"])
    for low, landing in (("caixa", "corredor"), ("cozinha", "suite")):
        lay, r = world_arrival(plan, stair_of(plan, low)), rooms[landing]
        bx0, bz0, bx1, bz1 = lay["box"]
        assert r["x"] <= bx0 and r["z"] <= bz0 and r["x"] + r["w"] >= bx1 and r["z"] + r["d"] >= bz1, landing
        assert front_gap(r, lay) >= LANDING, landing
    assert not any("ficou ao lado da casa" in w or "fora de qualquer cômodo" in w for w in plan["meta"]["warnings"])


def test_a_stair_that_arrives_outside_every_room_above_is_flagged():
    """A suíte com porta para o corredor vai com ele (é a porta que diz onde ela fica); a escada de serviço que, assim, chega
    lá em cima fora de qualquer cômodo ganha um aviso — antes, nada."""
    plan = assemble(two_flights(linked=True))
    assert any(w.startswith("Cozinha: a escada “escada reta de serviço” chega em") and "fora de qualquer cômodo" in w for w in plan["meta"]["warnings"])


# =============================================================================== 4. portas desimpedidas
def door_free(plan: dict, depth: float = 0.8) -> list[str]:
    """As portas, vãos e portões com móvel de piso que barra a passagem (sólido, acima de 35 cm, não a escada) cobrindo um quarto
    ou mais da largura dela, até `depth` para dentro, de cada lado."""
    rooms = by_id(plan["rooms"])
    bad = []
    for op in plan["openings"]:
        if op["kind"] == "janela":
            continue
        sides = [(rooms[op["room"]], op["wall"], op["offset"])]
        if op.get("to"):
            own, other = rooms[op["room"]], rooms[op["to"]]
            gx, gz = wall_point(own, op["wall"], op["offset"])
            side = OPPOSITE[op["wall"]]
            sides.append((other, side, own["x"] + gx - other["x"] if side in ("n", "s") else own["z"] + gz - other["z"]))
        for room, side, off in sides:
            cx, cz = wall_point(room, side, off, depth / 2)
            hw = op["width"] / 2
            zone = (cx - hw, cz - depth / 2, cx + hw, cz + depth / 2) if side in ("n", "s") else (cx - depth / 2, cz - hw, cx + depth / 2, cz + hw)
            for it in plan["items"]:
                kind = CATALOG[it["type"]]
                if it["room"] != room["id"] or it["on"] or not kind.solid or kind.mount != "piso" or it["h"] <= 0.35 or it["type"] == "escada":
                    continue
                hx, hz = footprint(it)
                ox = min(it["x"] + hx, zone[2]) - max(it["x"] - hx, zone[0])
                oz = min(it["z"] + hz, zone[3]) - max(it["z"] - hz, zone[1])
                if ox > 0.02 and oz > 0.02 and (ox if side in ("n", "s") else oz) >= 0.25 * op["width"]:
                    bad.append(f"{op['id']}/{room['id']}: {it['id']}")
    return bad


def cozinha() -> dict:
    """A cozinha da casa do dono, inventada de novo: a porta dos fundos no canto da parede do fundo e, colados nela, a bancada do
    cooktop (com o forno embutido embaixo), a lava-louças e a pia — o modelo mediu tudo um pouco grande demais para a parede."""
    return {
        "nome": "Casa térrea",
        "percurso": ["sala", "cozinha"],
        "comodos": [
            {"id": "sala", "nome": "Sala", "tipo": "sala", "largura": 4.0, "profundidade": 4.0, "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True),
                                                                                                         ab("vao", "fundo", 0.5, "cozinha", largura=2.4)]},
            {"id": "cozinha", "nome": "Cozinha", "tipo": "cozinha", "largura": 3.7, "profundidade": 3.6, "entrada": {"de": "sala"},
             "aberturas": [ab("vao", "entrada", 0.5, "sala", largura=2.4, e_entrada=True), ab("porta", "fundo", 0.15, "quintal", largura=1.0)],
             "moveis": [
                 {"id": "bancada_coccao", "tipo": "bancada", "descricao": "bancada do cooktop, logo à direita da porta", "parede": "fundo", "posicao": 0.38,
                  "largura": 0.8, "profundidade": 0.6, "altura": 0.9},
                 {"tipo": "cooktop", "descricao": "cooktop de quatro bocas", "sobre": "bancada_coccao", "largura": 0.58, "profundidade": 0.5, "altura": 0.05},
                 {"tipo": "forno", "descricao": "forno embutido logo abaixo do cooktop", "parede": "fundo", "posicao": 0.38, "largura": 0.6,
                  "profundidade": 0.55, "altura": 0.57, "altura_do_chao": 0.2},
                 {"tipo": "lava_loucas", "descricao": "lava-louças", "parede": "fundo", "posicao": 0.55, "largura": 0.45, "profundidade": 0.6, "altura": 0.85},
                 {"tipo": "pia_cozinha", "descricao": "pia sob a janela até o canto", "parede": "fundo", "posicao": 0.8, "largura": 1.5, "profundidade": 0.6},
                 {"tipo": "tapete", "descricao": "tapete na frente da porta", "parede": "fundo", "posicao": 0.15, "afastamento": 0.05, "largura": 0.6,
                  "profundidade": 0.4},
             ]},
        ],
    }


def test_counters_and_the_built_in_oven_leave_the_door_free():
    """A bancada colada na porta e o forno embutido nela: o forno vai junto com a bancada (antes, empurrado para fora dela, ia
    parar na frente da porta) e a parede do fundo é arrumada de novo — a bancada e a pia encolhem um pouco, a lava-louças não."""
    plan = assemble(cozinha())
    items = by_id(plan["items"])
    assert door_free(plan) == []
    forno, bancada = next(it for it in plan["items"] if it["type"] == "forno"), items["bancada_coccao"]
    fx, fz = footprint(forno)
    bx, bz = footprint(bancada)
    assert forno["x"] == pytest.approx(bancada["x"], abs=0.01) and forno["wall"] == bancada["wall"]  # embutido: dentro da bancada
    assert bancada["x"] - bx - 0.01 <= forno["x"] - fx and forno["x"] + fx <= bancada["x"] + bx + 0.01 and forno["z"] + fz <= bancada["z"] + bz + 0.01
    assert next(it for it in plan["items"] if it["type"] == "lava_loucas")["w"] == 0.45
    assert 0.85 * 0.8 <= bancada["w"] <= 0.8 and next(it for it in plan["items"] if it["type"] == "pia_cozinha")["w"] >= 0.85 * 1.5
    tapete = next(it for it in plan["items"] if it["type"] == "tapete")  # o tapete (baixo) fica onde estava, na frente da porta
    assert tapete["z"] < 0.6
    again = apply_room_sketch(plan, "cozinha", room_to_sketch(plan, "cozinha"))  # e o ajuste pelo croqui não desfaz nada
    for it in plan["items"]:
        b = by_id(again["items"])[it["id"]]
        assert (b["x"], b["z"], b["w"]) == pytest.approx((it["x"], it["z"], it["w"]), abs=0.01), it["id"]


def test_the_car_faces_the_gate_but_leaves_the_passage():
    """O carro na vaga de frente para o portão da garagem: recua para o portão ficar livre (a vaga é curta: a traseira fica na
    entrada larga por onde ele veio) e não tapa o portão de pedestre do lado."""
    sk = {
        "pavimentos": [{"id": "rua"}],
        "percurso": ["vaga", "garagem"],
        "comodos": [
            {"id": "vaga", "nome": "Vaga", "tipo": "outro", "externo": True, "largura": 4.8, "profundidade": 5.2,
             "aberturas": [ab("vao", "entrada", 0.5, "rua", largura=3.9, e_entrada=True), ab("portao", "fundo", 0.62, "garagem", largura=2.6),
                           ab("portao", "fundo", 0.12, "rua", largura=1.0)],
             "moveis": [{"tipo": "carro", "descricao": "carro branco estacionado de frente para o portão da garagem", "parede": "centro", "posicao_x": 0.62,
                         "posicao_y": 0.5, "voltado_para": "fundo", "largura": 1.8, "profundidade": 4.3, "altura": 1.5}]},
            {"id": "garagem", "nome": "Garagem", "tipo": "garagem", "largura": 3.0, "profundidade": 5.0, "entrada": {"de": "vaga"},
             "aberturas": [ab("portao", "entrada", 0.5, "vaga", largura=2.6, e_entrada=True)]},
        ],
    }
    plan = assemble(sk)
    car = next(it for it in plan["items"] if it["type"] == "carro")
    assert car["rot"] == 180.0  # continua de frente para o portão
    blocked = door_free(plan)
    assert not any("carro" in b and "portao" in b for b in blocked), blocked  # nem o portão da garagem nem o de pedestre
    assert any("vao" in b and "carro" in b for b in blocked)  # a traseira fica na entrada da vaga: é por ali que ele entra
    # no ajuste pelo croqui ele volta "encostado" na parede de trás (a traseira a centímetros dela): continua andando só na vaga
    # dele, e não sai de lado para a faixa a pé
    again = by_id(apply_room_sketch(plan, "vaga", room_to_sketch(plan, "vaga"))["items"])[car["id"]]
    assert (again["x"], again["z"], again["rot"]) == pytest.approx((car["x"], car["z"], car["rot"]), abs=0.01)


def cozinha_em_l() -> dict:
    """Uma cozinha como a do dono, inventada: o vão largo da entrada, a porta dos fundos no canto da parede do fundo, a bancada do
    cooktop, a lava-louças e a pia nessa parede (mais compridas do que ela, como o modelo mede), o vaso e um objeto no peitoril
    da janela acima da pia, e o L da bancada na parede da direita, do canto até a geladeira, junto do vão."""
    return {
        "nome": "Casa térrea",
        "percurso": ["sala", "cozinha"],
        "comodos": [
            {"id": "sala", "nome": "Sala", "tipo": "sala", "largura": 4.0, "profundidade": 4.0,
             "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.5, "cozinha", largura=2.7)]},
            {"id": "cozinha", "nome": "Cozinha", "tipo": "cozinha", "largura": 3.6, "profundidade": 4.1, "entrada": {"de": "sala"},
             "aberturas": [ab("vao", "entrada", 0.5, "sala", largura=2.7, e_entrada=True), ab("porta", "fundo", 0.16, "quintal", largura=1.05),
                           ab("janela", "fundo", 0.75, largura=1.4, peitoril=1.05)],
             "moveis": [
                 {"id": "bancada_coccao", "tipo": "bancada", "descricao": "bancada do cooktop, logo à direita da porta", "parede": "fundo", "posicao": 0.41,
                  "largura": 0.72, "profundidade": 0.6, "altura": 0.9},
                 {"tipo": "cooktop", "descricao": "cooktop", "sobre": "bancada_coccao", "largura": 0.58, "profundidade": 0.5, "altura": 0.05},
                 {"tipo": "forno", "descricao": "forno embutido sob o cooktop", "parede": "fundo", "posicao": 0.41, "largura": 0.6, "profundidade": 0.55,
                  "altura": 0.57, "altura_do_chao": 0.21},
                 {"tipo": "lava_loucas", "descricao": "lava-louças", "parede": "fundo", "posicao": 0.57, "largura": 0.45, "profundidade": 0.6, "altura": 0.84},
                 {"tipo": "pia_cozinha", "descricao": "pia sob a janela até o canto direito", "parede": "fundo", "posicao": 0.82, "largura": 1.38,
                  "profundidade": 0.6},
                 {"tipo": "planta", "descricao": "vaso de planta no peitoril da janela", "parede": "fundo", "posicao": 0.8, "largura": 0.25,
                  "profundidade": 0.22, "altura": 0.26, "altura_do_chao": 1.05},
                 {"tipo": "objeto", "descricao": "objeto baixo no peitoril, à esquerda do vaso", "parede": "fundo", "posicao": 0.69, "largura": 0.29,
                  "profundidade": 0.17, "altura": 0.17, "altura_do_chao": 1.05},
                 {"tipo": "bancada", "descricao": "braço do L, do canto da pia até a geladeira", "parede": "direita", "posicao": 0.52, "largura": 2.65,
                  "profundidade": 0.6, "altura": 0.9},
                 {"tipo": "geladeira", "descricao": "geladeira na ponta da bancada", "parede": "direita", "posicao": 0.1, "largura": 0.73,
                  "profundidade": 0.72},
             ]},
        ],
    }


def test_an_l_shaped_kitchen_fits_without_things_inside_each_other_and_stays_put():
    """A parede do fundo mais curta que o que o modelo mediu é arrumada de novo (a lava-louças não acaba dentro da bancada), as
    duas pernas do L dividem o canto, a geladeira fica fora da bancada, o vaso e o objeto do peitoril ficam onde estavam (acima
    do tampo, não se pisam com ele) e nenhuma porta é tapada. E o ajuste pelo croqui devolvido igual não mexe em nada."""
    plan = assemble(cozinha_em_l())
    assert door_free(plan) == []
    kitchen = [it for it in plan["items"] if it["room"] == "cozinha" and not it["on"] and CATALOG[it["type"]].solid and CATALOG[it["type"]].mount == "piso"]
    counters = {"bancada", "pia_cozinha"}
    for i, a in enumerate(kitchen):
        for b in kitchen[i + 1:]:
            ax, az = footprint(a)
            bx, bz = footprint(b)
            ox = min(a["x"] + ax, b["x"] + bx) - max(a["x"] - ax, b["x"] - bx)
            oz = min(a["z"] + az, b["z"] + bz) - max(a["z"] - az, b["z"] - bz)
            if ox <= 0.03 or oz <= 0.03 or "forno" in (a["type"], b["type"]):  # (o forno é embutido na bancada do cooktop)
                continue
            high = max(a, b, key=lambda it: it.get("y") or 0.0)
            assert (high.get("y") or 0.0) >= (min(a, b, key=lambda it: it.get("y") or 0.0))["h"] - 0.01 or (
                {a["type"], b["type"]} <= counters and a["wall"] != b["wall"] and min(ox, oz) <= 0.65), (a["id"], b["id"], ox, oz)
    sill = {it["type"]: it for it in plan["items"] if it["room"] == "cozinha" and (it.get("y") or 0.0) > 1.0}
    pia = next(it for it in plan["items"] if it["type"] == "pia_cozinha")
    along = "x" if pia["wall"] in ("n", "s") else "z"
    assert set(sill) == {"planta", "objeto"} and all(it["wall"] == pia["wall"] for it in sill.values())
    for it in sill.values():  # no peitoril, por cima da pia, onde o croqui pôs — não empurrados para o canto, um dentro do outro
        assert abs(it[along] - pia[along]) <= pia["w"] / 2, it["id"]
    assert abs(sill["planta"][along] - sill["objeto"][along]) >= (sill["planta"]["w"] + sill["objeto"]["w"]) / 2 - 0.01
    again = apply_room_sketch(plan, "cozinha", room_to_sketch(plan, "cozinha"))
    for it in plan["items"]:
        b = by_id(again["items"])[it["id"]]
        assert (b["x"], b["z"], b["w"], b["d"]) == pytest.approx((it["x"], it["z"], it["w"], it["d"]), abs=0.01), it["id"]


# =============================================================================== 5. o que fica "sobre" sem nada embaixo
def test_a_thing_meant_to_sit_on_something_goes_to_the_floor_without_a_support():
    """A TV "diretamente no chão" (tipo de pôr em cima de outro, sem apoio no croqui) vai ao chão; a "fixada na parede" fica na
    altura de parede; a que o modelo deu altura do chão fica nela; a que está no rack fica em cima dele."""
    sk = sobrado()
    by_id(sk["comodos"])["sala"]["moveis"] += [
        {"tipo": "tv", "descricao": "televisor preto diretamente no chão, encostado na parede do fundo", "parede": "fundo", "posicao": 0.3, "largura": 1.1},
        {"tipo": "tv", "descricao": "TV de tela plana fixada na parede, em frente ao sofá", "parede": "direita", "posicao": 0.5, "largura": 1.2},
        {"tipo": "microondas", "descricao": "micro-ondas", "parede": "entrada", "posicao": 0.8, "altura_do_chao": 1.2},
        {"id": "rack", "tipo": "rack", "descricao": "rack baixo", "parede": "entrada", "posicao": 0.25, "largura": 1.6},
        {"tipo": "tv", "descricao": "TV no rack", "sobre": "rack", "largura": 1.0},
    ]
    plan = assemble(sk)
    tvs = {it["label"][:12]: it for it in plan["items"] if it["type"] in ("tv", "microondas")}
    assert tvs["televisor pr"]["y"] == 0.0 and tvs["TV de tela p"]["y"] == CATALOG["tv"].y and tvs["micro-ondas"]["y"] == 1.2
    rack = next(it for it in plan["items"] if it["type"] == "rack")
    assert tvs["TV no rack"]["on"] == rack["id"] and tvs["TV no rack"]["y"] == pytest.approx(rack["h"])
    again = apply_room_sketch(plan, "sala", room_to_sketch(plan, "sala"))
    assert {it["id"]: it["y"] for it in again["items"]} == {it["id"]: it["y"] for it in plan["items"]}


def test_a_thing_put_by_a_counter_without_sobre_sits_on_the_counter():
    """O micro-ondas "no canto da bancada", que o croqui pôs na parede dela sem dizer `sobre`: fica no tampo (antes, ia ao chão,
    dentro do balcão). O `sobre` que não se acha não vai parar no tampo que estiver por perto."""
    plan = assemble({"percurso": ["cozinha"], "comodos": [{"id": "cozinha", "nome": "Cozinha", "tipo": "cozinha", "largura": 3.0, "profundidade": 3.0,
                     "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True)],
                     "moveis": [{"id": "bancada", "tipo": "bancada", "descricao": "bancada da pia", "parede": "fundo", "posicao": 0.5, "largura": 2.4},
                                {"tipo": "microondas", "descricao": "micro-ondas branco no canto da bancada", "parede": "fundo", "posicao": 0.8},
                                {"tipo": "eletro", "descricao": "rádio", "parede": "fundo", "posicao": 0.3, "sobre": "?!"}]}]})
    items = {it["type"]: it for it in plan["items"]}
    assert items["microondas"]["on"] == items["bancada"]["id"] and items["microondas"]["y"] == pytest.approx(items["bancada"]["h"])
    assert items["eletro"]["on"] is None


# =============================================================================== a janela descrita dos dois lados da parede
def test_the_same_window_seen_from_both_sides_is_one_and_the_door_beside_it_stays():
    """A sala diz "janela voltada para a varanda", a varanda diz "janela da sala": é uma janela só. Duas, no mesmo lugar dos dois
    lados da parede, tomavam a parede inteira — e a porta entre a varanda e a sala, ao lado delas, ficava sem lugar no desenho."""
    sk = {
        "percurso": ["varanda", "sala"],
        "comodos": [
            {"id": "varanda", "nome": "Varanda", "tipo": "varanda", "externo": True, "largura": 4.0, "profundidade": 3.0,
             "aberturas": [ab("vao", "entrada", 0.5, "rua", e_entrada=True), ab("porta", "fundo", 0.85, "sala", largura=0.9),
                           ab("janela", "fundo", 0.35, largura=2.6)]},
            {"id": "sala", "nome": "Sala", "tipo": "sala", "largura": 4.0, "profundidade": 4.0, "entrada": {"de": "varanda"},
             "aberturas": [ab("porta", "entrada", 0.85, "varanda", largura=0.9, e_entrada=True), ab("janela", "entrada", 0.35, largura=2.15)]},
        ],
    }
    plan = assemble(sk)
    windows = [op for op in plan["openings"] if op["kind"] == "janela"]
    assert [op["room"] for op in windows] == ["sala"]  # a do cômodo coberto
    door = next(op for op in plan["openings"] if op["kind"] == "porta" and op.get("to"))
    rooms = by_id(plan["rooms"])
    win = windows[0]
    d0 = rooms[door["room"]]["x"] + door["offset"]
    w0 = rooms[win["room"]]["x"] + win["offset"]
    assert abs(d0 - w0) >= (door["width"] + win["width"]) / 2  # a porta não fica embaixo da janela
    # no mesmo lugar, mas uma alta (basculante a 1,65 m) e outra baixa (a 1,0 m): são duas janelas, ficam as duas
    by_id(sk["comodos"])["varanda"]["aberturas"][2]["peitoril"] = 1.65
    by_id(sk["comodos"])["sala"]["aberturas"][1]["peitoril"] = 1.0
    assert sorted(op["room"] for op in assemble(sk)["openings"] if op["kind"] == "janela") == ["sala", "varanda"]


# =============================================================================== andando pela casa, como o painel
def straight_on_a_wall() -> dict:
    """A sala com a escada reta de 3 × 1 m encostada na parede do fundo, o corredor de cima e um quarto."""
    return {
        "pavimentos": [{"id": "terreo"}, {"id": "cima"}],
        "percurso": ["sala", "corredor", "quarto"],
        "comodos": [
            {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "largura": 5.0, "profundidade": 4.2, "pe_direito": 2.7,
             "aberturas": [ab("porta", "entrada", 0.3, "rua", e_entrada=True), ab("vao", "fundo", 0.5, "corredor")],
             "moveis": [{"tipo": "escada", "descricao": "escada reta de concreto encostada na parede do fundo", "parede": "fundo", "posicao": 0.5,
                         "largura": 3.0, "profundidade": 1.0, "altura": 2.9},
                        {"tipo": "sofa", "descricao": "sofá cinza", "parede": "esquerda", "posicao": 0.35, "largura": 2.0}]},
            {"id": "corredor", "nome": "Corredor", "tipo": "corredor", "pavimento": "cima", "largura": 2.0, "profundidade": 1.2,
             "entrada": {"de": "sala", "como": "escada"}, "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True), ab("porta", "fundo", 0.5, "quarto")]},
            {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "cima", "largura": 3.4, "profundidade": 3.2, "entrada": {"de": "corredor"},
             "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)], "moveis": [{"tipo": "cama_casal", "parede": "fundo", "posicao": 0.5}]},
        ],
    }


def upstairs(corridor: tuple[float, float] = (3.0, 1.2)) -> list[dict]:
    """O corredor de cima, onde a escada da sala chega, e o quarto ao lado dele."""
    return [{"id": "corredor", "nome": "Corredor", "tipo": "corredor", "pavimento": "cima", "largura": corridor[0], "profundidade": corridor[1],
             "pe_direito": 2.6, "entrada": {"de": "sala", "como": "escada"},
             "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True), ab("porta", "direita", 0.5, "quarto")]},
            {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "cima", "largura": 3.2, "profundidade": 3.4, "entrada": {"de": "corredor"},
             "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)]}]


def straight_in_a_corner(wall: str, pos: float) -> dict:
    """A sala de 5,5 × 5 m com a escada reta de 3,2 × 1 m encostada na parede `wall`, numa ponta dela (`pos`)."""
    return {"pavimentos": [{"id": "terreo"}, {"id": "cima"}], "percurso": ["sala", "corredor", "quarto"],
            "comodos": [{"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "largura": 5.5, "profundidade": 5.0, "pe_direito": 2.7,
                         "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.3, "corredor")],
                         "moveis": [{"tipo": "escada", "descricao": "escada reta de concreto", "parede": wall, "posicao": pos, "largura": 3.2,
                                     "profundidade": 1.0, "altura": 2.9}]},
                        *upstairs()]}


@pytest.mark.parametrize("pos", [0.05, 0.95])
@pytest.mark.parametrize("wall", ["fundo", "esquerda", "direita", "entrada"])
def test_a_straight_stair_in_a_corner_arrives_away_from_it(wall, pos):
    """A reta deitada numa ponta da parede: o pé fica no canto e a chegada lá em cima vai para longe dele, sobre o chão da sala —
    também nos cantos sul e leste, que o desenho não enxerga (a planta dá a posição a partir do canto noroeste): ali, sem parede
    conhecida, a chegada fica na ponta que dá para o norte ou o oeste. Antes, ela chegava na parede do canto e o corredor de
    cima ficava para fora da casa."""
    plan = assemble(straight_in_a_corner(wall, pos))
    sala, lay = by_id(plan["rooms"])["sala"], world_arrival(plan, stair_of(plan, "sala"))
    assert front_gap(sala, lay) >= LANDING, lay


def foot_by_the_sofa() -> dict:
    """A escada reta solta no meio da sala, com o pé virado para a parede do sofá."""
    return {"pavimentos": [{"id": "terreo"}, {"id": "cima"}], "percurso": ["sala", "corredor", "quarto"],
            "comodos": [{"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "largura": 5.5, "profundidade": 5.0, "pe_direito": 2.7,
                         "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.3, "corredor")],
                         "moveis": [{"tipo": "sofa", "descricao": "sofá cinza de três lugares", "parede": "esquerda", "posicao": 0.5, "largura": 2.0},
                                    {"tipo": "escada", "descricao": "escada reta de concreto", "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5,
                                     "voltado_para": "esquerda", "largura": 1.0, "profundidade": 3.2, "altura": 2.9}]},
                        *upstairs()]}


def test_furniture_leaves_the_foot_of_the_stair_free():
    """O sofá encostado na parede para onde o pé da escada dá sai da frente do primeiro degrau (corre ao longo da parede dele),
    como os móveis saem do patamar lá em cima: com 17 cm entre os dois, o pavimento de cima ficava sem caminho."""
    plan = assemble(foot_by_the_sofa())
    sala, stair = by_id(plan["rooms"])["sala"], stair_of(plan, "sala")
    lay = world_arrival(plan, stair)
    sofa = next(it for it in plan["items"] if it["type"] == "sofa")
    hx, hz = footprint(sofa)
    sx0, sz0, sx1, sz1 = sala["x"] + sofa["x"] - hx, sala["z"] + sofa["z"] - hz, sala["x"] + sofa["x"] + hx, sala["z"] + sofa["z"] + hz
    assert lay["foot"] and all(min(sx1, f[2]) - max(sx0, f[0]) <= 0.02 or min(sz1, f[3]) - max(sz0, f[1]) <= 0.02 for f in lay["foot"])


@needs_node
@pytest.mark.parametrize("make", [sobrado, straight_on_a_wall, foot_by_the_sofa, lambda: straight_in_a_corner("esquerda", 0.05),
                                  lambda: straight_in_a_corner("entrada", 0.95)],
                         ids=["escada_em_L_na_caixa", "reta_na_parede", "pe_junto_do_sofa", "reta_no_canto_sudoeste", "reta_no_canto_sudeste"])
def test_every_room_is_reachable_on_foot(make, tmp_path):
    """O modo caminhar do painel (viewer-walk.js, com a casa de house.js) sai da porta da rua e chega a cada cômodo: sobe pelos
    degraus desenhados (não pela rampa de reserva), sai da escada no cômodo de chegada e anda dali até as portas dele. A reta
    deitada na parede começa pela ponta (no canto, chega-se a ela pela frente), com o sofá ao lado do pé. E segurando a tecla
    de andar na vista de olhos — com o olhar parado ou acompanhando — quem está no pé sobe a escada inteira: a em L com leque
    travava na curva, indo e voltando."""
    from brain.map3d.catalog import catalog_json

    plan = assemble(make())
    src, cat = tmp_path / "planta.json", tmp_path / "catalogo.json"
    src.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    cat.write_text(json.dumps(catalog_json(), ensure_ascii=False), encoding="utf-8")
    out = subprocess.run([NODE, "tests/js/walk_check.mjs", str(src), str(cat)], cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr[-3000:]
    got = json.loads(out.stdout)
    arrival_room = next(r["id"] for r in plan["rooms"] if r["id"] == "corredor")
    assert [(L["drawn"], L["exit"]) for L in got["links"]] == [(True, arrival_room)]
    assert {rid: r["reached"] for rid, r in got["rooms"].items()} == {r["id"]: True for r in plan["rooms"]}
    assert max(r["stairs"] for r in got["rooms"].values()) == 1
    assert all(L["keys"] == {"fixed": True, "follow": True} for L in got["links"]), got["links"]
