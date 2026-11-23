"""Casa 3D — a escada que sobe num poço fechado e chega no lado comprido de um corredor.

Até aqui, o cômodo onde a escada chega lá em cima sempre cobria a caixa inteira dela, com o vão aberto no piso, guarda-corpo em
volta e uma passagem de cada lado do vão (a galeria, o mezanino): o corredor de 3,4 × 1,3 m que o croqui descrevia virava um
salão em U de 18 m² em volta do buraco. Muita escada de sobrado não é assim: ela sobe entre paredes e desemboca por um vão na
parede do corredor, que é só a faixa que liga a chegada às portas.

A regra: o cômodo de cima, fechado, que mede a abertura por onde a escada chega com a largura do lance (até SHAFT_FIT a mais) — uma
passagem numa parede, não um lado inteiro aberto — tem o poço fechado; o que não diz a largura fica galeria, como sempre (os
testes do sobrado em test_map3d_stairs.py). O dono pode dizer de vez (`vao_escada`: "fechado" ou "aberto" no croqui do cômodo).
O poço vira um cômodo de escada lá em cima, sobre a caixa, com as paredes até o teto e sem piso; o cômodo de chegada fica à
frente dele, com as medidas do croqui; a área que saía do salão vai para os quartos em volta. Ao terminar a subida, o olhar do
modo caminhar vira para o corredor. As casas daqui são inventadas.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from brain.map3d.catalog import catalog_json
from brain.map3d.layout import END_SNAP, LANDING, WELL_GAP, apply_room_sketch, assemble, room_to_sketch
from brain.map3d.schema import OPPOSITE, normalize_plan, opening_xz
from test_map3d_stairs import by_id, front_gap, sobrado, stair_of, world_arrival

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="sem o Node no PATH")


def fechado(corredor: tuple[float, float] = (3.0, 1.2), largura: float | None = 1.0, **said) -> dict:
    """O sobrado de teste com o corredor de cima medindo a chegada da escada como um vão de `largura` na parede (ou dizendo
    `vao_escada`): o banheiro à direita de quem chega, o quarto à esquerda e o escritório na parede de trás, do lado direito."""
    sk = sobrado(corredor)
    corr = by_id(sk["comodos"])["corredor"]
    if largura is not None:
        corr["aberturas"][0]["largura"] = largura
    corr.update(said)
    return sk


def shaft_of(plan: dict) -> dict:
    [room] = [r for r in plan["rooms"] if r["level"] == "cima" and r["type"] == "escada"]
    return room


def box_of(r: dict) -> tuple[float, float, float, float]:
    return r["x"], r["z"], r["x"] + r["w"], r["z"] + r["d"]


def overlap(a: tuple, b: tuple) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def door_between(plan: dict, a: str, b: str) -> dict:
    [op] = [o for o in plan["openings"] if {o["room"], o.get("to")} == {a, b}]
    return op


def along(plan: dict, op: dict) -> tuple[float, float]:
    """O trecho [lo, hi] da abertura ao longo da parede dela, no mundo."""
    x, z = opening_xz(by_id(plan["rooms"])[op["room"]], op)
    c = x if op["wall"] in ("n", "s") else z
    return c - op["width"] / 2, c + op["width"] / 2


# =============================================================================== 1. a faixa à frente do poço
def test_a_stair_between_walls_arrives_on_the_long_side_of_a_strip():
    """Com a chegada medida como um vão de 1 m na parede, a escada sobe num poço fechado: um cômodo de escada lá em cima, sobre
    a caixa, sem escada própria; o corredor fica todo à frente da borda de chegada, virado como quem chega, com as medidas do
    croqui (uma faixa, não um salão) e o vão de chegada no meio da parede de trás, da largura do lance. O banheiro e o quarto
    ficam nas pontas; o escritório, na parede de trás, ao lado do poço."""
    plan = assemble(fechado())
    rooms = by_id(plan["rooms"])
    lay = world_arrival(plan, stair_of(plan, "caixa"))
    corr, shaft = rooms["corredor"], shaft_of(plan)
    bx0, bz0, bx1, bz1 = lay["box"]
    assert lay["exit"] == "o" and corr["heading"] == "o"
    # o poço cobre a caixa (com a folga até a parede) e não tem escada nem móvel nenhum
    sx0, sz0, sx1, sz1 = box_of(shaft)
    assert sx0 <= bx0 + 0.01 and sz0 <= bz0 - 0.06 and sx1 >= bx1 + 0.06 and sz1 >= bz1 + 0.06
    assert not [it for it in plan["items"] if it["room"] == shaft["id"]]
    # o corredor fica à frente da borda de chegada: encosta no poço pela parede de trás e não pisa na caixa
    assert overlap(box_of(corr), lay["box"]) < 1e-6 and corr["x"] + corr["w"] == pytest.approx(bx0, abs=0.02)
    assert front_gap(corr, lay) >= LANDING
    long_side, short_side = max(corr["w"], corr["d"]), min(corr["w"], corr["d"])
    assert corr["d"] > corr["w"] and short_side <= 1.2 + 0.3 and long_side <= 3.0 + 1.3 and corr["w"] * corr["d"] <= 6.5
    # o vão por onde a escada desemboca: na parede entre o poço e o corredor, na borda de chegada, da largura do lance
    vao = door_between(plan, shaft["id"], "corredor")
    lo, hi = along(plan, vao)
    assert vao["kind"] == "vao" and vao["width"] == pytest.approx(lay["fw"], abs=0.06)
    assert (lo + hi) / 2 == pytest.approx((lay["edge"][1] + lay["edge"][3]) / 2, abs=0.05)
    # as portas: banheiro e quarto nas pontas (paredes n e s do corredor), o escritório na parede de trás, fora do trecho do poço
    assert door_between(plan, "corredor", "banheiro")["wall"] == ("n" if door_between(plan, "corredor", "banheiro")["room"] == "corredor" else "s")
    assert opening_xz(rooms[door_between(plan, "corredor", "quarto")["room"]], door_between(plan, "corredor", "quarto"))[1] == pytest.approx(
        corr["z"] + corr["d"], abs=0.02)
    esc = door_between(plan, "corredor", "escritorio")
    ex, _ez = opening_xz(rooms[esc["room"]], esc)
    lo, hi = along(plan, esc)
    assert ex == pytest.approx(bx0, abs=0.02) and (hi <= sz0 + 0.01 or lo >= sz1 - 0.01)
    # ninguém mais lá em cima pisa no poço, e todo cômodo de cima ficou com porta
    for r in plan["rooms"]:
        if r["level"] == "cima" and r["id"] != shaft["id"]:
            assert overlap(box_of(r), box_of(shaft)) < 1e-3, r["id"]
    assert any("fechei os lados do vão" in w and w.startswith("Corredor de cima:") for w in plan["meta"]["warnings"])
    assert not any("aumentei de 3.0 × 1.2" in w for w in plan["meta"]["warnings"])
    assert plan == normalize_plan(plan)


def test_the_floor_the_corridor_gave_up_goes_to_the_rooms():
    """O mesmo sobrado como galeria (o croqui não diz a largura da chegada) e com o poço fechado: o corredor encolhe para a faixa,
    e os quartos não perdem nada — ficam com o piso que era do salão. A ponta da faixa que passaria do poço só uns centímetros
    vai até a linha dele: o quarto dessa ponta encosta no poço, sem tira sem piso entre os dois."""
    open_, closed = assemble(sobrado()), assemble(fechado())
    a, b = by_id(open_["rooms"]), by_id(closed["rooms"])
    area = lambda r: r["w"] * r["d"]  # noqa: E731
    assert area(b["corredor"]) < 0.35 * area(a["corredor"])
    rooms = ("banheiro", "quarto", "escritorio")
    assert sum(area(b[r]) for r in rooms) >= sum(area(a[r]) for r in rooms)
    said = {r["id"]: r["largura"] * r["profundidade"] for r in fechado()["comodos"]}
    for rid in rooms:
        assert area(b[rid]) >= 0.85 * said[rid], rid
    shaft, corr, quarto = shaft_of(closed), b["corredor"], b["quarto"]
    s_end = shaft["z"] + shaft["d"]
    assert corr["z"] + corr["d"] == pytest.approx(s_end, abs=0.02) or corr["z"] + corr["d"] - s_end >= END_SNAP
    assert quarto["z"] == pytest.approx(s_end, abs=0.02) and quarto["x"] + quarto["w"] >= shaft["x"] + shaft["w"] - 0.1


@pytest.mark.parametrize("desc,size,fw", [("escada reta entre paredes", (1.0, 3.2), 0.9), ("escada reta de madeira", (3.4, 1.0), 1.0),
                                          ("escada em U com patamar, vira à esquerda", (2.2, 2.0), 1.0)], ids=["reta_funda", "reta_deitada", "u"])
def test_every_shape_of_stair_can_climb_in_a_shaft(desc, size, fw):
    """A reta (subindo para dentro ou deitada ao longo da caixa) e a em U também: o poço cobre a caixa, o cômodo de chegada fica à
    frente da borda, virado como quem chega, e nenhum outro cômodo pisa no poço."""
    stair = {"tipo": "escada", "descricao": desc, "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5, "voltado_para": "entrada",
             "largura": size[0], "profundidade": size[1], "altura": 2.9}
    sk = sobrado(corredor=(4.0, 1.2), escada=stair)
    by_id(sk["comodos"])["corredor"]["aberturas"][0]["largura"] = fw
    plan = assemble(sk)
    corr, lay, shaft = by_id(plan["rooms"])["corredor"], world_arrival(plan, stair_of(plan, "caixa")), shaft_of(plan)
    assert overlap(box_of(shaft), lay["box"]) >= 0.99 * (lay["box"][2] - lay["box"][0]) * (lay["box"][3] - lay["box"][1])
    assert overlap(box_of(corr), lay["box"]) < 1e-6 and front_gap(corr, lay) >= LANDING and corr["heading"] == lay["exit"]
    assert door_between(plan, shaft["id"], "corredor")["kind"] == "vao"
    for r in plan["rooms"]:
        if r["level"] == "cima" and r["id"] != shaft["id"]:
            assert overlap(box_of(r), box_of(shaft)) < 1e-3, (desc, r["id"])


# =============================================================================== 2. quem decide: o croqui e o dono
def test_the_owner_says_how_the_stair_well_is_and_a_porch_stays_open():
    """`vao_escada` no croqui do cômodo de cima vence a largura: "fechado" sem largura dita fecha; "aberto" com a largura do lance
    fica galeria. A chegada medida como um vão de 1 m numa varanda (aberta) não fecha nada."""
    closed = assemble(fechado(largura=None, vao_escada="fechado"))
    assert shaft_of(closed) and by_id(closed["rooms"])["corredor"]["w"] * by_id(closed["rooms"])["corredor"]["d"] <= 6.5
    opened = assemble(fechado(vao_escada="aberto, com guarda-corpo"))
    assert not [r for r in opened["rooms"] if r["level"] == "cima" and r["type"] == "escada"]
    corr, lay = by_id(opened["rooms"])["corredor"], world_arrival(opened, stair_of(opened, "caixa"))
    assert corr["x"] <= lay["box"][0] - WELL_GAP + 0.02 and corr["x"] + corr["w"] >= lay["box"][2] + WELL_GAP - 0.02
    porch = fechado(largura=0.95)
    by_id(porch["comodos"])["corredor"].update(tipo="varanda", externo=True)
    plan = assemble(porch)
    assert not [r for r in plan["rooms"] if r["level"] == "cima" and r["type"] == "escada"]
    assert overlap(box_of(by_id(plan["rooms"])["corredor"]), world_arrival(plan, stair_of(plan, "caixa"))["box"]) > 0


# =============================================================================== 3. olhar de novo não desfaz
def test_looking_again_at_the_rooms_around_the_shaft_keeps_it():
    """A ida e volta pelo croqui (o "Ajustar com palavras" que não mexe nas medidas) não tira nada do lugar — nem o corredor, nem o
    poço, nem o vizinho; o croqui novo do corredor, como o modelo escreve (a chegada "leva à" caixa de baixo), refaz a faixa à
    frente do poço e mantém o vão de chegada; com medidas novas, a faixa muda mas continua à frente do poço, que fica onde está."""
    plan = assemble(fechado())
    shaft = shaft_of(plan)

    def where(p: dict) -> tuple:
        rooms = by_id(p["rooms"])
        ops = sorted((tuple(round(v, 2) for v in opening_xz(rooms[o["room"]], o)), round(o["width"], 2), frozenset((o["room"], o.get("to"))))
                     for o in p["openings"] if o["kind"] != "janela")
        return {r["id"]: (r["x"], r["z"], r["w"], r["d"]) for r in p["rooms"]}, ops

    before = where(plan)
    for rid in ("corredor", shaft["id"], "escritorio", "banheiro"):
        assert where(apply_room_sketch(plan, rid, room_to_sketch(plan, rid))) == before, rid
    sk = by_id(fechado()["comodos"])["corredor"]
    again = apply_room_sketch(plan, "corredor", sk)
    assert where(again)[0] == before[0]
    assert door_between(again, shaft["id"], "corredor")["width"] == pytest.approx(door_between(plan, shaft["id"], "corredor")["width"])
    wider = apply_room_sketch(plan, "corredor", {**sk, "largura": 3.4, "profundidade": 1.5})
    rooms, lay = by_id(wider["rooms"]), world_arrival(wider, stair_of(wider, "caixa"))
    assert box_of(rooms[shaft["id"]]) == pytest.approx(box_of(shaft), abs=0.011)
    assert overlap(box_of(rooms["corredor"]), lay["box"]) < 1e-6 and rooms["corredor"]["w"] == pytest.approx(1.5, abs=0.02)
    assert door_between(wider, shaft["id"], "corredor")["kind"] == "vao"
    assert len([w for w in wider["meta"]["warnings"] if "fechei os lados do vão" in w]) == 1


# =============================================================================== 4. a casa desenhada e o caminhar
def run_node(script: str, plan: dict, tmp_path: Path, *extra: str) -> dict:
    src = tmp_path / "planta.json"
    src.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    args = [NODE, script, str(src)]
    if extra:
        cat = tmp_path / "catalogo.json"
        cat.write_text(json.dumps(catalog_json(), ensure_ascii=False), encoding="utf-8")
        args.append(str(cat))
    out = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr[-3000:]
    return json.loads(out.stdout)


@needs_node
def test_the_shaft_is_walled_to_the_ceiling_with_no_railing(tmp_path):
    """Na casa montada (house.js): lá em cima o poço inteiro é vão — de parede a parede, sem piso nem guarda-corpo —, os quatro
    lados dele são parede (a da chegada com o vão da escada) e as paredes da caixa embaixo sobem até a laje. A galeria continua
    com o guarda-corpo em volta do vão."""
    plan = assemble(fechado())
    got = run_node("tests/js/stair_well.mjs", plan, tmp_path)
    shaft = shaft_of(plan)
    sx0, sz0, sx1, sz1 = box_of(shaft)
    [hole] = got["levels"]["cima"]["holes"]
    assert hole[0] <= sx0 + 0.07 and hole[1] <= sz0 + 0.07 and hole[2] >= sx1 - 0.07 and hole[3] >= sz1 - 0.07
    assert got["levels"]["cima"]["rails"] == []
    mine = [w for w in got["walls"] if shaft["id"] in (w["roomA"], w["roomB"])]
    for axis, pos, lo, hi in (("x", sz0, sx0, sx1), ("x", sz1, sx0, sx1), ("z", sx0, sz0, sz1), ("z", sx1, sz0, sz1)):
        run = sum(w["b"] - w["a"] for w in mine if w["axis"] == axis and abs(w["pos"] - pos) < 0.02 and w["kind"] in ("interna", "externa"))
        assert run == pytest.approx(hi - lo, abs=0.02), (axis, pos)
    assert any({d["a"], d["b"]} == {shaft["id"], "corredor"} and abs(d["width"] - 1.0) < 0.06 for d in got["doorways"])
    up = next(lv["elevation"] for lv in plan["levels"] if lv["id"] == "cima")
    low = [w for w in got["walls"] if "caixa" in (w["roomA"], w["roomB"]) and w["level"] == "terreo" and w["kind"] in ("interna", "externa")]
    assert low and all(w["height"] >= up - 0.12 - 0.01 for w in low)
    galeria = run_node("tests/js/stair_well.mjs", assemble(sobrado()), tmp_path)
    assert galeria["levels"]["cima"]["rails"]


@needs_node
def test_after_climbing_the_eyes_turn_to_the_corridor(tmp_path):
    """No modo caminhar, sobe-se pelos degraus até o corredor, e todo cômodo se alcança a pé. Quem termina a subida pelas teclas
    fica de frente para a parede do outro lado do corredor: o olhar vira para o corredor — ao longo dele, para o lado da porta
    mais perto (aqui, o escritório e o banheiro, ao norte) —, e não fica na parede."""
    plan = assemble(fechado())
    got = run_node("tests/js/walk_check.mjs", plan, tmp_path, "catalogo")
    [link] = got["links"]
    assert (link["drawn"], link["exit"]) == (True, "corredor") and link["keys"] == {"fixed": True, "follow": True}
    assert all(r["reached"] for rid, r in got["rooms"].items() if rid != shaft_of(plan)["id"])
    assert link["climb"] == 90                       # sobe olhando para o oeste, para a parede do outro lado do corredor
    assert link["face"] == 0 and link["settled"] == 0  # e vira para o norte, ao longo do corredor
