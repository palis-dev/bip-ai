"""Casa 3D, a montagem com precisão (`brain/map3d/layout.py`): a trajetória medida no vídeo decidindo o giro dos cômodos (e da
escada), o pavimento de cima cobrindo o de baixo, o corredor com parede para as portas que serve, o cômodo do tamanho do que
há dentro dele e nenhum móvel flutuando. Casas sintéticas — nada de casa de verdade, nada de rede."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from brain.map3d.catalog import catalog_json
from brain.map3d.layout import BED_SIDE, CIRC, FRONT, _supported, apply_room_sketch, assemble, room_to_sketch
from brain.map3d.schema import footprint, opening_xz
from brain.map3d.stairs import arrival

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="sem o Node no PATH")
L_LEFT = ("Escada em L, com 1 m de largura útil. Quem vem da sala sobe junto à parede da direita; degraus em leque fazem a curva de 90° à "
          "esquerda e o lance de cima sobe reto até o corredor.")


def ab(tipo: str, parede: str, posicao, leva_a: str | None = None, **kw) -> dict:
    return {"tipo": tipo, "parede": parede, "posicao": posicao, **({"leva_a": leva_a} if leva_a else {}), **kw}


def by_id(rows: list[dict]) -> dict[str, dict]:
    return {r["id"]: r for r in rows}


def traj(rooms: dict[str, tuple], turns: list[dict] | None = None) -> dict:
    """A trajetória do contrato (trajectory.py): {cômodo: (rumo, confiança, entrada ou None)}."""
    return {"versao": 1, "fonte": "video", "comodos": {k: {"rumo": r, "confianca": c, "entrada": at} for k, (r, c, at) in rooms.items()},
            "viradas": turns or [], "caminho": [], "escala_m": 0.8, "obs": "sintética"}


def two_rooms(side: str = "direita", quarto_says: bool = True) -> dict:
    """A sala e o quarto. O croqui da sala põe a porta do quarto na parede `side` (o modelo erra esquerda/direita)."""
    sala = [ab("porta", "entrada", 0.5, "rua", e_entrada=True)] + ([ab("porta", side, 0.5, "quarto")] if side else [])
    return {"pavimentos": [{"id": "terreo"}], "percurso": ["sala", "quarto"], "comodos": [
        {"id": "sala", "nome": "Sala", "tipo": "sala", "largura": 4.0, "profundidade": 5.0, "aberturas": sala},
        {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "largura": 3.0, "profundidade": 3.5, "entrada": {"de": "sala"},
         "aberturas": [ab("porta", "entrada", 0.5, "sala", e_entrada=True)] if quarto_says else []}]}


def sobrado(k: float = 0.8, trajectory: dict | None = None) -> dict:
    """Térreo de 7 × 8,2 m (sala na frente; cozinha, lavanderia e a caixa da escada em L atrás) e, em cima, o corredor onde a
    escada chega, com o banheiro, o quarto e o quarto do casal — medidos pelo "modelo" com `k` do tamanho (ele erra para menos)."""
    up = lambda v: round(v * k, 2)  # noqa: E731
    sk = {"nome": "Sobrado coberto", "pavimentos": [{"id": "terreo", "nome": "Térreo"}, {"id": "cima", "nome": "Andar de cima"}],
          "percurso": ["sala", "caixa", "corredor", "banheiro", "corredor", "quarto", "corredor", "suite"],
          "comodos": [
              {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "largura": 7.0, "profundidade": 4.5,
               "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.24, "cozinha"), ab("vao", "fundo", 0.74, "caixa")]},
              {"id": "cozinha", "nome": "Cozinha", "tipo": "cozinha", "pavimento": "terreo", "largura": 3.3, "profundidade": 3.7, "entrada": {"de": "sala"},
               "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True), ab("porta", "direita", 0.75, "lavanderia")]},
              {"id": "lavanderia", "nome": "Lavanderia", "tipo": "lavanderia", "pavimento": "terreo", "largura": 1.6, "profundidade": 3.7,
               "entrada": {"de": "cozinha"}, "aberturas": [ab("porta", "entrada", 0.5, "cozinha", e_entrada=True)]},
              {"id": "caixa", "nome": "Caixa da escada", "tipo": "escada", "pavimento": "terreo", "largura": 3.7, "profundidade": 2.1, "entrada": {"de": "sala"},
               "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True), ab("vao", "esquerda", 0.5, "corredor")],
               "moveis": [{"tipo": "escada", "descricao": L_LEFT, "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5, "voltado_para": "entrada",
                           "largura": 3.6, "profundidade": 2.0, "altura": 2.9}]},
              {"id": "corredor", "nome": "Corredor de cima", "tipo": "corredor", "pavimento": "cima", "largura": up(3.0), "profundidade": up(1.2),
               "entrada": {"de": "caixa", "como": "escada"},
               "aberturas": [ab("vao", "entrada", 0.5, "caixa", e_entrada=True), ab("porta", "direita", 0.5, "banheiro"), ab("porta", "esquerda", 0.5, "quarto"),
                             ab("porta", "fundo", 0.5, "suite")]},
              {"id": "banheiro", "nome": "Banheiro", "tipo": "banheiro", "pavimento": "cima", "largura": up(1.8), "profundidade": up(2.4),
               "entrada": {"de": "corredor"}, "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)],
               "moveis": [{"tipo": "vaso_sanitario", "parede": "esquerda", "posicao": 0.5}, {"tipo": "pia_banheiro", "parede": "direita", "posicao": 0.4, "largura": 0.8},
                          {"tipo": "box", "parede": "fundo", "posicao": 0.5, "largura": 0.9, "profundidade": 0.9}]},
              {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "cima", "largura": up(3.5), "profundidade": up(3.5), "entrada": {"de": "corredor"},
               "aberturas": [ab("porta", "entrada", 0.2, "corredor", e_entrada=True)],
               "moveis": [{"tipo": "cama_casal", "parede": "fundo", "posicao": 0.5, "largura": 1.6, "profundidade": 2.0},
                          {"tipo": "guarda_roupa", "parede": "direita", "posicao": 0.6, "largura": 1.8, "profundidade": 0.6}]},
              {"id": "suite", "nome": "Quarto do casal", "tipo": "quarto", "pavimento": "cima", "largura": up(3.4), "profundidade": up(3.6),
               "entrada": {"de": "corredor"}, "aberturas": [ab("porta", "entrada", 0.8, "corredor", e_entrada=True)],
               "moveis": [{"tipo": "cama_casal", "parede": "fundo", "posicao": 0.5, "largura": 1.6, "profundidade": 2.0}]},
          ]}
    if trajectory is not None:
        sk["trajetoria"] = trajectory
    return sk


def overlap(a: dict, b: dict) -> float:
    ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    oz = min(a["z"] + a["d"], b["z"] + b["d"]) - max(a["z"], b["z"])
    return ox * oz if ox > 0.01 and oz > 0.01 else 0.0


def on_shared_wall(plan: dict, op: dict) -> bool:
    rooms = by_id(plan["rooms"])
    a, b = rooms[op["room"]], rooms[op["to"]]
    px, pz = opening_xz(a, op)
    edge = {"n": abs(pz - b["z"] - b["d"]), "s": abs(pz - b["z"]), "l": abs(px - b["x"]), "o": abs(px - b["x"] - b["w"])}[op["wall"]]
    if op["wall"] in ("n", "s"):
        lo, hi, along = max(a["x"], b["x"]), min(a["x"] + a["w"], b["x"] + b["w"]), px
    else:
        lo, hi, along = max(a["z"], b["z"]), min(a["z"] + a["d"], b["z"] + b["d"]), pz
    return edge < 0.02 and lo - 0.02 <= along - op["width"] / 2 and along + op["width"] / 2 <= hi + 0.02


# =============================================================================== 1. a trajetória medida no vídeo
@pytest.mark.parametrize("rumo, conf, side", [(270.0, 0.9, "o"), (255.0, 0.8, "o"), (284.0, 0.7, "o"),  # ±15° de ruído: o mesmo giro
                                              (270.0, 0.3, "l"),   # confiança baixa: vale o croqui
                                              (225.0, 0.9, "l")])  # entre dois giros (45°): não decide
def test_the_measured_heading_decides_where_the_room_is(rumo, conf, side):
    """O croqui da sala põe o quarto à direita (leste); o vídeo mediu que quem entra no quarto olha para o oeste. Com confiança
    boa e o rumo perto de um múltiplo de 90°, o rumo manda: o quarto fica a oeste, virado para lá, e a porta da sala vai para a
    parede oeste, com aviso. Com confiança baixa ou o rumo a 45°, fica o croqui."""
    plan = assemble({**two_rooms("direita"), "trajetoria": traj({"sala": (0.0, 1.0, [0, 0]), "quarto": (rumo, conf, None)})})
    rooms = by_id(plan["rooms"])
    sala, quarto = rooms["sala"], rooms["quarto"]
    assert quarto["heading"] == side
    assert (quarto["x"] + quarto["w"] <= sala["x"] + 0.02) if side == "o" else (quarto["x"] >= sala["x"] + sala["w"] - 0.02)
    [door] = [op for op in plan["openings"] if op["to"]]
    assert on_shared_wall(plan, door)
    moved = [w for w in plan["meta"]["warnings"] if "o vídeo mostra que quem entra aqui olha para o oeste" in w]
    assert bool(moved) == (side == "o")


def test_the_measured_turn_picks_the_wall_the_sketch_did_not_say():
    """Só o quarto falou da porta (a sala não a mostrou): sem trajetória, a montagem escolhe uma parede livre e avisa; com a
    virada medida de −90° (à esquerda) da sala para o quarto, ele fica à esquerda de quem entra na sala — a oeste."""
    blind = assemble(two_rooms(side=""))
    assert any("não mostrou onde fica a porta" in w for w in blind["meta"]["warnings"])
    plan = assemble({**two_rooms(side=""), "trajetoria": traj({"sala": (0.0, 1.0, None)}, [{"t": 10.0, "de": "sala", "para": "quarto", "graus": -88.0}])})
    rooms = by_id(plan["rooms"])
    assert rooms["quarto"]["heading"] == "o" and rooms["quarto"]["x"] + rooms["quarto"]["w"] <= rooms["sala"]["x"] + 0.02
    assert not any("não mostrou onde fica a porta" in w for w in plan["meta"]["warnings"])


@pytest.mark.parametrize("bad", [None, "trajetoria", 5, [], {"comodos": 3}, {"comodos": {"sala": "x", "fantasma": {"rumo": 90}}},
                                 {"comodos": {"quarto": {"rumo": "nan", "confianca": 2, "entrada": ["a", None]}}, "viradas": [None, {"de": 1}]}])
def test_a_missing_or_broken_trajectory_changes_nothing(bad):
    """Sem trajetória (ou com uma quebrada), a montagem é a de sempre — sem erro."""
    base = assemble(two_rooms("direita"))
    got = assemble({**two_rooms("direita"), "trajetoria": bad})
    assert got["rooms"] == base["rooms"] and got["openings"] == base["openings"]


def test_the_entry_positions_are_only_a_soft_hint():
    """As posições de entrada medidas (com a escala grosseira do caminho) não desmancham um croqui que já fecha: o quarto continua
    encostado na sala, do lado do croqui, com a porta na parede comum."""
    plan = assemble({**two_rooms("direita"), "trajetoria": traj({"sala": (0.0, 0.9, [0.0, 0.0]), "quarto": (90.0, 0.9, [3.5, -3.0])})})
    rooms = by_id(plan["rooms"])
    assert rooms["quarto"]["heading"] == "l" and abs(rooms["quarto"]["x"] - (rooms["sala"]["x"] + rooms["sala"]["w"])) < 0.05
    assert all(on_shared_wall(plan, op) for op in plan["openings"] if op["to"])


def test_an_entry_position_that_contradicts_the_sketch_does_not_shrink_the_room():
    """Na casa de verdade a câmera fica parada filmando, a deriva da posição não é corrigida e a escala é chutada: a posição de
    entrada que cai longe de onde o croqui põe a porta (o quarto "entrando" a 1,5 m de onde se entrou na sala de 5 m) não puxa
    nada — a sala fica com a medida do croqui."""
    alone = by_id(assemble(two_rooms("fundo"))["rooms"])
    plan = assemble({**two_rooms("fundo"), "trajetoria": traj({"sala": (0.0, 1.0, [0.0, 0.0]), "quarto": (0.0, 1.0, [0.0, -1.5])})})
    rooms = by_id(plan["rooms"])
    assert (rooms["sala"]["w"], rooms["sala"]["d"]) == pytest.approx((alone["sala"]["w"], alone["sala"]["d"]), abs=0.05)


def stair_in_the_room() -> dict:
    """A sala de 5,5 × 5 m com a escada reta solta no meio dela (o pé virado para o oeste) e, em cima, o corredor e o quarto."""
    return {"pavimentos": [{"id": "terreo"}, {"id": "cima"}], "percurso": ["sala", "corredor", "quarto"], "comodos": [
        {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "largura": 5.5, "profundidade": 5.0, "pe_direito": 2.7,
         "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.3, "corredor")],
         "moveis": [{"tipo": "escada", "descricao": "escada reta de concreto", "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5,
                     "voltado_para": "esquerda", "largura": 1.0, "profundidade": 3.2, "altura": 2.9}]},
        {"id": "corredor", "nome": "Corredor", "tipo": "corredor", "pavimento": "cima", "largura": 3.0, "profundidade": 1.2, "pe_direito": 2.6,
         "entrada": {"de": "sala", "como": "escada"}, "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True), ab("porta", "direita", 0.5, "quarto")]},
        {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "cima", "largura": 3.2, "profundidade": 3.4, "entrada": {"de": "corredor"},
         "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)]}]}


def exit_of(plan: dict) -> str:
    rooms = by_id(plan["rooms"])
    stair = next(it for it in plan["items"] if it["type"] == "escada")
    return arrival(stair, (rooms[stair["room"]]["x"], rooms[stair["room"]]["z"]))["exit"]


def test_the_measured_arrival_turns_the_stair():
    """A escada reta solta na sala sobe para o leste no desenho; o vídeo mediu quem chega lá em cima olhando para o oeste. Ela dá
    meia-volta (o pé dela continua no chão da sala), a chegada passa a dar para o oeste e o corredor vira com ela."""
    assert exit_of(assemble(stair_in_the_room())) == "l"
    plan = assemble({**stair_in_the_room(), "trajetoria": traj({"sala": (0.0, 1.0, None), "corredor": (268.0, 0.9, None)})})
    rooms = by_id(plan["rooms"])
    assert exit_of(plan) == "o" and rooms["corredor"]["heading"] == "o"
    assert any(w.startswith("Sala: virei a escada") for w in plan["meta"]["warnings"])
    stair = next(it for it in plan["items"] if it["type"] == "escada")
    bx0, bz0, bx1, bz1 = arrival(stair, (rooms["sala"]["x"], rooms["sala"]["z"]))["box"]  # o corredor continua cobrindo a escada
    c = rooms["corredor"]
    assert c["x"] <= bx0 and bx1 <= c["x"] + c["w"] and c["z"] <= bz0 and bz1 <= c["z"] + c["d"]


def test_a_stair_that_would_face_a_wall_is_not_turned():
    """Na caixa justa, a meia-volta poria o pé da escada em L contra a parede do fundo, sem passagem: ela fica como desenhada e o
    aviso diz para conferir para que lado ela vira (é o lado da curva que o texto errou, não o giro)."""
    plan = assemble(sobrado(1.0, traj({"sala": (0.0, 1.0, None), "caixa": (0.0, 0.9, None), "corredor": (90.0, 0.9, None)})))
    assert exit_of(plan) == "o"
    assert any("o vídeo mostra quem chega pela escada olhando para o leste, mas a escada desenhada chega olhando para o oeste" in w
               for w in plan["meta"]["warnings"])


# =============================================================================== 2 e 3. o andar de cima sobre o de baixo, o corredor
def test_the_floor_above_covers_the_floor_below():
    """O modelo mediu os cômodos de cima com 80% do tamanho: eles crescem (com aviso) até cobrir quase todo o térreo, sem passar
    dele, sem se pisar, sem encolher nenhum, e as portas ficam nas paredes que eles dividem."""
    plan = assemble(sobrado(0.8))
    rooms = plan["rooms"]
    low = [r for r in rooms if r["level"] == "terreo" and not r.get("outdoor")]
    up = [r for r in rooms if r["level"] == "cima"]
    support = [(r["x"] - 0.1, r["z"] - 0.1, r["x"] + r["w"] + 0.1, r["z"] + r["d"] + 0.1) for r in low]
    assert sum(r["w"] * r["d"] for r in up) >= 0.85 * sum(r["w"] * r["d"] for r in low)
    assert all(_supported(r, support) >= 0.85 for r in up), [(r["id"], _supported(r, support)) for r in up]
    assert all(overlap(a, b) == 0 for i, a in enumerate(up) for b in up[i + 1:])
    assert any(w.startswith("Andar de cima: estiquei os cômodos para cobrir o pavimento de baixo") for w in plan["meta"]["warnings"])
    assert all(on_shared_wall(plan, op) for op in plan["openings"] if op["to"])


def test_without_a_floor_below_big_enough_nothing_is_stretched():
    """A garagem pequena embaixo de uma casa grande (o terreno em declive) não é a base dela: nada estica."""
    sk = {"pavimentos": [{"id": "rua"}, {"id": "casa"}], "comodos": [
        {"id": "garagem", "nome": "Garagem", "tipo": "garagem", "pavimento": "rua", "externo": False, "largura": 3.0, "profundidade": 5.0,
         "aberturas": [ab("portao", "entrada", 0.5, "rua", e_entrada=True), ab("escada", "fundo", 0.5, "sala")]},
        {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "casa", "largura": 6.0, "profundidade": 5.0, "entrada": {"de": "garagem"},
         "aberturas": [ab("escada", "entrada", 0.5, "garagem", e_entrada=True), ab("porta", "fundo", 0.5, "quarto")]},
        {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "casa", "largura": 3.0, "profundidade": 3.0, "entrada": {"de": "sala"},
         "aberturas": [ab("porta", "entrada", 0.5, "sala", e_entrada=True)]}]}
    plan = assemble(sk)
    rooms = by_id(plan["rooms"])
    assert (rooms["quarto"]["w"], rooms["quarto"]["d"]) == pytest.approx((3.0, 3.0), abs=0.05)
    assert not any("estiquei" in w or "sem pavimento embaixo" in w for w in plan["meta"]["warnings"])


def test_the_corridor_upstairs_serves_its_three_rooms():
    """O corredor onde a escada chega dá passagem para o banheiro, o quarto e o quarto do casal: os três encostados nele, cada um
    com a porta numa parede que divide com ele; e ele tem a largura de circulação."""
    plan = assemble(sobrado(0.8))
    rooms = by_id(plan["rooms"])
    served = {op["to"] if op["room"] == "corredor" else op["room"] for op in plan["openings"] if "corredor" in (op["room"], op["to"])}
    assert served == {"banheiro", "quarto", "suite"}
    assert all(on_shared_wall(plan, op) for op in plan["openings"] if "corredor" in (op["room"], op["to"]))
    assert min(rooms["corredor"]["w"], rooms["corredor"]["d"]) >= CIRC


def test_a_room_floating_off_the_floor_below_moves_to_a_wall_with_house_under_it():
    """O croqui põe o banheiro numa parede do corredor que dá para fora da casa (nada embaixo): ele passa para outra parede do
    corredor onde há térreo embaixo, girando com ela (a porta continua na parede dele que dá para o corredor), com aviso."""
    plan = assemble(sobrado(0.8))
    assert any(w.startswith("Banheiro: ficava quase todo sem pavimento embaixo — passei para a parede") for w in plan["meta"]["warnings"])
    door = next(op for op in plan["openings"] if {op["room"], op["to"]} == {"corredor", "banheiro"})
    assert on_shared_wall(plan, door)


# =============================================================================== 4. o tamanho que o conteúdo pede
def test_a_room_grows_to_fit_its_bed_and_wardrobe():
    """O quarto medido em 2,6 × 2,6 m com a cama de casal no fundo e o guarda-roupa na direita: não cabe a cama com 0,6 m dos
    lados e o guarda-roupa com 0,6 m à frente — ele cresce, com aviso, e os móveis não se pisam."""
    plan = assemble({"comodos": [{"id": "quarto", "nome": "Quarto", "tipo": "quarto", "largura": 2.6, "profundidade": 2.6,
                                  "aberturas": [ab("porta", "entrada", 0.2, "rua", e_entrada=True)],
                                  "moveis": [{"tipo": "cama_casal", "parede": "fundo", "posicao": 0.4, "largura": 1.6, "profundidade": 2.0},
                                             {"tipo": "guarda_roupa", "parede": "direita", "posicao": 0.5, "largura": 1.8, "profundidade": 0.6}]}]})
    room = plan["rooms"][0]
    assert room["w"] >= 1.6 + 2 * BED_SIDE - 0.01 and room["d"] >= 2.0 + FRONT - 0.01
    assert any(w.startswith("Quarto: aumentei de 2.6 × 2.6 m") for w in plan["meta"]["warnings"])
    bed, wardrobe = (next(it for it in plan["items"] if it["type"] == t) for t in ("cama_casal", "guarda_roupa"))
    (bx, bz), (gx, gz) = footprint(bed), footprint(wardrobe)
    assert min(bed["x"] + bx, wardrobe["x"] + gx) - max(bed["x"] - bx, wardrobe["x"] - gx) <= 0.02 or \
        min(bed["z"] + bz, wardrobe["z"] + gz) - max(bed["z"] - bz, wardrobe["z"] - gz) <= 0.02


def test_a_room_that_fits_keeps_its_size():
    """Cabendo, nada muda (nem aviso)."""
    plan = assemble({"comodos": [{"id": "quarto", "nome": "Quarto", "tipo": "quarto", "largura": 3.5, "profundidade": 3.6,
                                  "aberturas": [ab("porta", "entrada", 0.2, "rua", e_entrada=True)],
                                  "moveis": [{"tipo": "cama_casal", "parede": "fundo", "posicao": 0.5, "largura": 1.6, "profundidade": 2.0}]}]})
    assert (plan["rooms"][0]["w"], plan["rooms"][0]["d"]) == (3.5, 3.6) and plan["meta"]["warnings"] == []


# =============================================================================== 5. nada flutua
def floating_room(outdoor: bool = False) -> dict:
    items = [
        {"id": "solto", "tipo": "objeto", "descricao": "caixa decorativa", "parede": "centro", "altura_do_chao": 1.5, "largura": 0.3, "profundidade": 0.3, "altura": 0.2},
        {"id": "luz", "tipo": "objeto", "descricao": "arandela fixada na parede", "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5,
         "altura_do_chao": 1.8, "largura": 0.2, "profundidade": 0.1, "altura": 0.2},
        {"id": "bancada", "tipo": "bancada", "parede": "direita", "posicao": 0.5, "largura": 2.0, "profundidade": 0.6, "altura": 0.9},
        {"id": "aereos", "tipo": "armario_alto", "parede": "direita", "posicao": 0.5, "largura": 2.0, "profundidade": 0.35, "altura": 1.0, "altura_do_chao": 1.6},
        {"id": "micro", "tipo": "microondas", "descricao": "micro-ondas no nicho dos aéreos", "sobre": "aereos"},
        {"id": "sumido", "tipo": "objeto", "descricao": "vaso sobre o aparador", "sobre": "aparador_que_nao_existe", "altura_do_chao": 0.8},
        {"id": "na_porta", "tipo": "quadro", "descricao": "quadro", "parede": "entrada", "posicao": 0.5, "altura_do_chao": 1.2, "largura": 0.5, "altura": 0.5},
    ]
    return {"comodos": [{"id": "copa", "nome": "Copa", "tipo": "varanda" if outdoor else "cozinha", "externo": outdoor, "largura": 4.0, "profundidade": 4.0,
                         "pe_direito": 2.7, "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True, largura=0.9)], "moveis": items}]}


def test_nothing_floats():
    """Todo móvel acima do chão está em cima de um apoio que existe (sem furar o teto), encostado numa parede de verdade (não na
    frente da porta) ou no chão: a caixa solta no meio do cômodo desce; a arandela "fixada na parede" vai para a parede mais perto;
    o micro-ondas em cima dos aéreos furava o teto — desce para a bancada embaixo deles; o vaso sobre um apoio que não existe vai
    ao chão; o quadro dito na parede da porta sai da frente dela."""
    plan = assemble(floating_room())
    room = plan["rooms"][0]
    it = by_id(plan["items"])
    assert it["solto"]["y"] == 0.0
    hx, hz = footprint(it["luz"])
    gaps = (it["luz"]["x"] - hx, room["w"] - it["luz"]["x"] - hx, it["luz"]["z"] - hz, room["d"] - it["luz"]["z"] - hz)
    assert it["luz"]["y"] == pytest.approx(1.8) and min(gaps) <= 0.07
    assert it["micro"]["on"] == "bancada" and it["micro"]["y"] == pytest.approx(0.9)
    assert it["sumido"]["y"] == 0.0 and not it["sumido"].get("on")
    door = next(op for op in plan["openings"] if op["main"])
    span = (it["na_porta"]["x"] - footprint(it["na_porta"])[0], it["na_porta"]["x"] + footprint(it["na_porta"])[0])
    assert span[1] <= door["offset"] - door["width"] / 2 + 0.26 or span[0] >= door["offset"] + door["width"] / 2 - 0.26
    for x in plan["items"]:  # nada fura o teto
        assert float(x.get("y") or 0) + x["h"] <= room["h"] + 0.01, x["id"]


def test_on_a_porch_wall_things_go_on_the_house_wall():
    """Na varanda (área externa), o muro tem 1,8 m: a arandela a 1,8 m do chão só fica numa parede que é a fachada de um cômodo
    fechado — a do lado da sala."""
    sk = floating_room(outdoor=True)
    sk["comodos"][0]["aberturas"].append(ab("porta", "fundo", 0.5, "sala"))
    sk["comodos"].append({"id": "sala", "nome": "Sala", "tipo": "sala", "largura": 4.0, "profundidade": 4.0, "entrada": {"de": "copa"},
                          "aberturas": [ab("porta", "entrada", 0.5, "copa", e_entrada=True)]})
    plan = assemble(sk)
    rooms, luz = by_id(plan["rooms"]), by_id(plan["items"])["luz"]
    porch, sala = rooms["copa"], rooms["sala"]
    gx, gz = porch["x"] + luz["x"], porch["z"] + luz["z"]
    on_facade = abs(gz - sala["z"] - sala["d"]) < 0.3 or abs(gz - sala["z"]) < 0.3 or abs(gx - sala["x"]) < 0.3 or abs(gx - sala["x"] - sala["w"]) < 0.3
    assert on_facade, (luz, porch, sala)


def test_the_handrail_listed_on_the_stair_goes():
    """O corrimão fino listado à parte, na parede da escada: a barra reta na altura dita ficava enterrada nos degraus de cima e
    solta sobre os de baixo. Sai, com aviso (a escada desenhada já traz o dela)."""
    sk = sobrado(1.0)
    caixa = next(c for c in sk["comodos"] if c["id"] == "caixa")
    caixa["moveis"].append({"tipo": "objeto", "descricao": "Corrimão metálico claro na parede, acompanhando a subida", "parede": "fundo", "posicao": 0.5,
                            "altura_do_chao": 0.85, "largura": 3.0, "profundidade": 0.05, "altura": 0.05})
    plan = assemble(sk)
    assert not any("Corrimão" in it["label"] for it in plan["items"])
    assert any("o guarda-corpo “Corrimão metálico" in w for w in plan["meta"]["warnings"])


# =============================================================================== 6. a escada no caminhar
@needs_node
@pytest.mark.parametrize("make", [lambda: sobrado(0.8), lambda: {**stair_in_the_room(), "trajetoria": traj({"corredor": (268.0, 0.9, None)})}],
                         ids=["sobrado_esticado", "escada_virada_pelo_video"])
def test_every_room_of_the_covered_house_is_reachable_on_foot(make, tmp_path):
    """No sobrado esticado (e na sala com a escada virada pela trajetória), o modo caminhar sobe pelos degraus desenhados, sai no
    corredor e chega a cada cômodo de cima; segurando a tecla, sobe a escada inteira."""
    plan = assemble(make())
    src, cat = tmp_path / "planta.json", tmp_path / "catalogo.json"
    src.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    cat.write_text(json.dumps(catalog_json(), ensure_ascii=False), encoding="utf-8")
    out = subprocess.run([NODE, "tests/js/walk_check.mjs", str(src), str(cat)], cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr[-3000:]
    got = json.loads(out.stdout)
    assert [(L["drawn"], L["exit"]) for L in got["links"]] == [(True, "corredor")]
    assert {rid: r["reached"] for rid, r in got["rooms"].items()} == {r["id"]: True for r in plan["rooms"]}
    assert all(L["keys"] == {"fixed": True, "follow": True} for L in got["links"]), got["links"]


# =============================================================================== 7. o lance que passa por cima do caminho
def under_stair() -> dict:
    """A sala com a passagem larga para a cozinha e a escada em L na mesma parede do fundo: o lance de cima passa por cima do
    caminho (o croqui põe as duas aberturas lado a lado na parede curta)."""
    return {"nome": "Escada sobre o caminho", "pavimentos": [{"id": "terreo"}, {"id": "cima"}],
            "percurso": ["sala", "passagem", "cozinha", "passagem", "sala", "caixa", "hall"],
            "comodos": [
                {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "largura": 4.2, "profundidade": 5.3,
                 "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.36, "passagem", largura=2.7),
                               ab("vao", "fundo", 0.85, "caixa", largura=0.95)]},
                {"id": "passagem", "nome": "Passagem", "tipo": "corredor", "pavimento": "terreo", "largura": 2.8, "profundidade": 3.1,
                 "entrada": {"de": "sala"}, "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True, largura=2.7),
                                                          ab("vao", "fundo", 0.5, "cozinha", largura=2.0)]},
                {"id": "cozinha", "nome": "Cozinha", "tipo": "cozinha", "pavimento": "terreo", "largura": 3.7, "profundidade": 4.1,
                 "entrada": {"de": "passagem"}, "aberturas": [ab("vao", "entrada", 0.5, "passagem", e_entrada=True, largura=2.0)]},
                {"id": "caixa", "nome": "Escada", "tipo": "escada", "pavimento": "terreo", "largura": 3.7, "profundidade": 1.9,
                 "entrada": {"de": "sala", "como": "escada"},
                 "aberturas": [ab("vao", "entrada", 0.86, "sala", e_entrada=True, largura=1.0), ab("vao", "esquerda", 0.74, "hall", largura=1.0)],
                 "moveis": [{"tipo": "escada", "descricao": L_LEFT, "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5, "voltado_para": "entrada",
                             "largura": 3.7, "profundidade": 1.9, "altura": 2.9}]},
                {"id": "hall", "nome": "Hall de cima", "tipo": "corredor", "pavimento": "cima", "largura": 3.4, "profundidade": 1.3,
                 "entrada": {"de": "caixa", "como": "escada"}, "aberturas": [ab("vao", "entrada", 0.53, "caixa", e_entrada=True)]},
            ]}


def test_the_way_to_the_kitchen_passes_under_the_stair():
    """A caixa da escada tomou a parede da sala onde o croqui põe a passagem: a passagem fica do outro lado da caixa (sem espremer
    a escada), com uma abertura da caixa para ela e a da sala para a caixa num vão só, do pé da escada até o caminho."""
    plan = assemble(under_stair())
    rooms = by_id(plan["rooms"])
    assert rooms["caixa"]["w"] * rooms["caixa"]["d"] >= 0.9 * 3.7 * 1.9  # a escada não foi espremida entre as duas
    assert any(o["room"] == "caixa" and o["to"] == "passagem" or o["room"] == "passagem" and o["to"] == "caixa" for o in plan["openings"])
    to_box = [o for o in plan["openings"] if {o["room"], o["to"]} == {"sala", "caixa"}]
    assert len(to_box) == 1 and to_box[0]["width"] >= 2.0
    assert all(on_shared_wall(plan, o) for o in plan["openings"] if o["to"])
    assert not any("não encaixou" in w or "não coube" in w for w in plan["meta"]["warnings"])
    assert any("por baixo do lance" in w for w in plan["meta"]["warnings"])


@needs_node
def test_the_walk_goes_under_the_high_end_of_the_stair(tmp_path):
    """No modo caminhar, a passagem por baixo do lance é chão (os degraus do alto não barram quem passa embaixo): a cozinha se
    alcança a pé e a escada continua subindo pelos degraus desenhados."""
    plan = assemble(under_stair())
    src, cat = tmp_path / "planta.json", tmp_path / "catalogo.json"
    src.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    cat.write_text(json.dumps(catalog_json(), ensure_ascii=False), encoding="utf-8")
    out = subprocess.run([NODE, "tests/js/walk_check.mjs", str(src), str(cat)], cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr[-3000:]
    got = json.loads(out.stdout)
    assert {rid: r["reached"] for rid, r in got["rooms"].items()} == {r["id"]: True for r in plan["rooms"]}
    assert [(L["drawn"], L["exit"]) for L in got["links"]] == [(True, "hall")]


def test_the_turn_between_entries_is_what_turns_the_room():
    """Das viradas do contrato vale a diferença entre os rumos de entrada ("entre_entradas"): o giro do vizinho é o de quem ENTROU
    nele — a virada só na passagem ("graus") perde o que se girou dentro dele. Sem ela, vale "graus"."""
    from brain.map3d.layout import _trajectory

    alias = {"sala": "sala", "quarto": "quarto"}
    both = {"versao": 1, "fonte": "video", "comodos": {}, "viradas": [{"de": "sala", "para": "quarto", "graus": 10.0, "entre_entradas": 92.0}]}
    assert _trajectory(both, alias)["turns"][("sala", "quarto")] == 92.0
    only = {"versao": 1, "fonte": "video", "comodos": {}, "viradas": [{"de": "sala", "para": "quarto", "graus": -88.0}]}
    assert _trajectory(only, alias)["turns"][("sala", "quarto")] == -88.0


# =============================================================================== 8. o que as revisões acharam na casa de verdade
DEG = {"n": 0.0, "l": 90.0, "s": 180.0, "o": 270.0}


def measured_like(plan: dict, slip_from: set[str] | None = None, marked: bool = True) -> dict:
    """A trajetória que um vídeo bem medido daria para `plan` (o rumo de cada cômodo é o giro dele), com os cômodos de `slip_from`
    girados 90° a mais — a grade da casa que travou 90° ao lado depois da escada de fora — e, se `marked`, num trecho novo."""
    out = {}
    for r in plan["rooms"]:
        late = r["id"] in (slip_from or set())
        out[r["id"]] = {"rumo": (DEG[r["heading"]] + (90.0 if late else 0.0)) % 360.0, "confianca": 0.95, "entrada": None, "segmento": 1 if late and marked else 0}
    return {"versao": 1, "fonte": "video", "comodos": out, "viradas": [], "caminho": [], "escala_m": 0.8, "obs": "sintética"}


def test_a_slipped_stretch_of_the_video_is_anchored_by_the_drawn_stair():
    """Depois de um trecho sem a grade da casa (a escada de fora, entre paredes de pedra), o rumo medido pode escorregar 90°: no
    vídeo do dono, tudo depois dela saía girado. Marcado como um trecho novo (`segmento`), ele não gira nada: o cômodo onde a escada
    chega fica virado como a escada desenhada chega, e os outros do trecho seguem as viradas medidas a partir dele."""
    alone = assemble(sobrado(0.8))
    late = {"corredor", "banheiro", "quarto", "suite"}
    plan = assemble(sobrado(0.8, measured_like(alone, late)))
    assert {r["id"]: r["heading"] for r in plan["rooms"]} == {r["id"]: r["heading"] for r in alone["rooms"]}
    assert exit_of(plan) == exit_of(alone)
    assert not any(w.startswith("Caixa da escada: virei a escada") for w in plan["meta"]["warnings"])


def test_a_measured_arrival_that_contradicts_the_stair_without_turning_it_keeps_the_drawing():
    """O vídeo diz que quem chega olha para um lado, a escada desenhada chega olhando para outro e não dá para virá-la com
    segurança (confiança média): o cômodo de cima fica virado como a escada chega — virado como o vídeo, o guarda-corpo e o
    patamar do croqui dele ficavam de lado para o vão (a varanda com a grade no meio do piso)."""
    plan = assemble({**stair_in_the_room(), "trajetoria": traj({"sala": (0.0, 1.0, None), "corredor": (268.0, 0.65, None)})})
    assert exit_of(plan) == "l" and by_id(plan["rooms"])["corredor"]["heading"] == "l"
    assert any("fiquei com o desenho" in w for w in plan["meta"]["warnings"])


def test_the_first_room_of_the_walk_is_north_whatever_the_measure_says():
    """O norte da medida é o do trecho mais cedo do roteiro, que pode ser outro cômodo: os rumos contam a partir do primeiro do
    percurso — a casa não gira inteira porque ele entrou a 40°."""
    plain = assemble({**two_rooms("direita"), "trajetoria": traj({"sala": (0.0, 1.0, None), "quarto": (270.0, 0.9, None)})})
    turned = assemble({**two_rooms("direita"), "trajetoria": traj({"sala": (40.0, 1.0, None), "quarto": (310.0, 0.9, None)})})
    assert turned["rooms"] == plain["rooms"] and by_id(turned["rooms"])["quarto"]["heading"] == "o"


@pytest.mark.parametrize("bad", [{"comodos": {"sala": {"rumo": 1e308, "confianca": 7}}},
                                 {"versao": 99, "fonte": "outra", "comodos": {"sala": {"rumo": 180, "confianca": 1}}},
                                 {"versao": 1, "fonte": "video", "comodos": {"corredor": {"rumo": -1e9, "confianca": 0.9}, "quarto": {"rumo": 90, "confianca": "2"}}}])
def test_a_corrupted_or_foreign_trajectory_turns_nothing(bad):
    """Um trajetoria.json estragado ou de outra versão não gira a casa: a montagem é a sem trajetória."""
    assert assemble(sobrado(trajectory=bad))["rooms"] == assemble(sobrado())["rooms"]


def test_the_refine_survives_a_least_squares_that_does_not_converge(monkeypatch):
    """O `lstsq` do numpy às vezes levanta "SVD did not converge" numa matriz boa: o refino resolve de outro jeito em vez de derrubar
    a análise inteira da casa."""
    import numpy as np

    def broken(*_a, **_k):
        raise np.linalg.LinAlgError("SVD did not converge")

    good = assemble(sobrado())
    monkeypatch.setattr(np.linalg, "lstsq", broken)
    plan = assemble(sobrado())
    assert [(r["id"], r["heading"]) for r in plan["rooms"]] == [(r["id"], r["heading"]) for r in good["rooms"]]
    assert all(abs(a[k] - b[k]) < 0.05 for a, b in zip(plan["rooms"], good["rooms"]) for k in ("x", "z", "w", "d"))


def _doors_of(plan: dict, rid: str) -> set:
    return {frozenset((o["room"], o["to"])) for o in plan["openings"] if o.get("to") and rid in (o["room"], o["to"])}


@pytest.mark.parametrize("make", [lambda: sobrado(), lambda: sobrado(1.0), under_stair])
def test_looking_again_at_a_room_without_changes_keeps_it_and_its_doors(make):
    """"Olhar de novo" ou "Ajustar com palavras" que devolve o croqui do cômodo igual não tira nenhum cômodo do lugar nem tira
    portas — antes, o cômodo onde a escada chega era refeito do zero e perdia as portas (o banheiro ia para cima da escada)."""
    plan = assemble(make())
    for room in plan["rooms"]:
        again = apply_room_sketch(plan, room["id"], json.loads(json.dumps(room_to_sketch(plan, room["id"]))))
        assert [(r["id"], r["x"], r["z"], r["w"], r["d"]) for r in again["rooms"]] == [(r["id"], r["x"], r["z"], r["w"], r["d"]) for r in plan["rooms"]], room["id"]
        assert _doors_of(again, room["id"]) == _doors_of(plan, room["id"]), room["id"]


def test_normalizing_the_plan_twice_changes_nothing():
    """Os avisos compridos (a lista dos cômodos esticados) são cortados uma vez só: normalizar de novo não muda a planta."""
    from brain.map3d.schema import normalize_plan

    plan = assemble(sobrado(0.6))
    assert normalize_plan(json.loads(json.dumps(plan))) == plan
    assert all(len(w) <= 240 for w in plan["meta"]["warnings"])


def upstairs_together() -> dict:
    """O corredor de cima do dono, em casa sintética: o banheiro na ponta da direita de quem chega e o quarto de visita "no canto à
    direita, junto à porta do banheiro" — na parede de trás, que fica depois do vão da escada."""
    sk = under_stair()
    hall = by_id(sk["comodos"])["hall"]
    hall["aberturas"] += [ab("porta", "direita", 0.57, "banheiro", largura=0.75), ab("porta", "entrada", 0.86, "visita", largura=0.8),
                          ab("porta", "esquerda", 0.5, "casal", largura=0.8)]
    sk["comodos"] += [
        {"id": "banheiro", "nome": "Banheiro", "tipo": "banheiro", "pavimento": "cima", "largura": 1.55, "profundidade": 2.5, "entrada": {"de": "hall"},
         "aberturas": [ab("porta", "entrada", 0.38, "hall", e_entrada=True)]},
        {"id": "visita", "nome": "Quarto de visita", "tipo": "quarto", "pavimento": "cima", "largura": 3.7, "profundidade": 3.1, "entrada": {"de": "hall"},
         "aberturas": [ab("porta", "entrada", 0.87, "hall", e_entrada=True), ab("janela", "esquerda", 0.5)]},
        {"id": "casal", "nome": "Quarto do casal", "tipo": "quarto", "pavimento": "cima", "largura": 3.9, "profundidade": 4.1, "entrada": {"de": "hall"},
         "aberturas": [ab("porta", "entrada", 0.88, "hall", e_entrada=True), ab("janela", "fundo", 0.5)]}]
    sk["percurso"] += ["banheiro", "hall", "visita", "hall", "casal"]
    return sk


def test_doors_the_sketch_puts_together_stay_together():
    """O corredor cresceu para cobrir o vão da escada e a parede onde o quarto dava ficou depois do vão, fora da casa: o quarto
    vai para a parede da porta do banheiro, ao lado dela (sem girar: a janela continua dando para fora), sobre a casa."""
    from brain.map3d.layout import TOGETHER_FAR

    plan = assemble(upstairs_together())
    rooms = by_id(plan["rooms"])
    door = {}
    for o in plan["openings"]:
        if o.get("to") and "hall" in (o["room"], o["to"]):
            door[o["to"] if o["room"] == "hall" else o["room"]] = opening_xz(rooms[o["room"]], o)
    assert math.dist(door["banheiro"], door["visita"]) <= TOGETHER_FAR
    low = [(r["x"] - 0.1, r["z"] - 0.1, r["x"] + r["w"] + 0.1, r["z"] + r["d"] + 0.1) for r in plan["rooms"] if r["level"] == "terreo"]
    assert _supported(rooms["visita"], low) >= 0.5 and _supported(rooms["banheiro"], low) >= 0.5
    assert all(on_shared_wall(plan, op) for op in plan["openings"] if op["to"])
    assert any(w.startswith("Quarto de visita: o croqui de Hall de cima põe a porta dele junto à de Banheiro") for w in plan["meta"]["warnings"])


def test_a_window_never_opens_into_another_closed_room():
    """O encaixe pôs o quarto encostado no banheiro pela parede da janela: ela abria dentro dele, em cima do box. Vai para a parede
    de fora mais perto, com aviso."""
    sk = {"pavimentos": [{"id": "t"}], "percurso": ["corredor", "banheiro", "quarto"], "comodos": [
        {"id": "corredor", "nome": "Corredor", "tipo": "corredor", "largura": 1.2, "profundidade": 5.0,
         "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("porta", "direita", 0.25, "banheiro"), ab("porta", "direita", 0.75, "quarto")]},
        {"id": "banheiro", "nome": "Banheiro", "tipo": "banheiro", "largura": 2.0, "profundidade": 2.0, "entrada": {"de": "corredor"},
         "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)]},
        {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "largura": 3.0, "profundidade": 2.0, "entrada": {"de": "corredor"},
         "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True), ab("janela", "direita", 0.5)]}]}
    plan = assemble(sk)
    rooms = by_id(plan["rooms"])
    [win] = [o for o in plan["openings"] if o["kind"] == "janela"]
    px, pz = opening_xz(rooms["quarto"], win)
    nx, nz = {"n": (0, -1), "s": (0, 1), "l": (1, 0), "o": (-1, 0)}[win["wall"]]
    out = (px + nx * 0.3, pz + nz * 0.3)
    assert not any(r["x"] < out[0] < r["x"] + r["w"] and r["z"] < out[1] < r["z"] + r["d"] for r in plan["rooms"])
    assert any(w.startswith("Quarto: a janela da parede da direita dava para dentro de outro cômodo") for w in plan["meta"]["warnings"])


def test_cat_shelves_on_the_wall_are_shelves_and_heavy_things_do_not_hang():
    """A rede e o nicho do gato presos na parede, no alto, viram prateleira (o "cantinho do pet" é a caminha com os potes no chão:
    no alto, os potes ficavam no ar); a caminha no chão continua; a geladeira "a 1 m do chão" sem parede dita e a cama a 2 m
    na parede vão ao chão; o enfeite de parede fica rente a ela."""
    items = [
        {"id": "rede", "tipo": "pet", "descricao": "Prateleira-rede para gato, de tecido verde", "parede": "esquerda", "posicao": 0.5, "altura_do_chao": 1.6,
         "largura": 0.55, "profundidade": 0.3, "altura": 0.15},
        {"id": "caminha", "tipo": "pet", "descricao": "caminha do gato com potes", "parede": "direita", "posicao": 0.3},
        {"id": "geladeira", "tipo": "geladeira", "descricao": "geladeira", "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5, "altura_do_chao": 1.0},
        {"id": "cama", "tipo": "cama_casal", "descricao": "cama", "parede": "fundo", "posicao": 0.5, "altura_do_chao": 2.15, "altura": 0.5},
        {"id": "enfeite", "tipo": "objeto", "descricao": "Pequeno enfeite de parede em relevo", "parede": "fundo", "posicao": 0.2, "altura_do_chao": 2.0,
         "largura": 0.2, "profundidade": 0.5, "altura": 0.25},
    ]
    plan = assemble({"comodos": [{"id": "copa", "nome": "Copa", "tipo": "cozinha", "largura": 4.5, "profundidade": 4.5, "pe_direito": 2.7,
                                  "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True)], "moveis": items}]})
    got = by_id(plan["items"])
    assert got["rede"]["type"] == "prateleira" and got["rede"]["y"] == pytest.approx(1.6) and got["rede"]["wall"]
    assert got["caminha"]["type"] == "pet" and not got["caminha"].get("y")
    assert not got["geladeira"].get("y") and not got["cama"].get("y")
    assert got["enfeite"]["d"] <= 0.1 and got["enfeite"]["y"] == pytest.approx(2.0)


def test_things_on_the_sofa_sit_on_the_seat():
    """O notebook "sobre o sofá" fica no assento (a uns 45 cm), não no alto do encosto."""
    sk = sobrado()
    by_id(sk["comodos"])["sala"].setdefault("moveis", []).extend([{"id": "sofa", "tipo": "sofa", "parede": "esquerda", "posicao": 0.5, "largura": 2.0, "altura": 0.9},
                                              {"tipo": "notebook", "descricao": "notebook aberto", "sobre": "sofa"}])
    plan = assemble(sk)
    note = next(it for it in plan["items"] if it["type"] == "notebook")
    assert note["on"] == "sofa" and note["y"] == pytest.approx(min(0.47, 0.9 * 0.55))


def test_a_porch_upstairs_has_a_railing_not_a_wall():
    """A varanda num pavimento elevado ganha guarda-corpo (dela se vê a rua), não o muro de 1,8 m da área externa na rua."""
    sk = stair_in_the_room()
    sk["comodos"][1]["aberturas"].append(ab("porta", "fundo", 0.5, "varanda"))
    sk["comodos"].append({"id": "varanda", "nome": "Varanda", "tipo": "varanda", "pavimento": "cima", "largura": 3.0, "profundidade": 2.0,
                          "entrada": {"de": "corredor"}, "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)],
                          "moveis": [{"tipo": "mureta", "descricao": "Guarda-corpo frontal de ferro preto", "parede": "fundo", "posicao": 0.5,
                                      "largura": 3.0, "profundidade": 0.08, "altura": 1.0}, {"tipo": "planta", "parede": "esquerda", "posicao": 0.5}]})
    plan = assemble(sk)
    assert by_id(plan["rooms"])["varanda"]["fence"] == "grade"
    # o guarda-corpo listado na beira de fora é o da grade, que a casa já desenha: não fica um segundo meio metro para dentro
    assert [it["type"] for it in plan["items"] if it["room"] == "varanda"] == ["planta"]


def test_upstairs_rooms_the_model_measured_with_confidence_stretch_little():
    """Esticar para cobrir o pavimento de baixo vale até 20% da medida do croqui que o modelo deu com confiança (o banheiro e os
    pequenos, 10%): o banheiro estreito do vídeo não vira um de 44% a mais."""
    sk = sobrado(0.8)
    for room in sk["comodos"]:
        room["confianca"] = 0.9
    plan = assemble(sk)
    said = {r["id"]: (r["largura"], r["profundidade"]) for r in sk["comodos"]}
    for r in plan["rooms"]:
        if r["level"] != "cima" or r["id"] == "corredor":
            continue
        big, deep = (r["w"], r["d"]) if r["heading"] in ("n", "s") else (r["d"], r["w"])
        k = 1.1 if r["type"] == "banheiro" else 1.2
        # (o que o conteúdo pede antes — a cama com passagem — vale como medida: o teto é sobre o maior dos dois)
        assert big * deep <= (said[r["id"]][0] * k + 0.6) * (said[r["id"]][1] * k + 0.6), r["id"]
