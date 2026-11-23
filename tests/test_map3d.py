"""Casa 3D (`brain/map3d`): o catálogo, a planta e as contas "de quem entra", a montagem pelo croqui, o croqui de um cômodo
(ajustes), o desenho em PNG, o vídeo, a narração, o modelo de visão, o analista, o serviço das casas salvas, as rotas do painel
e a ferramenta `mapa_casa`.

Nada aqui fala com um modelo de verdade nem com a rede: a visão é `FakeVision` roteirizada (a `HouseVision` daqui "vê" a casa de
exemplo em qualquer vídeo), os clientes da OpenAI e da Anthropic são de mentira e a narração fica desligada. Casas aleatórias
contra a montagem ficam em test_map3d_fuzz.py; o lado do navegador, em test_casa3d_js.py."""

from __future__ import annotations

import base64
import functools
import gc
import io
import json
import random
import re
import shutil
import sys
import threading
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from brain.map3d import video as videomod
from brain.map3d.analyst import ADJUST_SYSTEM, FRAME_RULES, OUTLINE_SYSTEM, ROOM_SYSTEM, HouseAnalyst
from brain.map3d.catalog import (CATALOG, CATEGORIES, FLOOR_MATERIALS, ROOM_TYPES, catalog_json, catalog_prompt, resolve_color, resolve_floor,
                                 resolve_room_type, resolve_type)
from brain.map3d.demo import DEMO_SKETCH, demo_plan
from brain.map3d.errors import Cancelled, MapError, VideoError, VisionError
from brain.map3d.layout import _frac, _overlap, _wall, apply_room_sketch, assemble, room_to_sketch
from brain.map3d.schema import (HEADING_VEC, OPENING_KINDS, OPPOSITE, SIDES, WALL_T, describe_plan, describe_room, find_in_plan, footprint,
                                frac_to_offset, local_to_point, local_to_side, normalize_plan, offset_to_frac, opening_xz, plan_stats, point_to_local,
                                side_to_local, wall_point, where_in_room)
from brain.map3d.service import CHUNK, HISTORY, STAGES, Busy, MapService, NotFound
from brain.map3d.transcribe import Segment, segments_from, stt_plan, transcribe, transcript_text
from brain.map3d.video import contact_sheets, fmt_time, jpeg_b64, load_frames, pick_frames, probe, select_keyframes
from brain.map3d.vision import FakeVision, build_vision, image_part, parse_json, run_cancellable, text_part, vision_status

# a casa de exemplo montada: x, z, largura leste-oeste, profundidade norte-sul e para onde se anda ao entrar
DEMO_ROOMS = {
    "garagem": (0.0, 11.6, 5.4, 5.4, "n"), "jardim": (5.4, 11.6, 5.5, 5.4, "l"), "sala": (0.0, 6.0, 5.4, 5.6, "n"),
    "cozinha": (0.0, 3.0, 3.3, 3.0, "n"), "lavanderia": (3.3, 3.0, 2.1, 3.0, "l"), "quintal": (0.0, 0.0, 10.9, 3.0, "n"),
    "corredor": (5.4, 3.0, 1.1, 8.6, "l"), "quarto_filho": (6.5, 3.0, 4.4, 3.2, "l"), "banheiro": (6.5, 6.2, 2.1, 1.8, "l"),
    "suite": (6.5, 8.0, 4.4, 3.6, "l"), "banheiro_suite": (8.6, 6.2, 2.3, 1.8, "n"),
}
DEMO_PASSAGES = {frozenset(p) for p in (("garagem", "sala"), ("garagem", "jardim"), ("sala", "cozinha"), ("sala", "corredor"), ("cozinha", "lavanderia"),
                                         ("lavanderia", "quintal"), ("quintal", "corredor"), ("corredor", "quarto_filho"), ("corredor", "banheiro"),
                                         ("corredor", "suite"), ("suite", "banheiro_suite"))}


# =============================================================================== utilitários dos testes
@pytest.fixture(autouse=True)
def quick_retries(monkeypatch):
    """A segunda chance de uma pergunta ao modelo (e de um trecho da narração) espera uns segundos de verdade; aqui, quase nada."""
    from brain.map3d import analyst as analyst_mod, transcribe as stt

    monkeypatch.setattr(analyst_mod, "RETRY_WAIT_S", 0.01)
    monkeypatch.setattr(stt, "RETRY_WAIT_S", 0.01)


@functools.lru_cache(maxsize=1)
def _demo_json() -> str:
    return json.dumps(demo_plan())


def demo() -> dict:
    """A casa de exemplo já montada (a montagem roda uma vez; cada teste ganha a sua cópia)."""
    return json.loads(_demo_json())


def by_id(rows: list[dict]) -> dict[str, dict]:
    return {r["id"]: r for r in rows}


def check_plan(plan: dict) -> None:
    """O que toda planta normalizada garante — é com isso que o visualizador e o editor contam."""
    json.dumps(plan, allow_nan=False)  # nada de NaN ou infinito (o navegador não lê)
    assert plan["version"] == 1 and plan["name"] and plan["levels"]
    levels = {lv["id"] for lv in plan["levels"]}
    rooms = by_id(plan["rooms"])
    assert len(rooms) == len(plan["rooms"]) and len(levels) == len(plan["levels"])
    for r in plan["rooms"]:
        assert r["type"] in ROOM_TYPES and r["level"] in levels and r["heading"] in HEADING_VEC and r["floor"]["material"] in FLOOR_MATERIALS
        assert 0.6 <= r["w"] <= 40 and 0.6 <= r["d"] <= 40 and 2.0 <= r["h"] <= 6.0 and -500 <= r["x"] <= 500 and -500 <= r["z"] <= 500
        assert re.fullmatch(r"#[0-9a-f]{6}", r["wall"]["color"]) and re.fullmatch(r"#[0-9a-f]{6}", r["ceiling"]["color"])
    assert len(by_id(plan["openings"])) == len(plan["openings"])
    for op in plan["openings"]:
        room = rooms[op["room"]]
        length = room["w"] if op["wall"] in ("n", "s") else room["d"]
        assert op["wall"] in SIDES and op["kind"] in OPENING_KINDS and op["to"] in (None, *rooms) and op["to"] != op["room"]
        assert 0.4 - 1e-9 <= op["width"] and op["offset"] - op["width"] / 2 >= -0.01 and op["offset"] + op["width"] / 2 <= length + 0.01
    items = by_id(plan["items"])
    assert len(items) == len(plan["items"])
    for it in plan["items"]:
        room = rooms[it["room"]]
        assert it["type"] in CATALOG and 0 <= it["x"] <= room["w"] and 0 <= it["z"] <= room["d"] and 0 <= it["rot"] < 360 and 0 <= it["y"] <= room["h"]
        assert it["w"] > 0 and it["d"] > 0 and it["h"] > 0
        if it["on"]:
            assert it["on"] in items and items[it["on"]]["room"] == it["room"] and it["on"] != it["id"]
        seen, cur = set(), it  # quem está em cima de alguém nunca fecha uma volta
        while cur["on"]:
            assert cur["id"] not in seen
            seen.add(cur["id"])
            cur = items[cur["on"]]
    assert all(p in rooms for p in plan["path"])
    assert normalize_plan(plan) == plan  # normalizar de novo não muda nada


def assert_passages_on_shared_walls(plan: dict) -> None:
    """Toda passagem entre dois cômodos está numa parede que os dois dividem de verdade, inteira dentro do trecho comum."""
    rooms = by_id(plan["rooms"])
    for op in plan["openings"]:
        if not op["to"]:
            continue
        a, b = rooms[op["room"]], rooms[op["to"]]
        px, pz = opening_xz(a, op)
        edge = {"n": abs(pz - b["z"] - b["d"]), "s": abs(pz - b["z"]), "l": abs(px - b["x"]), "o": abs(px - b["x"] - b["w"])}[op["wall"]]
        assert edge < 0.02, f"{op['id']}: fora da parede de {b['id']}"
        if op["wall"] in ("n", "s"):
            lo, hi, along = max(a["x"], b["x"]), min(a["x"] + a["w"], b["x"] + b["w"]), px
        else:
            lo, hi, along = max(a["z"], b["z"]), min(a["z"] + a["d"], b["z"] + b["d"]), pz
        assert lo - 0.02 <= along - op["width"] / 2 and along + op["width"] / 2 <= hi + 0.02, f"{op['id']}: mais larga que a parede dividida"


def door_zones(plan: dict, room: dict) -> list[tuple[str, tuple[float, float, float, float]]]:
    """A faixa de 0,9 m na frente de cada porta ou vão do cômodo, que a montagem deixa livre de móveis sólidos."""
    rooms = by_id(plan["rooms"])
    out = []
    for op in plan["openings"]:
        if op["kind"] == "janela":
            continue
        if op["room"] == room["id"]:
            side, off = op["wall"], op["offset"]
        elif op.get("to") == room["id"]:
            owner = rooms[op["room"]]
            side = OPPOSITE[op["wall"]]
            gx, gz = wall_point(owner, op["wall"], op["offset"])
            off = owner["x"] + gx - room["x"] if side in ("n", "s") else owner["z"] + gz - room["z"]
        else:
            continue
        cx, cz = wall_point(room, side, off, 0.45)
        half = op["width"] / 2
        out.append((op["id"], (cx - half, cz - 0.45, cx + half, cz + 0.45) if side in ("n", "s") else (cx - 0.45, cz - half, cx + 0.45, cz + half)))
    return out


def passages(plan: dict) -> dict:
    """As aberturas pelo que são (tipo, quem liga a quem), com o ponto global e a largura — quem é "dono" da porta não importa."""
    rooms = by_id(plan["rooms"])
    out: dict = {}
    for op in plan["openings"]:
        key = (op["kind"], frozenset((op["room"], op["to"])) if op["to"] else (op["room"], "fora"))
        x, z = opening_xz(rooms[op["room"]], op)
        out.setdefault(key, []).append((x, z, op["width"]))
    return {k: sorted(v) for k, v in out.items()}


def ab(tipo: str, parede: str, posicao, leva_a: str | None = None, **kw) -> dict:
    """Uma abertura do croqui, como o modelo de visão escreve."""
    return {"tipo": tipo, "parede": parede, "posicao": posicao, **({"leva_a": leva_a} if leva_a else {}), **kw}


def write_jpeg(path: Path, shade: int = 120, size: tuple[int, int] = (64, 48)) -> None:
    img = np.full((size[1], size[0], 3), shade, dtype=np.uint8)
    img[::6] = 255 - shade  # listras: algum detalhe no quadro
    try:
        import cv2
    except ImportError:
        cv2 = None
    if cv2 is not None:
        assert cv2.imwrite(str(path), img)
    else:
        pytest.importorskip("PIL.Image").fromarray(img).save(path, "JPEG")


def make_frames(folder: Path, n: int, step: float = 2.0) -> list[dict]:
    """`n` quadros pequenos, um a cada `step` s, com o frames.json — o que `select_keyframes` deixaria na pasta."""
    folder.mkdir(parents=True, exist_ok=True)
    frames = []
    for i in range(n):
        name = f"{i + 1:05d}.jpg"
        write_jpeg(folder / name, 40 + 15 * i)
        frames.append({"i": i, "t": round(i * step, 2), "file": name, "sharp": float(100 + i), "w": 64, "h": 48})
    (folder / "frames.json").write_text(json.dumps(frames), encoding="utf-8")
    return frames


ROOM_ASK = re.compile(r"DESCREVA AGORA: `([^`]+)`")


class HouseVision:
    """O modelo de visão de mentira: "vê" a casa de exemplo em qualquer vídeo. O roteiro traz os 11 cômodos de `demo.py`, um a
    cada 2 s; cada cômodo volta com a descrição dele no croqui de exemplo. Responde pelo conteúdo do pedido (os cômodos são
    descritos em paralelo, a ordem das chamadas não é fixa). `fail`: cômodos que sempre falham; `gate`: segura toda chamada até
    ser solto (`waiting` avisa que a primeira chegou); `broken`: erro em toda chamada."""

    def __init__(self, *, fail=(), gate: threading.Event | None = None, broken: Exception | None = None) -> None:
        self.fail, self.gate, self.broken = set(fail), gate, broken
        self.waiting = threading.Event()

    @staticmethod
    def outline() -> dict:
        rooms = [{"id": r["id"], "nome": r["nome"], "tipo": r["tipo"], "externo": bool(r.get("externo")), "trechos": [[2.0 * k, 2.0 * k + 2.0]],
                  "entrada": r.get("entrada") or {}, "obs": r.get("obs", "")} for k, r in enumerate(DEMO_SKETCH["comodos"])]
        return {"nome": "Casa do roteiro", "resumo": DEMO_SKETCH["resumo"], "pavimentos": DEMO_SKETCH["pavimentos"], "comodos": rooms,
                "percurso": DEMO_SKETCH["percurso"]}

    def __call__(self, system: str, parts: list[dict]):
        head = parts[0]["text"]
        what = "roteiro" if system == OUTLINE_SYSTEM else ("ajuste" if system == ADJUST_SYSTEM else ROOM_ASK.search(head).group(1))
        if self.gate is not None:
            self.waiting.set()
            assert self.gate.wait(10), "o teste esqueceu de soltar o modelo"
        if self.broken is not None:
            raise self.broken
        if what == "roteiro":
            return self.outline()
        if what == "ajuste":  # "tira a lixeira, a geladeira vai para o fundo, põe uma planta e pinta de verde"
            sketch = json.loads(head.split("\n", 1)[1])
            sketch["moveis"] = [m for m in sketch["moveis"] if m["tipo"] != "lixeira"]
            for m in sketch["moveis"]:
                if m["tipo"] == "geladeira":
                    m.update({"parede": "fundo", "posicao": 0.1, "afastamento": 0})
            sketch["moveis"].append({"tipo": "planta", "descricao": "planta no vaso", "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.45})
            sketch["paredes"]["cor"] = "verde claro"
            return {**sketch, "obs": "feito"}
        if what in self.fail:
            raise VisionError(f"{what}: o modelo não respondeu")
        sketch = json.loads(json.dumps(next(r for r in DEMO_SKETCH["comodos"] if r["id"] == what)))
        if "faltou o varal" in head:  # o pedido do dono ao reanalisar chegou ao modelo
            sketch["moveis"].append({"tipo": "varal", "descricao": "varal de chão", "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5})
        return sketch


def make_service(settings, tmp_path: Path, house: HouseVision | None = None) -> MapService:
    """O serviço com o modelo de mentira, a narração desligada e um registro dos eventos publicados."""
    settings.map3d_stt = "off"  # nenhum motor de transcrição de verdade (o faster-whisper baixaria um modelo)
    settings.map3d_price_in, settings.map3d_price_out = 2.0, 10.0
    house = house or HouseVision()
    events: list[tuple[str, dict, bool]] = []
    made: list[FakeVision] = []

    def factory(_settings):
        made.append(FakeVision(script=[house] * 200))
        return made[-1]

    svc = MapService(settings, tmp_path / "casa3d", publish=lambda kind, data, keep=True: events.append((kind, data, keep)), vision_factory=factory)
    svc.house, svc.events, svc.made = house, events, made
    return svc


def upload(svc: MapService, tmp_path: Path, name: str = "passeio.mp4", content: bytes = b"um video de mentira " * 64, **kw) -> dict:
    src = tmp_path / name
    src.write_bytes(content)
    return svc.import_video(src, **kw)


@pytest.fixture
def fake_video(monkeypatch):
    """O vídeo de mentira: `probe` diz 22 s, sem áudio; `select_keyframes` grava 12 quadros pequenos (0, 2, … 22 s)."""
    calls: list[dict] = []

    def fake_probe(path):
        return videomod.VideoInfo(duration=22.0, width=64, height=48, fps=30.0, has_audio=False, codec="h264", size=Path(path).stat().st_size)

    def fake_select(path, out_dir, info, **kw):
        calls.append(kw)
        shutil.rmtree(out_dir, ignore_errors=True)
        return make_frames(Path(out_dir), 12)

    monkeypatch.setattr(videomod, "probe", fake_probe)
    monkeypatch.setattr(videomod, "select_keyframes", fake_select)
    return calls


def panel(svc: MapService | None):
    """Só as rotas da Casa 3D num app vazio: o `create_app` inteiro deixa duas threads vivas por app, e a suíte conta threads."""
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from brain.map3d.api import install_map3d

    app = FastAPI()
    install_map3d(app, lambda: svc)
    return TestClient(app)


# =============================================================================== catálogo
@pytest.mark.parametrize("said, key", [
    ("sofá retrátil de 3 lugares", "sofa"), ("Mesa de jantar com seis cadeiras", "mesa_jantar"), ("geladeira", "geladeira"),
    ("Guarda-Roupa", "guarda_roupa"), ("micro-ondas", "microondas"), ("TV de 55 polegadas", "tv"), ("cadeira gamer preta", "cadeira_escritorio"),
    ("mesa de centro de vidro", "mesa_centro"), ("pia do banheiro", "pia_banheiro"), ("mesa_lateral", "mesa_lateral"), ("cama box queen", "cama_casal"),
    ("ar-condicionado split", "ar_condicionado"), ("fogão a gás", "fogao"), ("home theater", "caixa_som"), ("FOGÃO", "fogao"),
    ("foguete espacial", "objeto"), ("", "objeto"), (None, "objeto"), (42, "objeto"),
])
def test_resolve_type_finds_the_closest_kind(said, key):
    assert resolve_type(said) == key


def test_resolve_type_fallback_is_configurable():
    assert resolve_type("foguete espacial", "") == "" and resolve_type("sofá", "") == "sofa"


@pytest.mark.parametrize("said, key", [
    ("Banheiro da suíte", "banheiro"), ("Quarto suíte", "suite"), ("Sala de jantar", "sala_jantar"), ("Sala de TV", "sala"), ("Área de serviço", "lavanderia"),
    ("Corredor dos quartos", "corredor"), ("Hall de entrada", "hall"), ("Cozinha americana", "cozinha"), ("Varanda gourmet", "varanda"),
    ("Quintal dos fundos", "quintal"), ("area_gourmet", "area_gourmet"), ("Home office", "escritorio"), ("Lavabo", "lavabo"), ("Garagem", "garagem"),
    ("Sótão", "outro"), ("", "outro"), (None, "outro"),
])
def test_resolve_room_type_keeps_the_name_said_first(said, key):
    assert resolve_room_type(said) == key


@pytest.mark.parametrize("said, key", [
    ("porcelanato", "porcelanato"), ("Piso de madeira", "madeira"), ("deck de madeira", "deck"), ("piso laminado", "madeira"), ("piso", "ceramica"),
    ("cerâmica", "ceramica"), ("grama sintética", "grama"), ("cimento queimado", "cimento"), ("Mármore", "marmore"), ("granito", "marmore"),
    ("taco", "madeira"), ("piso de pedra", "pedra"), ("terracota", "ceramica"), ("xyz", "ceramica"), (None, "ceramica"),
])
def test_resolve_floor(said, key):
    assert resolve_floor(said) == key


def test_resolve_floor_unknown_falls_back():
    assert resolve_floor("chão de nuvem", "cimento") == "cimento" and resolve_floor("", "grama") == "grama"


@pytest.mark.parametrize("value, color", [
    ("#ABC", "#aabbcc"), ("abcdef", "#abcdef"), ("#A1B2C3", "#a1b2c3"), (" #fff ", "#ffffff"), ("azul marinho", "#1f2f4a"), ("Verde-água", "#9fd1c2"),
    ("cinza claro", "#c4c6c8"), ("sofá cinza claro", "#c4c6c8"), ("Branco gelo", "#f4f2ec"), ("MOGNO", "#6d3b2a"),
])
def test_resolve_color_reads_hex_and_portuguese_names(value, color):
    assert resolve_color(value) == color


@pytest.mark.parametrize("junk", ["#abcd", "#12345g", "lixo", "", "  ", [1, 2], {"cor": "azul"}, 3.5])
def test_resolve_color_junk_gives_the_fallback(junk):
    assert resolve_color(junk) is None and resolve_color(junk, "#010203") == "#010203"
    assert resolve_color(None, "#010203") == "#010203"


def test_catalog_json_is_coherent():
    data = json.loads(json.dumps(catalog_json()))  # o painel recebe isto como JSON
    assert [c["key"] for c in data["categories"]] == list(CATEGORIES)
    keys = [k["key"] for k in data["kinds"]]
    assert len(keys) == len(set(keys)) == len(CATALOG) and len(keys) >= 99
    for k in data["kinds"]:
        assert k["w"] > 0 and k["d"] > 0 and k["h"] > 0 and k["label"], k
        assert k["mount"] in ("piso", "parede", "teto", "sobre") and k["cat"] in CATEGORIES, k
        assert (k["y"] > 0) if k["mount"] in ("parede", "sobre") else (k["y"] == 0), k  # na parede e em cima de algo: a altura do pé
    assert {r["key"] for r in data["rooms"]} == set(ROOM_TYPES) and data["floors"] == list(FLOOR_MATERIALS)
    for r in data["rooms"]:
        assert r["floor"] in FLOOR_MATERIALS and re.fullmatch(r"#[0-9a-f]{6}", r["color"]) and isinstance(r["outdoor"], bool)


def test_catalog_prompt_lists_every_key_by_category():
    prompt = catalog_prompt()
    for key in CATALOG:
        assert re.search(rf"(?<![\w]){re.escape(key)}(?![\w])", prompt), key
    assert prompt.count("\n") == len(CATEGORIES) - 1 and "armario_alto (Armário aéreo)" in prompt and "forno (Torre de forno)" in prompt
    assert "mesa_centro," in prompt  # a chave que já diz o que é vai sem rótulo


# =============================================================================== a planta (schema)
GARBAGE = [None, [], "casa", 42, float("nan"), {"rooms": None}, {"rooms": "sala"}, {"rooms": [None, 5, "a", []]}, {"rooms": {"id": "sala"}},
           {"levels": "terreo", "rooms": [{"level": ["x"], "id": ["a"], "floor": "madeira", "wall": 3}], "openings": 7, "items": {"a": 1},
            "path": "sala", "meta": [], "exterior": "azul"},
           {"rooms": [{}], "openings": [{"room": None, "wall": None}, {}], "items": [{"room": None}, None],
            "meta": {"warnings": ["a", None, 5, "  ", ["x"]], "summary": {"a": 1}}}]


@pytest.mark.parametrize("data", GARBAGE, ids=range(len(GARBAGE)))
def test_normalize_plan_turns_anything_into_a_valid_plan(data):
    plan = normalize_plan(data)
    check_plan(plan)
    assert plan["levels"][0]["id"] == "terreo" or plan["levels"][0]["name"]


def test_normalize_plan_clamps_absurd_numbers():
    plan = normalize_plan({"rooms": [{"id": "sala", "x": float("nan"), "z": 10 ** 400, "w": float("inf"), "d": -3, "h": 99, "confidence": "alta"}],
                           "items": [{"room": "sala", "type": "sofa", "x": 1e308, "z": -1e308, "w": float("nan"), "rot": -90, "y": float("inf"),
                                      "seats": "muitos"}],
                           "meta": {"warnings": ["a", None, 5, "  "]}})
    check_plan(plan)
    room, sofa = plan["rooms"][0], plan["items"][0]
    assert (room["x"], room["z"], room["w"], room["d"], room["h"], room["confidence"]) == (0.0, 0.0, 3.0, 0.6, 6.0, 0.6)
    assert (sofa["x"], sofa["z"], sofa["w"], sofa["rot"], sofa["y"], sofa["seats"]) == (3.0, 0.0, 2.0, 270.0, 0.0, 0)
    assert plan["meta"]["warnings"] == ["a", "5"]


@pytest.mark.parametrize("raw, want", [("4,2", 4.2), ("4.2 m", 4.2), (" 3,75m ", 3.75), ("5", 5.0), ("80 cm", 3.0), ("quatro", 3.0), ("-2,5", 0.6)])
def test_measures_written_as_text_with_a_comma(raw, want):
    """O modelo às vezes escreve a medida como texto, com a vírgula do português ("4,2"): vale o número, em metros. Antes, valia a
    medida padrão (3 m) e a casa saía torta sem aviso; "80 cm" continua não sendo lido como 80 m."""
    assert normalize_plan({"rooms": [{"id": "sala", "w": raw}]})["rooms"][0]["w"] == pytest.approx(want)


def test_measures_with_a_comma_in_the_sketch():
    plan = assemble({"comodos": [{"id": "sala", "nome": "Sala", "largura": "4,2", "profundidade": "3,5 m", "moveis": [
        {"tipo": "sofa", "parede": "fundo", "largura": "2,1", "afastamento": "0,3"}]}]})
    sala, sofa = plan["rooms"][0], plan["items"][0]
    assert (sala["w"], sala["d"], sofa["w"]) == (4.2, 3.5, 2.1) and sofa["z"] == pytest.approx(WALL_T + 0.3 + sofa["d"] / 2)


@pytest.mark.parametrize("rot, want", [(-0.0001, 0.0), (359.9996, 0.0), (360, 0.0), (720.5, 0.5), (-90, 270.0), (89.9999, 90.0)])
def test_rotation_stays_below_360_after_rounding(rot, want):
    """O editor gira o móvel com o mouse e manda 359,9996°: arredondado, dava 360 — fora de 0 ≤ rot < 360, e normalizar de novo mudava."""
    plan = normalize_plan({"rooms": [{"id": "sala"}], "items": [{"room": "sala", "type": "sofa", "rot": rot}]})
    assert plan["items"][0]["rot"] == want and normalize_plan(plan) == plan
    check_plan(plan)


def test_normalize_plan_repeated_ids_and_broken_references():
    plan = normalize_plan({
        "rooms": [{"id": "sala", "name": "Sala"}, {"id": "sala", "name": "Sala de TV"}, {"id": "Quarto Grande", "name": "Quarto"}],
        "openings": [{"room": "sala", "wall": "n", "to": "Quarto Grande"}, {"room": "sala_2", "wall": "x"}, {"room": "nada", "wall": "s"},
                     {"room": "sala", "wall": "s", "to": "sala"}, {"room": ["sala"], "wall": "n"}],
        "items": [{"id": "rack", "room": "sala", "type": "rack"}, {"id": "rack", "room": "sala_2", "type": "rack"},
                  {"id": "tv", "room": "sala", "type": "tv", "on": "rack"}, {"room": "nada", "type": "sofa"},
                  {"id": "vaso", "room": "Quarto Grande", "type": "vaso", "on": "rack"}, {"id": "a", "room": "sala", "on": "b"}, {"id": "b", "room": "sala", "on": "a"}],
        "path": ["sala", "nada", "Quarto Grande", 5]})
    check_plan(plan)
    assert [r["id"] for r in plan["rooms"]] == ["sala", "sala_2", "quarto_grande"]
    # quem chama "sala" fala do primeiro cômodo com esse id (o segundo virou "sala_2")
    assert [(o["room"], o["wall"], o["to"]) for o in plan["openings"]] == [("sala", "n", "quarto_grande"), ("sala", "s", None)]
    items = by_id(plan["items"])
    assert (items["rack"]["room"], items["rack_2"]["room"], items["tv"]["room"], items["tv"]["on"]) == ("sala", "sala_2", "sala", "rack")
    assert items["vaso"]["on"] is None  # o apoio está em outro cômodo
    assert (items["a"]["on"], items["b"]["on"]) == (None, "a")  # "A sobre B sobre A": quem fecha a volta fica solto
    assert plan["path"] == ["sala", "quarto_grande"] and "nada" not in {it["room"] for it in plan["items"]}


def test_normalize_plan_keeps_what_the_editor_sends():
    plan = demo()
    assert normalize_plan(plan) == plan and normalize_plan(json.loads(json.dumps(plan))) == plan
    check_plan(plan)


@pytest.mark.parametrize("side", SIDES)
def test_frac_offset_round_trip(side):
    room = {"w": 4.0, "d": 2.5}
    length = 4.0 if side in ("n", "s") else 2.5
    for f in (0.0, 0.13, 0.5, 0.87, 1.0):
        off = frac_to_offset(room, side, f)
        assert 0.0 <= off <= length and offset_to_frac(room, side, off) == pytest.approx(f)
    assert frac_to_offset(room, side, -1) == frac_to_offset(room, side, 0) and frac_to_offset(room, side, 7) == frac_to_offset(room, side, 1)


def test_frac_runs_left_to_right_of_who_looks_at_the_wall_from_inside():
    room = {"w": 4.0, "d": 2.5}
    # parede norte (olhando para o norte, a esquerda é o oeste) e leste (olhando para o leste, a esquerda é o norte): a partir do canto
    assert frac_to_offset(room, "n", 0.25) == pytest.approx(1.0) and frac_to_offset(room, "l", 0.2) == pytest.approx(0.5)
    # parede sul e oeste: a esquerda de quem olha é o leste / o sul — a conta vira
    assert frac_to_offset(room, "s", 0.25) == pytest.approx(3.0) and frac_to_offset(room, "o", 0.2) == pytest.approx(2.0)


@pytest.mark.parametrize("heading", list(HEADING_VEC))
def test_local_point_round_trip_and_corners(heading):
    room = {"x": 10.0, "z": 20.0, "w": 4.0, "d": 3.0, "heading": heading}
    rng = random.Random(heading)
    for _ in range(25):
        fx, fy = rng.random(), rng.random()
        x, z = local_to_point(room, fx, fy)
        assert 0 <= x <= 4.0 and 0 <= z <= 3.0 and point_to_local(room, x, z) == pytest.approx((fx, fy))
    # o canto da entrada à esquerda e o do fundo à direita de quem entra, para cada direção de entrada
    near_left = {"n": (0, 3), "l": (0, 0), "s": (4, 0), "o": (4, 3)}[heading]
    far_right = {"n": (4, 0), "l": (4, 3), "s": (0, 3), "o": (0, 0)}[heading]
    assert local_to_point(room, 0, 0) == pytest.approx(near_left) and local_to_point(room, 1, 1) == pytest.approx(far_right)
    # e as paredes "de quem entra": o fundo é para onde se andava; a entrada, de onde se veio
    assert local_to_side(heading, "fundo") == heading and local_to_side(heading, "entrada") == OPPOSITE[heading]
    for wall in ("entrada", "fundo", "esquerda", "direita"):
        assert side_to_local(heading, local_to_side(heading, wall)) == wall


def test_where_describe_and_find_in_the_demo_house():
    plan = demo()
    rooms = by_id(plan["rooms"])
    [(room, fridge)] = find_in_plan(plan, "geladeira")
    assert room["name"] == "Cozinha" and fridge["type"] == "geladeira"
    assert where_in_room(room, fridge) == "na parede da direita de quem entra, logo na entrada"
    assert find_in_plan(plan, "onde fica a geladeira?") == [(room, fridge)]
    # o guarda-roupa está nos dois quartos (e o cesto "de roupa" da lavanderia não entra na conta)
    hits = find_in_plan(plan, "guarda-roupa")
    assert {r["name"] for r, _it in hits} == {"Quarto do Theo", "Suíte"} and all(it["type"] == "guarda_roupa" for _r, it in hits)
    assert find_in_plan(plan, "o guarda-roupa da suíte")[0][0]["name"] == "Suíte"  # o cômodo dito desempata
    assert find_in_plan(plan, "unicórnio dourado") == [] and find_in_plan(plan, "") == [] and find_in_plan(plan, "?!") == []
    text = describe_room(plan, rooms["cozinha"])
    assert text.startswith("Cozinha (3.3 × 3.0 m, 10 m²). liga com Lavanderia, Sala. 1 janela. tem: ")
    assert "geladeira inox duplex na parede da direita de quem entra, logo na entrada" in text
    assert describe_room(plan, rooms["corredor"], max_items=2).endswith("; e mais 2.")
    summary = describe_plan(plan)
    assert summary.startswith("Casa de exemplo: 11 ambientes, cerca de 94 m² de área interna. Ambientes: Garagem (29 m²)")
    assert plan_stats(plan) == {"rooms": 11, "items": 86, "openings": 20, "area": 93.7, "outdoor_area": 91.6, "levels": 1}


# =============================================================================== a montagem (layout)
def test_demo_house_assembles_cleanly():
    plan = demo()
    check_plan(plan)
    rooms = by_id(plan["rooms"])
    assert plan["meta"]["warnings"] == [] and plan["meta"]["demo"] and plan["name"] == "Casa de exemplo" and set(rooms) == set(DEMO_ROOMS)
    for rid, (x, z, w, d, heading) in DEMO_ROOMS.items():
        r = rooms[rid]
        assert (r["x"], r["z"], r["w"], r["d"]) == pytest.approx((x, z, w, d), abs=0.05) and r["heading"] == heading, rid
    listed = plan["rooms"]
    assert not any(_overlap(a, b) > 1e-6 for k, a in enumerate(listed) for b in listed[k + 1:])
    assert {frozenset((o["room"], o["to"])) for o in plan["openings"] if o["to"]} == DEMO_PASSAGES
    assert_passages_on_shared_walls(plan)
    [main] = [o for o in plan["openings"] if o.get("main")]
    assert (main["kind"], main["room"], main["wall"], main["to"]) == ("portao", "garagem", "s", None)
    # janela nunca dá para dentro de outro cômodo coberto (para a garagem aberta ou o quintal, pode: a da sala dá para a garagem)
    windows = [o for o in plan["openings"] if o["kind"] == "janela"]
    assert len(windows) == 8
    for o in windows:
        px, pz = opening_xz(rooms[o["room"]], o)
        for b in listed:
            if b["id"] != o["room"] and not b["outdoor"]:
                inside = b["x"] - 0.01 <= px <= b["x"] + b["w"] + 0.01 and b["z"] - 0.01 <= pz <= b["z"] + b["d"] + 0.01
                assert not inside, f"janela {o['id']} dá para {b['id']}"


def test_demo_house_furniture_is_in_place():
    plan = demo()
    rooms = by_id(plan["rooms"])
    items = by_id(plan["items"])
    for it in plan["items"]:
        room = rooms[it["room"]]
        hx, hz = footprint(it)
        assert -1e-3 <= it["x"] - hx and it["x"] + hx <= room["w"] + 1e-3 and -1e-3 <= it["z"] - hz and it["z"] + hz <= room["d"] + 1e-3, it["id"]
        if not room["outdoor"]:
            assert it["y"] + it["h"] <= room["h"] + 1e-3, it["id"]
        kind = CATALOG[it["type"]]
        if kind.solid and kind.mount == "piso" and not it["on"]:  # nenhum móvel sólido de piso na frente de uma porta
            for oid, (x0, z0, x1, z1) in door_zones(plan, room):
                ox = min(it["x"] + hx, x1) - max(it["x"] - hx, x0)
                oz = min(it["z"] + hz, z1) - max(it["z"] - hz, z0)
                assert ox <= 0.02 or oz <= 0.02, f"{it['id']} na frente de {oid}"
    riders = [it for it in plan["items"] if it["on"]]
    assert {(it["type"], it["on"]) for it in riders} >= {("tv", "rack"), ("bip", "aparador"), ("microondas", "bancada"), ("computador", "mesa")}
    for it in riders:  # em cima do apoio: na altura do tampo e dentro dele
        base = items[it["on"]]
        bx, bz = footprint(base)
        assert it["room"] == base["room"] and it["y"] == pytest.approx(base["y"] + base["h"]), it["id"]
        assert abs(it["x"] - base["x"]) <= bx and abs(it["z"] - base["z"]) <= bz, it["id"]
    # a TV de frente para o sofá: o rack está na parede da direita da sala (leste), virado para dentro
    tv, rack = items["tv"], items["rack"]
    assert rack["wall"] == "l" and rack["rot"] == 270.0 and tv["rot"] == rack["rot"] and rack["x"] > rooms["sala"]["w"] - 0.5


def test_door_mentioned_only_by_the_room_already_placed():
    plan = assemble({"comodos": [
        {"id": "sala", "nome": "Sala", "largura": 4, "profundidade": 4, "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("porta", "esquerda", 0.5, "quarto")]},
        {"id": "quarto", "nome": "Quarto", "largura": 3, "profundidade": 3, "entrada": {"de": "sala"}, "aberturas": []}]})
    rooms = by_id(plan["rooms"])
    assert plan["meta"]["warnings"] == [] and rooms["quarto"]["heading"] == "o"  # entrou andando para oeste, pela parede da esquerda da sala
    assert rooms["quarto"]["x"] + rooms["quarto"]["w"] == pytest.approx(rooms["sala"]["x"])
    assert [(o["room"], o["to"]) for o in plan["openings"] if o["to"]] == [("sala", "quarto")]
    assert_passages_on_shared_walls(plan)


def test_door_mentioned_only_by_the_new_room_picks_a_free_wall():
    plan = assemble({"comodos": [
        {"id": "sala", "nome": "Sala", "largura": 4, "profundidade": 4, "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True)]},
        {"id": "quarto", "nome": "Quarto", "largura": 3, "profundidade": 3, "entrada": {"de": "sala"}, "aberturas": [ab("porta", "entrada", 0.5, "sala", e_entrada=True)]}]})
    assert plan["meta"]["warnings"] == ["Quarto: Sala não mostrou onde fica a porta entre os dois — escolhi uma parede livre; confira."]
    assert [frozenset((o["room"], o["to"])) for o in plan["openings"] if o["to"]] == [frozenset(("sala", "quarto"))]
    assert_passages_on_shared_walls(plan)


def test_rooms_that_would_overlap_are_squeezed_with_a_warning():
    """Dois cômodos de 3 m ditos na mesma porta do fundo de um hall de 3 m: não cabem os dois ali — a montagem os põe lado a lado,
    encolhe as medidas e avisa, sem cômodo nenhum por cima do outro e com as duas portas no hall."""
    plan = assemble({"comodos": [
        {"id": "hall", "nome": "Hall", "largura": 3, "profundidade": 3,
         "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("porta", "fundo", 0.5, "quarto"), ab("porta", "fundo", 0.5, "escritorio")]},
        {"id": "quarto", "nome": "Quarto", "largura": 3, "profundidade": 3, "entrada": {"de": "hall"}, "aberturas": [ab("porta", "entrada", 0.5, "hall", e_entrada=True)]},
        {"id": "escritorio", "nome": "Escritório", "largura": 3, "profundidade": 3, "entrada": {"de": "hall"},
         "aberturas": [ab("porta", "entrada", 0.5, "hall", e_entrada=True)]}]})
    listed = plan["rooms"]
    assert not any(_overlap(a, b) > 1e-3 for k, a in enumerate(listed) for b in listed[k + 1:])
    assert {frozenset((o["room"], o["to"])) for o in plan["openings"] if o["to"]} == {frozenset(("hall", "quarto")), frozenset(("hall", "escritorio"))}
    assert_passages_on_shared_walls(plan)
    warnings = " ".join(plan["meta"]["warnings"])
    assert "as medidas foram ajustadas" in warnings and "Quarto" in warnings and "Escritório" in warnings


def test_room_without_a_door_goes_beside_the_house_and_unknown_destination_becomes_an_exit():
    plan = assemble({"comodos": [
        {"id": "sala", "nome": "Sala", "largura": 4, "profundidade": 4,
         "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("porta", "fundo", 0.5, "sotao"), ab("porta", "esquerda", 0.5, "lado de fora")]},
        {"id": "despensa", "nome": "Despensa", "largura": 2, "profundidade": 2, "aberturas": []}]})
    rooms = by_id(plan["rooms"])
    assert plan["meta"]["warnings"] == [
        "Sala: uma porta leva a “sotao”, que não está na lista de cômodos — ficou como saída para fora.",
        "Despensa: não achei a porta que liga este cômodo ao resto — ficou ao lado da casa; arraste para o lugar."]
    assert rooms["despensa"]["x"] >= rooms["sala"]["x"] + rooms["sala"]["w"] and _overlap(rooms["sala"], rooms["despensa"]) == 0
    exits = sorted((o["wall"], o["to"], bool(o.get("main"))) for o in plan["openings"])
    assert exits == [("n", None, False), ("o", None, False), ("s", None, True)]  # "lado de fora" não é aviso: é saída mesmo


def test_exit_door_never_opens_into_a_covered_room():
    """Uma porta "para fora" numa parede que a montagem colou inteira na cozinha abria para dentro dela: passa para o ponto de fora
    mais perto, noutra parede do mesmo cômodo, com aviso. Para uma área aberta (quintal, garagem, jardim) ela fica onde foi dita."""
    def house(neighbor: str, tipo: str) -> dict:
        return assemble({"comodos": [
            {"id": "sala", "nome": "Sala", "largura": 4, "profundidade": 4,
             "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.3, neighbor), ab("porta", "fundo", 0.8, "fora")]},
            {"id": neighbor, "nome": neighbor.title(), "tipo": tipo, "largura": 4, "profundidade": 3, "entrada": {"de": "sala"},
             "aberturas": [ab("vao", "entrada", 0.3, "sala", e_entrada=True)]}]})

    plan = house("cozinha", "cozinha")
    check_plan(plan)
    rooms = by_id(plan["rooms"])
    exits = sorted((o["wall"], round(o["offset"], 2), bool(o["main"])) for o in plan["openings"] if not o["to"] and o["kind"] != "janela")
    assert exits == [("l", 0.51, False), ("s", 2.0, True)]  # a do fundo foi para a parede leste, no canto junto do fundo
    kitchen = rooms["cozinha"]
    for o in plan["openings"]:
        if not o["to"]:
            x, z = opening_xz(rooms[o["room"]], o)
            assert not (kitchen["x"] - 0.01 <= x <= kitchen["x"] + kitchen["w"] + 0.01 and kitchen["z"] - 0.01 <= z <= kitchen["z"] + kitchen["d"] + 0.01), o["id"]
    assert plan["meta"]["warnings"] == ["Sala: uma porta para fora dava para dentro de outro cômodo — passou para outra parede; confira."]
    yard = house("quintal", "quintal")  # o quintal é aberto: a porta do fundo dá para ele, como foi dito
    exits = sorted((o["wall"], round(o["offset"], 2)) for o in yard["openings"] if not o["to"] and o["kind"] != "janela")
    assert exits == [("n", 3.2), ("s", 2.0)] and yard["meta"]["warnings"] == []


def test_cycle_of_doors_closes():
    """Sala, cozinha e corredor ligados os três entre si (A-B-C-A): a casa fecha sem aviso, no lugar certo."""
    plan = assemble({"comodos": [
        {"id": "sala", "nome": "Sala", "largura": 4, "profundidade": 4,
         "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("vao", "fundo", 0.5, "cozinha"), ab("porta", "direita", 0.5, "corredor")]},
        {"id": "cozinha", "nome": "Cozinha", "largura": 4, "profundidade": 3, "entrada": {"de": "sala"},
         "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True), ab("porta", "direita", 0.5, "corredor")]},
        {"id": "corredor", "nome": "Corredor", "largura": 7, "profundidade": 1.2, "entrada": {"de": "sala"},
         "aberturas": [ab("porta", "entrada", 5 / 7, "sala", e_entrada=True), ab("porta", "entrada", 1.5 / 7, "cozinha")]}],
        "percurso": ["sala", "cozinha", "corredor"]})
    rooms = by_id(plan["rooms"])
    assert plan["meta"]["warnings"] == []
    got = {rid: (r["x"], r["z"], r["w"], r["d"]) for rid, r in rooms.items()}
    for rid, want in {"sala": (0, 3, 4, 4), "cozinha": (0, 0, 4, 3), "corredor": (4, 0, 1.2, 7)}.items():
        assert got[rid] == pytest.approx(want, abs=0.05), rid
    assert {frozenset((o["room"], o["to"])) for o in plan["openings"] if o["to"]} == {
        frozenset(("sala", "cozinha")), frozenset(("sala", "corredor")), frozenset(("cozinha", "corredor"))}
    assert_passages_on_shared_walls(plan)


def test_two_floors():
    plan = assemble({"pavimentos": [{"id": "terreo", "nome": "Térreo"}, {"id": "superior", "nome": "Andar de cima"}], "comodos": [
        {"id": "sala", "nome": "Sala", "largura": 5, "profundidade": 4, "pavimento": "terreo",
         "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("escada", "fundo", 0.5, "quarto")]},
        {"id": "quarto", "nome": "Quarto", "largura": 3, "profundidade": 3, "pavimento": "Andar de cima", "entrada": {"de": "sala"},  # pelo nome
         "aberturas": [ab("escada", "entrada", 0.5, "sala", e_entrada=True), ab("porta", "fundo", 0.5, "banheiro")]},
        {"id": "banheiro", "nome": "Banheiro", "largura": 2, "profundidade": 2, "pavimento": "superior", "entrada": {"de": "quarto"},
         "aberturas": [ab("porta", "entrada", 0.5, "quarto", e_entrada=True)]}]})
    check_plan(plan)
    rooms = by_id(plan["rooms"])
    # o andar de cima fica sobre o pé-direito típico do térreo (2,7 m, o padrão) mais a laje de 0,2 m
    assert plan["levels"] == [{"id": "terreo", "name": "Térreo", "elevation": 0.0}, {"id": "superior", "name": "Andar de cima", "elevation": 2.9}]
    assert [rooms[r]["level"] for r in ("sala", "quarto", "banheiro")] == ["terreo", "superior", "superior"]
    sala, quarto = rooms["sala"], rooms["quarto"]
    # o andar de cima nasce em cima do cômodo de onde a escada sobe — e avisa para conferir; depois o quarto cresce até cobrir a
    # sala embaixo (o modelo mede para menos), com aviso: fica todo sobre ela e passa de 3 × 3 m
    assert sala["x"] - 0.11 <= quarto["x"] and quarto["x"] + quarto["w"] <= sala["x"] + sala["w"] + 0.11
    assert sala["z"] - 0.11 <= quarto["z"] and quarto["z"] + quarto["d"] <= sala["z"] + sala["d"] + 0.11
    assert quarto["w"] * quarto["d"] > 3 * 3 * 1.5
    warns = plan["meta"]["warnings"]
    assert warns[0] == "Quarto: pus o pavimento de cima alinhado com Sala — confira a posição da escada."
    assert any(w.startswith("Andar de cima: estiquei os cômodos para cobrir o pavimento de baixo") for w in warns)
    assert [(o["room"], o["to"]) for o in plan["openings"] if o["to"]] == [("quarto", "banheiro")]  # a escada não vira porta
    assert_passages_on_shared_walls(plan)


@pytest.mark.parametrize("sketch", [{}, None, [], {"comodos": []}, {"comodos": "sala", "pavimentos": 5, "percurso": {"a": 1}}, {"comodos": [None, 3]}])
def test_empty_sketch_gives_an_empty_plan_with_a_warning(sketch):
    plan = assemble(sketch)
    check_plan(plan)
    assert plan["rooms"] == [] and plan["meta"]["warnings"] == ["o modelo não encontrou nenhum cômodo no vídeo"]


@pytest.mark.parametrize("value, frac", [
    (0.7, 0.7), (70, 0.7), ("70%", 0.7), ("50 %", 0.5), ("0,7", 0.7), ("70", 0.7), (0, 0.0), (1, 1.0), (1.05, 1.0), (1.5, 1.0), (2.5, 0.025),
    (-3, 0.0), (250, 1.0), ("esquerda", 0.2), ("à direita", 0.8), ("canto esquerdo", 0.1), ("no centro", 0.5), ("meio", 0.5), ("no fim", 0.85),
    ("início", 0.15), (None, 0.5), ("", 0.5), ("abc", 0.5), (float("nan"), 0.5), (float("inf"), 0.5), ("nan", 0.5), (10 ** 400, 0.5), (True, 0.5),
    ([0.3], 0.5),
])
def test_frac_reads_numbers_percents_and_words(value, frac):
    assert _frac(value) == pytest.approx(frac)


def test_frac_overshoot_is_the_end_of_the_wall_not_one_percent():
    """1.05 é "lá no fim" que passou da conta; lido como 1,05% o móvel ia para a outra ponta da parede."""
    assert _frac(1.05) == 1.0 and _frac(1.2) == 1.0 and _frac(2.0) == 1.0 and _frac(3) == pytest.approx(0.03) and _frac(95) == pytest.approx(0.95)


@pytest.mark.parametrize("value, wall", [
    ("parede do fundo", "fundo"), ("Lado esquerdo", "esquerda"), ("à direita", "direita"), ("atrás de quem entra", "entrada"), ("centro", "centro"),
    ("meio do cômodo", "centro"), ("em frente à porta", "fundo"), ("entrada", "entrada"), ("", "fundo"), (None, "fundo"), ("xyz", "fundo"),
])
def test_wall_words(value, wall):
    assert _wall(value) == wall


def test_positions_in_words_and_percents_land_where_said():
    plan = assemble({"comodos": [{"id": "sala", "nome": "Sala", "largura": 5, "profundidade": 4,
                                  "aberturas": [ab("porta", "entrada", "esquerda", "rua", e_entrada=True), ab("janela", "fundo", "70%", largura=1.0)],
                                  "moveis": [{"tipo": "estante", "parede": "fundo", "posicao": 30, "largura": 1.0},
                                             {"tipo": "tapete", "parede": "centro", "posicao_x": "direita", "posicao_y": "0,25", "largura": 1, "profundidade": 1}]}]})
    sala = plan["rooms"][0]
    ops = {o["kind"]: o for o in plan["openings"]}
    assert ops["porta"]["wall"] == "s" and ops["porta"]["offset"] == pytest.approx(0.2 * 5)  # entrada: 0 = à esquerda de quem entra (oeste)
    assert ops["janela"]["wall"] == "n" and ops["janela"]["offset"] == pytest.approx(0.7 * 5)
    items = {it["type"]: it for it in plan["items"]}
    assert items["estante"]["x"] == pytest.approx(0.3 * 5) and items["estante"]["wall"] == "n"
    assert (items["tapete"]["x"], items["tapete"]["z"]) == pytest.approx((0.8 * 5, sala["d"] - 0.25 * sala["d"]))


def test_things_on_top_find_their_base_by_id_type_or_name():
    plan = assemble({"comodos": [{"id": "sala", "nome": "Sala", "largura": 4, "profundidade": 4, "moveis": [
        {"id": "r1", "tipo": "rack", "descricao": "rack da TV", "parede": "direita"},
        {"tipo": "aparador", "descricao": "aparador branco", "parede": "fundo"},
        {"tipo": "tv", "sobre": "r1"},  # pelo id
        {"tipo": "vaso", "sobre": "aparador"},  # pelo tipo
        {"tipo": "abajur", "sobre": "Aparador Branco"},  # pelo nome dito
        {"tipo": "eletro", "descricao": "rádio", "sobre": "?!"}]}]})  # nada que se leia: não cai em cima do primeiro móvel
    items = {it["type"]: it for it in plan["items"]}
    assert items["tv"]["on"] == items["rack"]["id"] and items["tv"]["y"] == pytest.approx(items["rack"]["h"])
    assert items["vaso"]["on"] == items["abajur"]["on"] == items["aparador"]["id"] and items["eletro"]["on"] is None


def test_things_on_a_raised_base_sit_on_its_top():
    """O rack suspenso (de piso, mas com `altura_do_chao`): a TV vai para cima do tampo dele, não para dentro."""
    plan = assemble({"comodos": [{"id": "sala", "nome": "Sala", "largura": 4, "profundidade": 4, "moveis": [
        {"id": "r1", "tipo": "rack", "descricao": "rack suspenso", "parede": "direita", "altura_do_chao": 0.4, "altura": 0.35},
        {"tipo": "tv", "sobre": "r1"}]}]})
    check_plan(plan)
    items = {it["type"]: it for it in plan["items"]}
    assert items["rack"]["y"] == pytest.approx(0.4) and items["tv"]["y"] == pytest.approx(0.75)
    again = apply_room_sketch(plan, "sala", room_to_sketch(plan, "sala"))  # e a ida e volta pelo croqui não muda isso
    assert {it["type"]: it["y"] for it in again["items"]} == {"rack": pytest.approx(0.4), "tv": pytest.approx(0.75)}


def _heading_house(through: str) -> dict:
    """Um hall (6 × 4 m, entrando pela rua) e um quarto (4 de largura × 3 de fundo) que se entra pela parede `through` do hall. No
    quarto: janela no fundo a 0,2, janela na parede da esquerda a 0,2 e uma cômoda na parede da direita a 0,8."""
    hall_doors = [ab("porta", "entrada", 0.15, "rua", e_entrada=True), ab("porta", through, 0.8 if through == "entrada" else 0.5, "quarto")]
    return {"comodos": [
        {"id": "hall", "nome": "Hall", "largura": 6, "profundidade": 4, "aberturas": hall_doors},
        {"id": "quarto", "nome": "Quarto", "largura": 4, "profundidade": 3, "entrada": {"de": "hall"},
         "aberturas": [ab("porta", "entrada", 0.5, "hall", e_entrada=True), ab("janela", "fundo", 0.2, largura=0.6), ab("janela", "esquerda", 0.2, largura=0.6)],
         "moveis": [{"tipo": "comoda", "descricao": "cômoda", "parede": "direita", "posicao": 0.8, "largura": 0.9, "profundidade": 0.45}]}]}


@pytest.mark.parametrize("through, heading", [("fundo", "n"), ("direita", "l"), ("esquerda", "o"), ("entrada", "s")])
def test_position_convention_for_each_heading(through, heading):
    """Paredes da entrada e do fundo: 0 = à esquerda de quem entra; paredes laterais: 0 = junto da entrada. Conferido nas
    coordenadas da planta para as quatro direções em que se pode entrar num cômodo."""
    plan = assemble(_heading_house(through))
    rooms = by_id(plan["rooms"])
    hall, q = rooms["hall"], rooms["quarto"]
    assert plan["meta"]["warnings"] == [] and q["heading"] == heading
    assert (q["w"], q["d"]) == pytest.approx((4, 3) if heading in ("n", "s") else (3, 4), abs=0.01)
    x, z, w, d = q["x"], q["z"], q["w"], q["d"]
    windows = {o["wall"]: opening_xz(q, o) for o in plan["openings"] if o["kind"] == "janela"}
    fundo, esquerda = local_to_side(heading, "fundo"), local_to_side(heading, "esquerda")
    want_fundo = {"n": (x + 0.2 * w, z), "l": (x + w, z + 0.2 * d), "s": (x + 0.8 * w, z + d), "o": (x, z + 0.8 * d)}[heading]
    want_esq = {"n": (x, z + 0.8 * d), "l": (x + 0.2 * w, z), "s": (x + w, z + 0.2 * d), "o": (x + 0.8 * w, z + d)}[heading]
    assert windows[fundo] == pytest.approx(want_fundo, abs=0.01) and windows[esquerda] == pytest.approx(want_esq, abs=0.01)
    comoda = next(it for it in plan["items"] if it["type"] == "comoda")
    gap = WALL_T + 0.45 / 2  # encostada: a meia parede e meia cômoda da linha do cômodo
    want = {"n": (w - gap, 0.2 * d), "l": (0.8 * w, d - gap), "s": (gap, 0.8 * d), "o": (0.2 * w, gap)}[heading]
    assert (comoda["x"], comoda["z"]) == pytest.approx(want, abs=0.01) and comoda["wall"] == local_to_side(heading, "direita")
    # a porta da rua: na parede da entrada do hall, a 0,15 da esquerda de quem entra (o oeste)
    street = next(o for o in plan["openings"] if o.get("main"))
    assert street["wall"] == "s" and opening_xz(hall, street) == pytest.approx((hall["x"] + 0.15 * 6, hall["z"] + 4), abs=0.01)
    assert_passages_on_shared_walls(plan)


def test_repeated_room_ids_in_the_sketch_keep_pointing_to_the_first():
    plan = assemble({"comodos": [
        {"id": "sala", "nome": "Sala", "largura": 4, "profundidade": 4, "aberturas": [ab("porta", "entrada", 0.5, "rua", e_entrada=True), ab("porta", "fundo", 0.5, "sala_2")]},
        {"id": "sala", "nome": "Sala de TV", "largura": 3, "profundidade": 3, "entrada": {"de": "sala"}, "aberturas": [ab("porta", "entrada", 0.5, "sala", e_entrada=True)]}]})
    rooms = by_id(plan["rooms"])
    assert set(rooms) == {"sala", "sala_2"} and rooms["sala"]["name"] == "Sala"
    assert [frozenset((o["room"], o["to"])) for o in plan["openings"] if o["to"]] == [frozenset(("sala", "sala_2"))]
    assert plan["meta"]["warnings"] == []


# =============================================================================== o croqui de um cômodo (ajuste por texto, reanálise)
def assert_same_passages(got_plan: dict, want_plan: dict, what: str = "") -> None:
    """As mesmas portas, vãos e janelas, cada uma a menos de 1 cm de onde estava."""
    got, want = passages(got_plan), passages(want_plan)
    assert got.keys() == want.keys(), what
    for key in want:
        for (x1, z1, w1), (x2, z2, w2) in zip(want[key], got[key]):
            assert abs(x1 - x2) < 0.01 and abs(z1 - z2) < 0.01 and abs(w1 - w2) < 0.005, (what, key)


def test_room_sketch_round_trip_leaves_the_house_as_it_was():
    plan = demo()
    for room in plan["rooms"]:
        again = apply_room_sketch(plan, room["id"], room_to_sketch(plan, room["id"]))
        assert again["rooms"] == plan["rooms"] and again["meta"]["warnings"] == plan["meta"]["warnings"], room["id"]
        assert_same_passages(again, plan, room["id"])
        before, after = by_id(plan["items"]), by_id(again["items"])
        assert before.keys() == after.keys(), room["id"]
        for iid, a in before.items():
            b = after[iid]
            assert b["room"] == a["room"] and b["type"] == a["type"] and b["on"] == a["on"] and b["rot"] == a["rot"], (room["id"], iid)
            assert abs(a["x"] - b["x"]) < 0.01 and abs(a["z"] - b["z"]) < 0.01 and abs(a["y"] - b["y"]) < 0.01, (room["id"], iid)
            assert (b["w"], b["d"], b["h"]) == (a["w"], a["d"], a["h"]), (room["id"], iid)


def test_room_sketch_keeps_the_facing_of_loose_things_near_a_wall():
    """O carro de frente para o fundo da garagem fica rente à parede do fundo, mas de frente para ela: o croqui o descreve solto,
    com `voltado_para`, e não "encostado" (que o devolveria virado de costas)."""
    plan = demo()
    sketch = room_to_sketch(plan, "garagem")
    car = next(m for m in sketch["moveis"] if m["tipo"] == "carro")
    assert car["parede"] == "centro" and car["voltado_para"] == "fundo"
    again = by_id(apply_room_sketch(plan, "garagem", sketch)["items"])
    assert again["carro"]["rot"] == by_id(plan["items"])["carro"]["rot"] == 180.0


def test_applying_an_edited_room_sketch_changes_only_that_room():
    plan = demo()
    sketch = room_to_sketch(plan, "cozinha")
    assert sketch["largura"] == 3.3 and sketch["profundidade"] == 3.0 and {a.get("leva_a") for a in sketch["aberturas"]} == {"sala", "lavanderia", None}
    sketch["moveis"] = [m for m in sketch["moveis"] if m["tipo"] != "lixeira"]  # tira a lixeira de pedal
    fridge = next(m for m in sketch["moveis"] if m["tipo"] == "geladeira")
    fridge.update({"parede": "fundo", "posicao": 0.1, "afastamento": 0})  # a geladeira vai para o fundo, à esquerda
    sketch["moveis"].append({"tipo": "planta", "descricao": "vaso de planta", "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.4})
    sketch["paredes"]["cor"] = "verde claro"
    new = apply_room_sketch(plan, "cozinha", sketch)
    check_plan(new)
    rooms, before, after = by_id(new["rooms"]), by_id(plan["items"]), by_id(new["items"])
    assert rooms["cozinha"]["wall"]["color"] == "#a9c9a0"
    cozinha = [it for it in new["items"] if it["room"] == "cozinha"]
    assert "lixeira" not in {it["type"] for it in cozinha} and "planta" in {it["type"] for it in cozinha}
    assert after["geladeira"]["wall"] == "n" and after["geladeira"]["z"] < 0.6  # encostada na parede do fundo (o norte)
    # o resto da casa não foi tocado: cômodos, móveis dos outros (até a lixeira da garagem) e as passagens
    assert [r for r in new["rooms"] if r["id"] != "cozinha"] == [r for r in plan["rooms"] if r["id"] != "cozinha"]
    assert {k: v for k, v in after.items() if v["room"] != "cozinha"} == {k: v for k, v in before.items() if v["room"] != "cozinha"}
    assert after["lixeira"]["room"] == "garagem"
    assert_same_passages(new, plan)
    assert_passages_on_shared_walls(new)


def test_moving_a_door_in_the_room_sketch_keeps_it_on_the_shared_wall():
    plan = demo()
    old = next(o for o in plan["openings"] if {o["room"], o["to"]} == {"cozinha", "lavanderia"})
    old_z = opening_xz(by_id(plan["rooms"])[old["room"]], old)[1]
    sketch = room_to_sketch(plan, "cozinha")
    door = next(a for a in sketch["aberturas"] if a.get("leva_a") == "lavanderia")
    door["posicao"] = 0.02  # lá no canto, junto da entrada da cozinha (o sul): a porta para no fim da parede que as duas dividem
    new = apply_room_sketch(plan, "cozinha", sketch)
    [moved] = [o for o in new["openings"] if {o["room"], o["to"]} == {"cozinha", "lavanderia"}]
    rooms = by_id(new["rooms"])
    z = opening_xz(rooms[moved["room"]], moved)[1]
    assert z > old_z + 0.5 and z + moved["width"] / 2 <= rooms["cozinha"]["z"] + rooms["cozinha"]["d"] + 0.01
    assert_passages_on_shared_walls(new)
    # uma porta para um cômodo sem parede em comum não é inventada: vira aviso
    sketch["aberturas"].append(ab("porta", "fundo", 0.5, "suite"))
    far = apply_room_sketch(plan, "cozinha", sketch)
    assert any("não há parede em comum com Suíte" in w for w in far["meta"]["warnings"])
    assert not any({o["room"], o["to"]} == {"cozinha", "suite"} for o in far["openings"])


@pytest.mark.parametrize("junk", ["missing", None, 5, "porta", {"tipo": "porta"}])
def test_a_half_answer_does_not_wipe_the_room(junk):
    """O modelo devolveu o croqui sem a lista (ou com outra coisa no lugar dela): as portas, janelas e móveis do cômodo ficam como
    estavam — antes, as portas sumiam (a cozinha se soltava da casa) ou um número derrubava o ajuste."""
    plan = demo()
    sketch = room_to_sketch(plan, "cozinha")
    sketch["paredes"]["cor"] = "verde claro"  # o que veio de fato vale
    for key in ("aberturas", "moveis"):
        if junk == "missing":
            sketch.pop(key)
        else:
            sketch[key] = junk
    new = apply_room_sketch(plan, "cozinha", sketch)
    check_plan(new)
    assert by_id(new["rooms"])["cozinha"]["wall"]["color"] == "#a9c9a0"
    assert_same_passages(new, plan, "cozinha")
    assert [it for it in new["items"] if it["room"] == "cozinha"] == [it for it in plan["items"] if it["room"] == "cozinha"]
    # uma lista vazia, sim, é o modelo dizendo que não há nada: os móveis saem
    empty = apply_room_sketch(plan, "cozinha", {**room_to_sketch(plan, "cozinha"), "moveis": []})
    assert not [it for it in empty["items"] if it["room"] == "cozinha"] and len(empty["items"]) == len(plan["items"]) - 10


# =============================================================================== o desenho (render)
def _amber(png: bytes) -> int:
    from PIL import Image

    rgb = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
    return int((np.abs(rgb - (242, 193, 78)).sum(-1) < 30).sum())


def test_render_plan_png_has_the_requested_width_and_highlights_an_item():
    Image = pytest.importorskip("PIL.Image")
    from brain.map3d.render import render_plan_png

    plan = demo()
    fridge = next(it["id"] for it in plan["items"] if it["type"] == "geladeira")
    plain = render_plan_png(plan, width=640)
    lit = render_plan_png(plan, width=640, highlight={fridge})
    assert plain[:8] == lit[:8] == b"\x89PNG\r\n\x1a\n"
    img = Image.open(io.BytesIO(lit))
    img.load()
    assert img.size[0] == 640 and img.size[1] > 640  # a casa de exemplo é mais funda que larga
    assert _amber(lit) > _amber(plain) + 200  # a geladeira sai em âmbar, com o anel em volta
    assert render_plan_png(plan, width=300, labels=False)[:8] == b"\x89PNG\r\n\x1a\n"
    assert render_plan_png({"rooms": []}, width=200)[:8] == b"\x89PNG\r\n\x1a\n"  # planta vazia não quebra


def _glyph(font, ch: str):
    from PIL import Image, ImageDraw

    img = Image.new("L", (64, 64), 0)
    ImageDraw.Draw(img).text((8, 8), ch, fill=255, font=font)
    return np.asarray(img)


def test_render_labels_use_a_font_with_accents_or_fall_back_to_ascii(monkeypatch):
    pytest.importorskip("PIL")
    from brain.map3d import render

    render._font_file.cache_clear()
    render._font.cache_clear()
    try:
        path = render._font_file()
        if path is not None:  # macOS e Linux comuns têm uma: "í" e "²" com desenho próprio (a fonte do Pillow desenha a mesma caixinha)
            assert path in render.FONT_PATHS and render._label("Suíte 30 m²") == "Suíte 30 m²"
            font = render._font(24)
            assert not np.array_equal(_glyph(font, "í"), _glyph(font, "ì")) and not np.array_equal(_glyph(font, "²"), _glyph(font, "³"))
        monkeypatch.setattr(render, "FONT_PATHS", ("/nao/existe/fonte.ttf",))
        render._font_file.cache_clear()
        render._font.cache_clear()
        assert render._font_file() is None
        assert render._label("Suíte 30 m² — Área de serviço") == "Suite 30 m2 - Area de servico"
        assert render.render_plan_png(demo(), width=400)[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        render._font_file.cache_clear()
        render._font.cache_clear()


def test_render_rooms_far_apart_keep_the_image_small():
    """Dois cômodos estreitos a 1 km um do outro (o editor deixa arrastar até ±500 m): a altura pedia 7 GB de memória. A imagem não
    passa de 3 larguras e o desenho encolhe, centrado — e os dois cômodos continuam nela."""
    Image = pytest.importorskip("PIL.Image")
    from brain.map3d.render import MAX_ASPECT, render_plan_png

    plan = normalize_plan({"rooms": [{"id": "a", "x": 0, "z": -500, "w": 40, "d": 40, "floor": {"color": "#ff0000"}},
                                     {"id": "b", "x": 0, "z": 460, "w": 40, "d": 40, "floor": {"color": "#ff0000"}}]})
    img = Image.open(io.BytesIO(render_plan_png(plan, width=300, labels=False))).convert("RGB")
    assert img.size[0] == 300 and abs(img.size[1] - 300 * MAX_ASPECT) <= 1
    red = np.argwhere(np.abs(np.asarray(img).astype(int) - (226, 2, 2)).sum(-1) < 60)
    assert red[:, 0].min() < 40 and red[:, 0].max() > img.size[1] - 40 and abs(red[:, 1].mean() - 150) < 3  # um em cima, outro embaixo, no meio
    # a casa de exemplo (mais funda que larga, mas bem menos que 3 vezes) sai igual: a largura inteira
    demo_img = Image.open(io.BytesIO(render_plan_png(demo(), width=300)))
    assert demo_img.size[0] == 300 and 300 < demo_img.size[1] < 900


# =============================================================================== o vídeo
def make_video(path: Path, seconds: int = 8, fps: int = 10, size: tuple[int, int] = (320, 240)) -> Path:
    """Um vídeo curto de "cômodos": cada segundo uma cena diferente, borrada na primeira metade do segundo e nítida na segunda."""
    cv2 = pytest.importorskip("cv2")
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    if not writer.isOpened():
        pytest.skip("o OpenCV daqui não grava mp4")
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    for k in range(seconds * fps):
        s = k // fps
        cell = 6 + 3 * s
        board = ((xx // cell + yy // cell) % 2).astype(np.uint8)
        img = np.ascontiguousarray(np.stack([board * (80 + 20 * s), board * 200, (1 - board) * (60 + 25 * s)], axis=-1).astype(np.uint8))
        cv2.rectangle(img, (10 + 30 * s, 20), (60 + 30 * s, 90), (255, 255, 255), -1)
        if k % fps < fps // 2:
            img = cv2.GaussianBlur(img, (0, 0), 6)
        writer.write(img)
    writer.release()
    return path


@pytest.fixture(scope="module")
def video_file(tmp_path_factory):
    return make_video(tmp_path_factory.mktemp("video") / "casa.mp4")


def _check_keyframes(frames: list[dict], out: Path, *, count: int) -> None:
    assert len(frames) == count and [f["i"] for f in frames] == list(range(count))
    times = [f["t"] for f in frames]
    assert times == sorted(times) and len(set(times)) == len(times)
    assert all(abs(t % 1.0 - 0.5) < 0.01 for t in times), times  # de cada segundo, o quadro nítido (o borrado perde)
    assert all((out / f["file"]).is_file() and (f["w"], f["h"]) == (320, 240) and f["sharp"] > 0 for f in frames)
    assert load_frames(out) == frames


def test_probe_and_select_keyframes(video_file, tmp_path):
    info = probe(video_file)
    assert (info.width, info.height) == (320, 240) and info.duration == pytest.approx(8.0, abs=0.3) and info.size == video_file.stat().st_size
    seen: list[float] = []
    frames = select_keyframes(video_file, tmp_path / "frames", info, max_frames=50, progress=lambda f, n: seen.append(f))
    _check_keyframes(frames, tmp_path / "frames", count=8)
    assert seen and all(0.0 <= f <= 1.0 for f in seen)
    few = select_keyframes(video_file, tmp_path / "poucos", info, max_frames=3)
    assert 1 <= len(few) <= 3 and not (tmp_path / "poucos" / "00004.jpg").exists()
    short = videomod.VideoInfo(**{**info.to_dict(), "duration": 4.0})  # o ffprobe errou para menos: o vídeo tem 8 s
    assert 1 <= len(select_keyframes(video_file, tmp_path / "curto", short, max_frames=4)) <= 4  # o teto vale mesmo assim
    stop = threading.Event()
    stop.set()
    with pytest.raises(Cancelled):
        select_keyframes(video_file, tmp_path / "parado", info, cancel=stop)


def test_video_without_ffmpeg_uses_opencv(video_file, tmp_path, monkeypatch):
    monkeypatch.setattr(videomod, "ffmpeg_path", lambda: None)
    monkeypatch.setattr(videomod, "ffprobe_path", lambda: None)
    info = probe(video_file)
    assert (info.width, info.height, info.has_audio) == (320, 240, True)  # sem o ffprobe não dá para saber do áudio: tenta
    assert info.duration == pytest.approx(8.0, abs=0.2)
    frames = select_keyframes(video_file, tmp_path / "frames", info, max_frames=50)
    _check_keyframes(frames, tmp_path / "frames", count=8)
    assert videomod.can_read_video() is None
    monkeypatch.setattr(videomod, "_cv2", lambda: None)
    assert "ffmpeg" in videomod.can_read_video()  # nem OpenCV nem ffmpeg: o painel diz o que instalar
    with pytest.raises(VideoError):
        probe(video_file)


def test_probe_rejects_empty_and_broken_files(tmp_path):
    pytest.importorskip("cv2")
    empty = tmp_path / "vazio.mp4"
    empty.write_bytes(b"")
    with pytest.raises(VideoError, match="vazio"):
        probe(empty)
    broken = tmp_path / "quebrado.mp4"
    broken.write_bytes(b"isto nao e um video " * 200)
    with pytest.raises(VideoError):
        probe(broken)


def test_extract_audio_of_a_silent_video_is_none(video_file, tmp_path):
    if videomod.ffmpeg_path() is None:
        pytest.skip("sem ffmpeg")
    assert videomod.extract_audio(video_file, tmp_path / "narracao.m4a") is None and not (tmp_path / "narracao.m4a").exists()


def test_pick_frames_spreads_and_prefers_sharp():
    frames = [{"i": k, "t": float(k), "sharp": float((k * 37) % 11)} for k in range(30)]
    got = pick_frames(frames, [[5, 14]], 3)
    assert len(got) == 3 and [f["t"] for f in got] == sorted(f["t"] for f in got) and all(5 <= f["t"] <= 14 for f in got)
    chunks = [frames[5:8], frames[8:11], frames[11:15]]
    assert got == [max(c, key=lambda f: f["sharp"]) for c in chunks]
    assert pick_frames(frames, [[5, 7], [20, 21]], 10) == [frames[k] for k in (5, 6, 7, 20, 21)]
    assert pick_frames(frames, [], 5) == [] and pick_frames([], [[0, 9]], 5) == []


def test_jpeg_b64_shrinks_for_the_model(tmp_path):
    cv2 = pytest.importorskip("cv2")
    write_jpeg(tmp_path / "grande.jpg", size=(1600, 800))
    data = base64.b64decode(jpeg_b64(tmp_path / "grande.jpg", max_side=512))
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[:2] == (256, 512)
    (tmp_path / "ruim.jpg").write_bytes(b"nada")
    with pytest.raises(VideoError, match="ilegível"):
        jpeg_b64(tmp_path / "ruim.jpg")


def test_contact_sheets_number_every_frame(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    frames = make_frames(tmp_path / "frames", 14)
    sheets = contact_sheets(tmp_path / "frames", frames)
    assert [len(chunk) for _b64, chunk in sheets] == [12, 2] and sheets[0][1][0] is frames[0]
    for b64, _chunk in sheets:
        img = Image.open(io.BytesIO(base64.b64decode(b64)))
        assert img.format == "JPEG" and img.size[0] > 1000
    assert contact_sheets(tmp_path / "frames", []) == []


@pytest.mark.parametrize("t, text", [(0, "0:00"), (5.4, "0:05"), (65, "1:05"), (59.6, "1:00"), (-3, "0:00"), (3600, "60:00")])
def test_fmt_time(t, text):
    assert fmt_time(t) == text


# =============================================================================== a narração
def test_stt_plan_for_each_mode(settings, monkeypatch):
    from brain.map3d import transcribe as stt

    def setup(mode: str, *, key: bool, ffmpeg: bool, local: bool, cloud_ok: bool = True) -> tuple[list[str], str]:
        settings.map3d_stt = mode
        settings.openai_api_key = "sk-teste" if key else None
        monkeypatch.setattr(stt, "ffmpeg_path", lambda: "/usr/bin/ffmpeg" if ffmpeg else None)
        monkeypatch.setattr(stt, "local_available", lambda: local)
        return stt_plan(settings, cloud_ok=cloud_ok)

    assert setup("auto", key=True, ffmpeg=True, local=True) == (["openai", "local"], "narração por whisper-1 (OpenAI)")
    assert setup("auto", key=False, ffmpeg=True, local=True) == (["local"], "narração por faster-whisper (neste notebook)")
    engines, why = setup("auto", key=True, ffmpeg=False, local=False)  # a chave sem o ffmpeg não basta: o áudio sai do vídeo por ele
    assert engines == [] and "OPENAI_API_KEY e do ffmpeg" in why and "faster-whisper" in why
    assert setup("openai", key=True, ffmpeg=True, local=True) == (["openai"], "narração por whisper-1 (OpenAI)")
    engines, why = setup("openai", key=False, ffmpeg=True, local=True)
    assert engines == [] and "OPENAI_API_KEY" in why and "faster-whisper" not in why
    assert setup("local", key=True, ffmpeg=True, local=True)[0] == ["local"]
    engines, why = setup("local", key=True, ffmpeg=True, local=False)
    assert engines == [] and "faster-whisper" in why and "OPENAI" not in why
    engines, why = setup("off", key=True, ffmpeg=True, local=True)
    assert engines == [] and "ROBO_MAP3D_STT=off" in why
    # perfil de privacidade "só local": o áudio não sai do notebook, nem com a chave
    assert setup("auto", key=True, ffmpeg=True, local=True, cloud_ok=False)[0] == ["local"]
    engines, why = setup("openai", key=True, ffmpeg=True, local=True, cloud_ok=False)
    assert engines == [] and "só local" in why


def test_transcript_text_and_segments_from():
    segs = segments_from([{"t0": 1.2, "t1": 4.0, "text": " aqui   é a garagem "}, {"t0": 60, "t1": 65, "text": "agora a cozinha"}, {"text": ""}, "lixo", None,
                          {"t1": 70, "text": "fim"}])
    assert [s.to_dict() for s in segs] == [{"t0": 1.2, "t1": 4.0, "text": "aqui é a garagem"}, {"t0": 60.0, "t1": 65.0, "text": "agora a cozinha"},
                                           {"t0": 0.0, "t1": 70.0, "text": "fim"}]
    assert transcript_text(segs[:2]) == "[0:01–0:04] aqui é a garagem\n[1:00–1:05] agora a cozinha"
    assert transcript_text(segs[:2], [[50, 58]]) == "[1:00–1:05] agora a cozinha"  # 3 s de folga em volta do trecho
    assert transcript_text(segs[:2], [[30, 40]]) == "" and transcript_text([]) == "" and segments_from(None) == []


def _raises(exc: BaseException):
    def engine(*_args, **_kw):
        raise exc

    return engine


def test_transcribe_falls_back_to_the_next_engine_and_never_touches_the_network(settings, monkeypatch, tmp_path):
    from brain.map3d import transcribe as stt

    said: list[str] = []
    monkeypatch.setattr(stt, "stt_plan", lambda s, **kw: (["openai", "local"], "x"))
    monkeypatch.setattr(stt, "_openai", _raises(RuntimeError("caiu a rede")))
    monkeypatch.setattr(stt, "_local", lambda *a: [Segment(0.0, 2.0, "aqui é a sala")])
    segs, engine = transcribe(tmp_path / "v.mp4", tmp_path, settings, log=said.append)
    assert engine == "local" and segs[0].text == "aqui é a sala" and said == ["a transcrição (openai) falhou: RuntimeError: caiu a rede"]
    monkeypatch.setattr(stt, "_local", _raises(OSError("sem modelo")))
    assert transcribe(tmp_path / "v.mp4", tmp_path, settings, log=said.append) == ([], "")
    monkeypatch.setattr(stt, "_openai", _raises(Cancelled("análise cancelada")))
    with pytest.raises(Cancelled):  # cancelar não é falha do motor: para tudo
        transcribe(tmp_path / "v.mp4", tmp_path, settings)
    monkeypatch.setattr(stt, "stt_plan", lambda s, **kw: ([], "narração desligada"))
    said.clear()
    assert transcribe(tmp_path / "v.mp4", tmp_path, settings, log=said.append) == ([], "") and said == ["narração desligada"]


def _silences(duration: float, quiet: list[tuple[float, float]]) -> str:
    """O stderr do ffmpeg com o silencedetect: a duração do áudio e os silêncios achados."""
    lines = [f"  Duration: 00:00:{duration:05.2f}, start: 0.000000, bitrate: 40 kb/s"]
    for a, b in quiet:
        lines += [f"[silencedetect @ 0x600] silence_start: {a}", f"[silencedetect @ 0x600] silence_end: {b} | silence_duration: {b - a:.3f}"]
    return "\n".join(lines)


def test_speech_spans_cut_the_narration_at_its_silences(monkeypatch, tmp_path):
    """Os trechos com voz que vão, um por pedido, à transcrição: frases cortadas por pausa curta se juntam, cada trecho ganha uma
    folga. O silêncio é medido na banda da voz, e a escada de limiares SOBE do mais sensível (-50 dB): no primeiro limiar que não
    dá "voz" em quase tudo, aqueles são os trechos — a fala baixa não vira silêncio; com ruído de fundo, o limiar sobe até
    passar dele. Nada nem no mais sensível = [] (sem voz); ruído em todos, ou a voz sumindo dentro do ruído, ou o ffmpeg
    falhando (ou faltando) = None — o áudio vai inteiro."""
    from brain.map3d import transcribe as stt

    heard: dict[float, str] = {}
    asked: list[float] = []

    def ffmpeg(args, cancel):
        line = " ".join(args)
        assert "highpass=f=200,lowpass=f=3500,silencedetect" in line  # na banda da voz: o ronco e o vento ficam de fora
        asked.append(float(re.search(r"noise=(-?[\d.]+)dB", line).group(1)))
        return 0, heard.get(asked[-1], _silences(30.0, [(0.0, 30.0)]))  # limiar sem resposta combinada: silêncio

    monkeypatch.setattr(stt, "ffmpeg_path", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(stt, "_ffmpeg", ffmpeg)

    def spans() -> list[tuple[float, float]]:
        asked.clear()
        return [(round(a, 6), round(b, 6)) for a, b in stt.speech_spans(tmp_path / "a.m4a")]

    assert stt.NOISE_DB == (-50.0, -45.0, -40.0, -35.0, -30.0, -25.0, -20.0, -15.0)
    # fala 0–2,5 s; pausa; fala 6–6,8 e 7,7–12 (pausa de 0,9 s: a mesma frase); o resto em silêncio — já no mais sensível
    heard[-50.0] = _silences(30.0, [(2.5, 6.0), (6.8, 7.7), (12.0, 30.0)])
    assert spans() == [(0.0, 2.8), (5.7, 12.3)] and asked == [-50.0]
    heard.clear()  # ruído de fundo: até -40 dB quase tudo parece voz; em -35 aparecem as pausas
    for noise in (-50.0, -45.0, -40.0):
        heard[noise] = _silences(30.0, [(29.0, 30.0)])
    heard[-35.0] = _silences(30.0, [(4.0, 30.0)])
    assert spans() == [(0.0, 4.3)] and asked == [-50.0, -45.0, -40.0, -35.0]
    heard.clear()  # só silêncio já no limiar mais sensível: não há o que transcrever (nem pagar)
    assert stt.speech_spans(tmp_path / "a.m4a") == []
    heard.clear()  # ruído que passa de todos os limiares: não dá para separar
    for noise in stt.NOISE_DB:
        heard[noise] = _silences(30.0, [(29.5, 30.0)])
    assert stt.speech_spans(tmp_path / "a.m4a") is None
    heard.clear()  # a voz some dentro do ruído: depois de "voz em tudo", o limiar seguinte já não acha nada
    heard[-50.0] = heard[-45.0] = _silences(30.0, [(29.5, 30.0)])
    assert stt.speech_spans(tmp_path / "a.m4a") is None
    monkeypatch.setattr(stt, "_ffmpeg", lambda args, cancel: (1, "Invalid data found when processing input"))
    assert stt.speech_spans(tmp_path / "a.m4a") is None  # não deu para separar: o áudio vai inteiro, como antes
    monkeypatch.setattr(stt, "ffmpeg_path", lambda: None)
    assert stt.speech_spans(tmp_path / "a.m4a") is None


def test_joining_short_pauses_never_makes_a_piece_longer_than_max_span():
    """Pausas curtas não cortam a frase — mas juntar não passa de MAX_SPAN_S: quem fala sem parar por minutos vira alguns
    pedidos, não um só (e as folgas não fazem um pedaço invadir o outro)."""
    from brain.map3d import transcribe as stt

    spans = [(float(k), k + 0.8) for k in range(200)]  # 200 falas de 0,8 s com pausas de 0,2 s: para o corte, tudo "a mesma frase"
    shaped = stt._shape(spans, 200.0)
    assert len(shaped) == 3 and all(b - a <= stt.MAX_SPAN_S + 2 * stt.PAD_S + 1e-6 for a, b in shaped)
    assert all(shaped[k][1] <= shaped[k + 1][0] + 1e-9 for k in range(len(shaped) - 1)) and shaped[0][0] == 0.0 and shaped[-1][1] == 200.0


def test_whisper_segments_keep_real_speech_and_drop_hallucinations():
    """Fica o que tem palavra, no relógio do vídeo e dentro do pedaço; sai o que o próprio whisper descartaria (sem voz E texto
    improvável, ou repetitivo demais). Uma fala depois de um silêncio longo, com "sem voz" alto mas texto confiável, fica."""
    from brain.map3d import transcribe as stt

    def seg(text, start=0.0, end=1.0, nsp=0.0, lp=-0.2, cr=1.2):
        return SimpleNamespace(text=text, start=start, end=end, no_speech_prob=nsp, avg_logprob=lp, compression_ratio=cr)

    res = SimpleNamespace(text="", segments=[seg(" aqui   é a sala ", 0.2, 1.5), seg("...", 1.5, 2.0), seg("obrigado", 2.0, 3.0, nsp=0.9, lp=-1.5),
                                             seg("a a a a a a a a", 3.0, 4.0, cr=3.1), seg("depois do silêncio", 2.0, 9.0, nsp=0.9, lp=-0.3)])
    got = [(round(s.t0, 6), round(s.t1, 6), s.text) for s in stt._segments(res, 10.0, 18.0)]
    assert got == [(10.2, 11.5, "aqui é a sala"), (12.0, 18.0, "depois do silêncio")]
    whole = SimpleNamespace(segments=None, text=" tudo   junto ", duration=4.0)  # modelo que não devolve trechos: o pedaço inteiro
    assert [(s.t0, s.t1, s.text) for s in stt._segments(whole, 3.0, None)] == [(3.0, 7.0, "tudo junto")]
    assert stt._segments(SimpleNamespace(segments=[], text=" ... "), 0.0, 5.0) == []


# =============================================================================== o modelo de visão
@pytest.mark.parametrize("text, data", [
    ('{"a": 1}', {"a": 1}), ('```json\n{"a": [1, 2]}\n```', {"a": [1, 2]}), ('```\n{"a": 1}\n```\nObs: {nada}', {"a": 1}),
    ('Aqui está o croqui: {"nome": "Sala", "largura": 4} — espero ter ajudado', {"nome": "Sala", "largura": 4}),
    ('{"a": [1, 2,], "b": {"c": 3,},}', {"a": [1, 2], "b": {"c": 3}}), ("[1, 2]", None), ("lixo", None), ("", None), (None, None), ("{quebrado", None),
])
def test_parse_json_is_tolerant(text, data):
    assert parse_json(text) == data


def _no_keys(settings, monkeypatch) -> None:
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):  # a máquina pode ter a chave no ambiente: aqui nunca vale
        monkeypatch.delenv(var, raising=False)
    settings.openai_api_key = settings.anthropic_api_key = settings.map3d_model = settings.map3d_base_url = settings.cloud_base_url = None


def test_vision_status_for_each_provider_and_key(settings, monkeypatch):
    _no_keys(settings, monkeypatch)
    settings.map3d_provider = "auto"
    st = vision_status(settings)
    assert (st["available"], st["provider"], st["model"]) == (False, "openai", "gpt-6.2-astra") and "ANTHROPIC_API_KEY" in st["reason"]
    settings.openai_api_key = "sk-teste"
    assert vision_status(settings) == {"available": True, "provider": "openai", "model": "gpt-6.2-astra", "reason": ""}
    settings.anthropic_api_key = "sk-ant-teste"  # com as duas chaves, o automático prefere a Anthropic
    assert vision_status(settings) == {"available": True, "provider": "anthropic", "model": "claude-fable-5-2", "reason": ""}
    settings.anthropic_api_key = None
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-do-ambiente")
    assert vision_status(settings)["provider"] == "anthropic"
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    settings.map3d_provider, settings.map3d_model = "anthropic", "claude-opus-5-5"
    st = vision_status(settings)
    assert (st["available"], st["provider"], st["model"]) == (False, "anthropic", "claude-opus-5-5") and "ANTHROPIC_API_KEY" in st["reason"]
    settings.map3d_provider, settings.openai_api_key = "openai", None
    assert vision_status(settings)["available"] is False
    settings.map3d_provider = "gemini"
    st = vision_status(settings)
    assert st["available"] is False and "ROBO_MAP3D_PROVIDER desconhecido: gemini" in st["reason"]


def test_vision_status_without_the_anthropic_package(settings, monkeypatch):
    """Sem o pacote `anthropic`, o painel ainda tem de saber o que falta (antes, o import quebrava a tela inteira)."""
    _no_keys(settings, monkeypatch)
    monkeypatch.setitem(sys.modules, "anthropic", None)  # `import anthropic` passa a dar ImportError
    monkeypatch.delitem(sys.modules, "brain.map3d.vision_anthropic", raising=False)
    settings.map3d_provider = "anthropic"
    st = vision_status(settings)
    assert (st["available"], st["provider"], st["model"]) == (False, "anthropic", "claude-fable-5-2") and "pacote anthropic" in st["reason"]
    settings.map3d_provider, settings.openai_api_key = "auto", "sk-teste"
    assert vision_status(settings)["provider"] == "openai"  # o automático cai para a OpenAI


def test_build_vision_picks_the_provider(settings, monkeypatch):
    _no_keys(settings, monkeypatch)
    settings.map3d_provider = "auto"
    with pytest.raises(VisionError, match="OPENAI_API_KEY"):
        build_vision(settings)
    settings.openai_api_key, settings.cloud_base_url, settings.map3d_effort, settings.map3d_timeout_s = "sk-teste", "http://compat.local/v1", "medium", 120.0
    v = build_vision(settings)
    assert (v.provider, v.name, v.effort, v.timeout_s, v.base_url, v._client) == ("openai", "gpt-6.2-astra", "medium", 120.0, "http://compat.local/v1", None)
    settings.map3d_base_url = "http://visao.local/v1"
    assert build_vision(settings).base_url == "http://visao.local/v1"
    pytest.importorskip("anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-teste")  # o cliente da Anthropic nasce sem falar com ninguém
    settings.map3d_model = "claude-sonnet-5-5"
    v = build_vision(settings)
    assert (v.provider, v.name, v.effort, v.timeout_s) == ("anthropic", "claude-sonnet-5-5", "medium", 120.0)


def test_fake_vision_follows_the_script():
    v = FakeVision(script=[{"a": 1}, "```json\n{\"b\": 2}\n```", lambda system, parts: {"eco": parts[0]["text"]}, VisionError("recusou")])
    assert v.ask("s", [text_part("oi")]).data == {"a": 1} and v.ask("s", []).data == {"b": 2}
    assert v.ask("s", [text_part("eco")], effort="low").data == {"eco": "eco"} and v.calls[2]["effort"] == "low"
    with pytest.raises(VisionError):
        v.ask("s", [])
    reply = v.ask("s", [])  # roteiro acabou: objeto vazio
    assert (reply.data, reply.input_tokens, reply.output_tokens, reply.model, v.name, v.provider) == ({}, 1000, 500, "fake-visao", "fake-visao", "fake")
    stop = threading.Event()
    stop.set()
    with pytest.raises(Cancelled):
        v.ask("s", [], cancel=stop)
    assert len(v.calls) == 6


def test_run_cancellable_returns_cancels_and_times_out():
    assert run_cancellable(lambda: "pronto", None, 5) == "pronto"
    with pytest.raises(KeyError):
        run_cancellable(lambda: {}["x"], None, 5)
    release = threading.Event()
    stop = threading.Event()
    threading.Timer(0.05, stop.set).start()
    try:
        with pytest.raises(Cancelled):
            run_cancellable(lambda: release.wait(10), stop, 30)
        with pytest.raises(VisionError, match="não respondeu em"):
            run_cancellable(lambda: release.wait(10), None, 0.3)
    finally:
        release.set()  # solta as threads presas (a suíte conta threads)


class ApiFail(Exception):
    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status_code = status


class FakeOpenAI:
    """O cliente da OpenAI de mentira: guarda os pedidos; `responses=False` é o SDK/servidor sem a Responses API."""

    def __init__(self, *, text: str = '{"largura": 4}', responses: bool = True, error: Exception | None = None, chat_error: Exception | None = None,
                 status: str = "completed") -> None:
        self.requests: list[tuple[str, dict]] = []
        self.text, self.error, self.chat_error, self.status = text, error, chat_error, status
        if responses:
            self.responses = SimpleNamespace(create=self._responses)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._chat))

    def _responses(self, **kw):
        self.requests.append(("responses", kw))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(output_text=self.text, status=self.status, incomplete_details=SimpleNamespace(reason="max_output_tokens"),
                               usage=SimpleNamespace(input_tokens=120, output_tokens=45), model="gpt-6.2-astra-2026-10")

    def _chat(self, **kw):
        self.requests.append(("chat", kw))
        if self.chat_error is not None:
            raise self.chat_error
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.text))], usage=SimpleNamespace(prompt_tokens=70, completion_tokens=30),
                               model="modelo-compativel")


def _openai(client: FakeOpenAI, **kw):
    from brain.map3d.vision_openai import OpenAIVision

    v = OpenAIVision(api_key="sk-teste", timeout_s=5.0, **kw)
    v._client = client
    return v


def test_openai_vision_request_shape():
    client = FakeOpenAI(text='```json\n{"nome": "Sala", "largura": 4}\n```')
    v = _openai(client, model="gpt-6.2-astra", effort="high")
    reply = v.ask("SISTEMA", [text_part("Descreva em JSON."), image_part("QUJD")], max_tokens=1234, effort="low")
    assert reply.data == {"nome": "Sala", "largura": 4} and (reply.input_tokens, reply.output_tokens, reply.model) == (120, 45, "gpt-6.2-astra-2026-10")
    [(api, kw)] = client.requests
    assert api == "responses" and kw["model"] == "gpt-6.2-astra" and kw["instructions"] == "SISTEMA" and kw["store"] is False
    assert kw["input"] == [{"role": "user", "content": [{"type": "input_text", "text": "Descreva em JSON."},
                                                        {"type": "input_image", "image_url": "data:image/jpeg;base64,QUJD", "detail": "high"}]}]
    assert kw["text"] == {"format": {"type": "json_object"}} and kw["max_output_tokens"] == 1234 and kw["reasoning"] == {"effort": "low"}
    # sem a palavra "json" numa mensagem de entrada a API recusa o json_object: ela é acrescentada
    v.ask("SISTEMA (responda em JSON)", [text_part("Descreva o cômodo.")], effort="none")
    kw = client.requests[-1][1]
    assert kw["input"][0]["content"][-1] == {"type": "input_text", "text": "Responda em JSON."} and "reasoning" not in kw


def test_openai_vision_falls_back_to_chat_completions():
    client = FakeOpenAI(responses=False, text='{"comodos": []}')
    v = _openai(client, effort="high")
    reply = v.ask("SISTEMA", [text_part("roteiro em JSON"), image_part("QUJD", mime="image/png")], max_tokens=99)
    assert reply.data == {"comodos": []} and (reply.input_tokens, reply.output_tokens) == (70, 30) and v._use_chat
    [(api, kw)] = client.requests
    assert api == "chat" and kw["messages"][0] == {"role": "system", "content": "SISTEMA"} and kw["max_completion_tokens"] == 99
    assert kw["messages"][1]["content"] == [{"type": "text", "text": "roteiro em JSON"},
                                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD", "detail": "high"}}]
    assert kw["response_format"] == {"type": "json_object"} and kw["reasoning_effort"] == "high"
    v.ask("SISTEMA", [text_part("de novo, em JSON")])
    assert [api for api, _kw in client.requests] == ["chat", "chat"]  # a segunda vai direto
    compat = FakeOpenAI(error=ApiFail("Not Found", 404))  # servidor compatível sem /responses: 404 sem falar de modelo
    v = _openai(compat)
    assert v.ask("S", [text_part("json")]).data == {"largura": 4} and [api for api, _kw in compat.requests] == ["responses", "chat"]


@pytest.mark.parametrize("error, message", [
    (ApiFail("Incorrect API key", 401), "a OpenAI recusou a chave (401)"), (ApiFail("Rate limit reached", 429), "limite ou crédito da OpenAI (429)"),
    (ApiFail("model_not_found: the model does not exist", 404), "não existe na sua conta da OpenAI"),
    (ApiFail("Request too large", 413), "grande demais para a OpenAI"), (ApiFail("Internal error", 500), "ApiFail: Internal error"),
])
def test_openai_vision_explains_errors(error, message):
    with pytest.raises(VisionError, match=re.escape(message)):
        _openai(FakeOpenAI(error=error, chat_error=error)).ask("S", [text_part("json")])


def test_openai_vision_incomplete_answer_and_missing_key():
    with pytest.raises(VisionError, match="parou antes de responder"):
        _openai(FakeOpenAI(text="  ", status="incomplete")).ask("S", [text_part("json")])
    # cortada no teto de saída com meio JSON: o aviso diz o porquê (antes, só "não devolveu o JSON esperado" no analista)
    with pytest.raises(VisionError, match=re.escape("parou antes de responder (max_output_tokens)")):
        _openai(FakeOpenAI(text='{"comodos": [{"id": "sala"', status="incomplete")).ask("S", [text_part("json")])
    assert _openai(FakeOpenAI(text='{"comodos": []}', status="incomplete")).ask("S", [text_part("json")]).data == {"comodos": []}
    from brain.map3d.vision_openai import OpenAIVision

    with pytest.raises(VisionError, match="sem OPENAI_API_KEY"):
        OpenAIVision(api_key=None).ask("S", [text_part("json")])


class FakeAnthropic:
    """O cliente da Anthropic de mentira: `beta.messages.stream(...)` como gerenciador de contexto com `get_final_message()`."""

    def __init__(self, message=None, error: Exception | None = None) -> None:
        self.requests: list[dict] = []
        self.message, self.error = message, error
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append(kw)
        if self.error is not None:
            raise self.error
        message = self.message

        class Stream:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def get_final_message(self):
                return message

        return Stream()


def _message(text: str = '{"largura": 3.5}', stop_reason: str = "end_turn", details=None, model: str = "claude-fable-5-2"):
    return SimpleNamespace(stop_reason=stop_reason, stop_details=details, model=model, usage=SimpleNamespace(input_tokens=1200, output_tokens=340),
                           content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)])


def _anthropic(client: FakeAnthropic, model: str = "claude-fable-5-2"):
    pytest.importorskip("anthropic")
    from brain.map3d.vision_anthropic import AnthropicVision

    v = AnthropicVision(api_key="sk-ant-teste", model=model, effort="high", timeout_s=5.0)
    v._client = client
    return v


def test_anthropic_vision_request_shape_with_server_fallback():
    client = FakeAnthropic(_message('```json\n{"largura": 3.5}\n```'))
    vision = _anthropic(client)
    from brain.map3d.vision_anthropic import FALLBACK_BETA

    reply = vision.ask("SISTEMA", [text_part("Descreva em JSON."), image_part("QUJD")], max_tokens=48000, effort="max")
    assert reply.data == {"largura": 3.5} and (reply.input_tokens, reply.output_tokens, reply.model) == (1200, 340, "claude-fable-5-2")
    [kw] = client.requests
    assert kw["model"] == "claude-fable-5-2" and kw["max_tokens"] == 48000 and kw["system"] == "SISTEMA" and kw["output_config"] == {"effort": "max"}
    assert kw["messages"] == [{"role": "user", "content": [{"type": "text", "text": "Descreva em JSON."},
                                                           {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}}]}]
    assert kw["betas"] == [FALLBACK_BETA] and kw["fallbacks"] == "default" and "thinking" not in kw  # o Fable pensa sempre
    other = FakeAnthropic(_message())
    _anthropic(other, model="claude-haiku-5-5").ask("S", [text_part("json")])
    assert "betas" not in other.requests[0] and "fallbacks" not in other.requests[0] and other.requests[0]["output_config"] == {"effort": "high"}


def test_anthropic_vision_refusal_and_cut_answers():
    refused = _message("", stop_reason="refusal", details=SimpleNamespace(category="cyber", explanation="pedido parecido com reconhecimento de alvo"))
    with pytest.raises(VisionError, match="recusou analisar o vídeo \\(pedido parecido"):
        _anthropic(FakeAnthropic(refused)).ask("S", [text_part("json")])
    with pytest.raises(VisionError, match="cortada no meio"):
        _anthropic(FakeAnthropic(_message('{"comodos": [{"id": "sala"', stop_reason="max_tokens"))).ask("S", [text_part("json")])
    whole = _anthropic(FakeAnthropic(_message('{"comodos": []}', stop_reason="max_tokens"))).ask("S", [text_part("json")])
    assert whole.data == {"comodos": []}  # chegou ao teto mas o JSON fechou: vale


def test_anthropic_vision_explains_api_errors():
    anthropic = pytest.importorskip("anthropic")
    httpx2 = pytest.importorskip("httpx2")  # o SDK 1.x+ usa o httpx2 nas exceções
    request = httpx2.Request("POST", "https://api.anthropic.invalid/v1/messages")

    def status(cls, code: int, msg: str):
        return cls(msg, response=httpx2.Response(code, request=request), body=None)

    cases = [(status(anthropic.AuthenticationError, 401, "invalid x-api-key"), "recusou a chave (401)"),
             (status(anthropic.RateLimitError, 429, "slow down"), "limite de uso da Anthropic (429): slow down"),
             (status(anthropic.NotFoundError, 404, "model: nope"), "não existe na Anthropic"),
             (status(anthropic.BadRequestError, 400, "image too big"), "não aceitou o pedido: image too big"),
             (status(anthropic.InternalServerError, 500, "overloaded"), "erro da Anthropic (500): overloaded"),
             (anthropic.APIConnectionError(request=request), "sem conexão com a Anthropic")]
    for error, message in cases:
        with pytest.raises(VisionError, match=re.escape(message)):
            _anthropic(FakeAnthropic(error=error)).ask("S", [text_part("json")])


def test_anthropic_vision_dropped_stream_is_a_vision_error(settings, tmp_path):
    """A conexão caiu no meio do streaming: o SDK repassa o erro do httpx2 cru. Tem de virar VisionError — é o que o analista sabe
    tratar (tenta de novo e, na segunda falha, o cômodo entra vazio); antes a análise inteira parava. Cancelar continua cancelando."""
    pytest.importorskip("anthropic")
    httpx2 = pytest.importorskip("httpx2")
    request = httpx2.Request("POST", "https://api.anthropic.invalid/v1/messages")
    for error in (httpx2.RemoteProtocolError("peer closed connection without sending complete message body", request=request),
                  httpx2.ReadTimeout("timed out", request=request), KeyError("content")):
        with pytest.raises(VisionError, match="não chegou inteira"):
            _anthropic(FakeAnthropic(error=error)).ask("S", [text_part("json")])
    release, stop = threading.Event(), threading.Event()

    class Hanging(FakeAnthropic):
        def _stream(self, **kw):
            release.wait(10)
            return super()._stream(**kw)

    threading.Timer(0.05, stop.set).start()
    try:
        with pytest.raises(Cancelled):
            _anthropic(Hanging(_message())).ask("S", [text_part("json")], cancel=stop)
    finally:
        release.set()
    # no analista: a segunda chance e, falhando de novo, o cômodo vazio com aviso
    dropped = _anthropic(FakeAnthropic(error=httpx2.RemoteProtocolError("caiu", request=request)))
    analyst = HouseAnalyst(dropped, settings, tmp_path / "frames", make_frames(tmp_path / "frames", 4), [], duration=8.0)
    room = {"id": "sala", "nome": "Sala", "trechos": [[0.0, 8.0]], "entrada": {"de": "rua"}}
    sketches, warnings = analyst.rooms({"comodos": [room], "percurso": ["sala"]})
    assert len(dropped._client.requests) == 2 and sketches[0]["confianca"] == 0.1 and warnings and warnings[0].startswith("Sala: o modelo não conseguiu")


# =============================================================================== o analista
SEGMENTS = [Segment(0.5, 3.0, "começando pela garagem"), Segment(11.0, 13.0, "aqui é a sala, com o sofá cinza"), Segment(20.5, 21.5, "e o banheiro da suíte")]


def make_analyst(settings, tmp_path: Path, script: list, *, n_frames: int = 12):
    frames = make_frames(tmp_path / "frames", n_frames)  # 0, 2, 4 … 22 s
    vision = FakeVision(script=list(script))
    logs: list[str] = []
    usage: list[tuple[int, int]] = []
    analyst = HouseAnalyst(vision, settings, tmp_path / "frames", frames, SEGMENTS, duration=22.0, notes="tem um gato chamado Thor",
                           log=logs.append, on_usage=lambda i, o: usage.append((i, o)))
    return analyst, vision, logs, usage


def _labelled_images(parts: list[dict]) -> list[str]:
    """Os rótulos que vêm logo antes de cada imagem (toda imagem tem de ter um)."""
    labels = []
    for k, p in enumerate(parts):
        if p["type"] == "image":
            assert k > 0 and parts[k - 1]["type"] == "text", "imagem sem rótulo"
            labels.append(parts[k - 1]["text"])
    return labels


def test_outline_request_and_cleanup(settings, tmp_path):
    messy = {"nome": "Casa do Leo", "resumo": "Casa térrea.", "pavimentos": "terreo",
             "comodos": [{"id": "garagem", "nome": "Garagem", "trechos": [[-3, 4]], "entrada": {"de": "rua"}},
                         {"id": "sala", "nome": "Sala", "trechos": [[4, 12], [30, 40], ["a", 2], 7], "entrada": {"de": "garagem"}, "vizinhos": ["garagem", 3]},
                         {"id": "sala", "nome": "Sala de jantar", "trechos": 15, "entrada": {"de": "sala"}},
                         "lixo", {"nome": "Quarto do Theo", "tipo": "quarto", "trechos": [[12, 22]], "entrada": {"de": "sala"}, "vizinhos": "sala"}],
             "percurso": ["garagem", "sala", "sala_2", 5, "quarto_do_theo"]}
    analyst, vision, logs, usage = make_analyst(settings, tmp_path, [{"nome": "sem roteiro"}, messy])
    outline = analyst.outline()
    assert len(vision.calls) == 2 and "tentando de novo" in logs[0] and usage == [(1000, 500), (1000, 500)]  # sem "comodos": pergunta de novo
    rooms = outline["comodos"]
    assert [r["id"] for r in rooms] == ["garagem", "sala", "sala_2", "quarto_do_theo"]
    assert [r["trechos"] for r in rooms] == [[[0.0, 4.0]], [[4.0, 12.0]], [], [[12.0, 22.0]]]  # fora do vídeo e lixo saem
    assert rooms[2]["entrada"]["de"] == "sala" and rooms[1]["vizinhos"] == ["garagem"] and rooms[3]["vizinhos"] == []
    assert outline["pavimentos"] == [{"id": "terreo", "nome": "Térreo"}] and outline["percurso"] == ["garagem", "sala", "sala_2", "quarto_do_theo"]
    assert outline["nome"] == "Casa do Leo"
    call = vision.calls[-1]
    assert call["system"] == OUTLINE_SYSTEM and call["effort"] == settings.map3d_effort
    head = call["parts"][0]["text"]
    assert "Duração do vídeo: 0:22 (22 s). Quadros guardados: 12." in head and "tem um gato chamado Thor" in head
    assert "[0:11–0:13] aqui é a sala, com o sofá cinza" in head and call["parts"][-1] == text_part("Monte o roteiro em JSON.")
    labels = _labelled_images(call["parts"])
    assert labels and all(lab.startswith(("Folha ", "Quadro #")) for lab in labels)


def test_outline_reads_times_written_as_minutes_and_seconds(settings, tmp_path):
    """Nas folhas de contato os tempos aparecem como "1:23": um roteiro que volta assim ainda dá a cada cômodo os quadros dele.
    Antes os trechos eram descartados e todo cômodo era descrito pelos mesmos quadros do vídeo inteiro."""
    messy = {"comodos": [{"id": "sala", "nome": "Sala", "trechos": [["0:04", "0:12"], ["0:15,5", 19]]},
                         {"id": "cozinha", "nome": "Cozinha", "trechos": [["0:20", "1:30"], ["1:x", "2:00"]]}]}
    analyst, _vision, _logs, _usage = make_analyst(settings, tmp_path, [messy])
    outline = analyst.outline()
    assert [r["trechos"] for r in outline["comodos"]] == [[[4.0, 12.0], [15.5, 19.0]], [[20.0, 22.0]]]  # o vídeo tem 22 s
    _before, inside = analyst.room_frames(outline["comodos"][0])
    assert [f["t"] for f in inside] == [4.0, 6.0, 8.0, 10.0, 12.0, 16.0, 18.0]


def test_outline_without_rooms_is_an_error(settings, tmp_path):
    analyst, vision, _logs, _usage = make_analyst(settings, tmp_path, [{"comodos": "nenhum"}])
    with pytest.raises(VisionError, match="nenhum ambiente"):
        analyst.outline()
    analyst, vision, _logs, _usage = make_analyst(settings, tmp_path, [VisionError("caiu"), VisionError("caiu de novo")])
    with pytest.raises(VisionError, match="caiu de novo"):
        analyst.outline()
    assert len(vision.calls) == 2  # uma segunda chance, não mais


def test_room_request_has_catalog_rules_the_right_speech_and_labelled_frames(settings, tmp_path):
    reply = {"nome": "Sala de estar", "largura": 4.2, "profundidade": 5, "moveis": [{"tipo": "sofa", "parede": "esquerda"}], "trechos": "do modelo"}
    analyst, vision, _logs, _usage = make_analyst(settings, tmp_path, [reply])
    outline = {"comodos": [{"id": "garagem", "nome": "Garagem", "tipo": "garagem", "trechos": [[0, 6]], "entrada": {"de": "rua"}},
                           {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "externo": False, "trechos": [[10, 16]],
                            "entrada": {"de": "garagem", "como": "porta"}, "vizinhos": ["garagem"], "obs": "a sala com o sofá"}],
               "percurso": ["garagem", "sala"]}
    sketch = analyst.room(outline, outline["comodos"][1], hint="o sofá é cinza")
    call = vision.calls[0]
    assert call["system"] == ROOM_SYSTEM and catalog_prompt() in call["system"] and FRAME_RULES in call["system"]
    head = call["parts"][0]["text"]
    assert "DESCREVA AGORA: `sala` — Sala. A câmera entrou nele vindo de `garagem`, por porta." in head
    assert "- garagem — Garagem — garagem" in head and "Percurso da câmera: garagem → sala" in head
    assert "Fala do dono neste trecho:\n[0:11–0:13] aqui é a sala, com o sofá cinza\n\n" in head
    assert "começando pela garagem" not in head and "banheiro da suíte" not in head  # só a fala do trecho (com 3 s de folga)
    assert "Atenção ao pedido do dono para este ambiente: o sofá é cinza" in head and "tem um gato chamado Thor" in head
    labels = _labelled_images(call["parts"])
    assert labels == ["Quadro #3 · 0:06 (antes de entrar)", "Quadro #4 · 0:08 (antes de entrar)", "Quadro #5 · 0:10", "Quadro #6 · 0:12",
                      "Quadro #7 · 0:14", "Quadro #8 · 0:16"]
    assert call["parts"][-1] == text_part("Descreva `sala` em JSON.")
    # o que o modelo disse + o que só o roteiro sabe
    assert sketch["id"] == "sala" and sketch["nome"] == "Sala de estar" and sketch["tipo"] == "sala" and sketch["trechos"] == [[10, 16]]
    assert sketch["quadros"] == [5, 6, 7, 8] and sketch["entrada"] == {"de": "garagem", "como": "porta"} and sketch["narracao"] == "a sala com o sofá"
    assert sketch["externo"] is False and sketch["pavimento"] == "terreo" and sketch["moveis"] == reply["moveis"]


def test_rooms_in_parallel_keep_the_outline_order_and_a_failing_room_enters_empty(settings, tmp_path):
    ids = ["garagem", "sala", "cozinha", "quarto", "banheiro"]
    asked: list[str] = []

    def answer(system, parts):
        rid = ROOM_ASK.search(parts[0]["text"]).group(1)
        asked.append(rid)
        if rid == "cozinha":
            raise VisionError("o modelo não respondeu")
        return {"largura": 3.0 + ids.index(rid), "profundidade": 3.0, "moveis": []}

    settings.map3d_parallel = 3
    analyst, _vision, _logs, _usage = make_analyst(settings, tmp_path, [answer] * 20)
    outline = {"comodos": [{"id": rid, "nome": rid.title(), "trechos": [[4.0 * k, 4.0 * k + 4.0]], "entrada": {"de": ids[k - 1] if k else "rua"}}
                           for k, rid in enumerate(ids)], "percurso": ids}
    seen: list[tuple[str, bool]] = []
    sketches, warnings = analyst.rooms(outline, done={"garagem": {"id": "garagem", "largura": 9.0}}, on_room=lambda r, s, ok: seen.append((r["id"], ok)))
    assert [s["id"] for s in sketches] == ids and sketches[0]["largura"] == 9.0  # o que já estava feito não é perguntado de novo
    assert sorted(asked) == ["banheiro", "cozinha", "cozinha", "quarto", "sala"]  # a cozinha teve a segunda chance
    empty = sketches[2]
    assert empty["moveis"] == [] and empty["confianca"] == 0.1 and empty["aberturas"][0]["leva_a"] == "sala"
    assert warnings == ["Cozinha: o modelo não conseguiu descrever este ambiente — ele entrou vazio; use “Reanalisar” ou monte no editor."]
    assert sorted(seen) == [("banheiro", True), ("cozinha", False), ("quarto", True), ("sala", True)]
    stop = threading.Event()
    stop.set()
    with pytest.raises(Cancelled):
        analyst.rooms(outline, cancel=stop)


def test_adjust_request(settings, tmp_path):
    analyst, vision, _logs, _usage = make_analyst(settings, tmp_path, [{"moveis": [], "obs": "tirei a mesa"}, {"nome": "x"}, {"nome": "y"}])
    current = {"id": "sala", "nome": "Sala", "moveis": [{"id": "mesa", "tipo": "mesa_jantar"}]}
    assert analyst.adjust(current, "tira a mesa", [2, 3, 99]) == {"moveis": [], "obs": "tirei a mesa"}
    call = vision.calls[0]
    assert call["system"] == ADJUST_SYSTEM and catalog_prompt() in call["system"]
    assert call["parts"][0]["text"] == "Croqui atual do cômodo:\n" + json.dumps(current, ensure_ascii=False)
    assert call["parts"][1] == text_part("Pedido do dono: tira a mesa") and call["parts"][-1] == text_part("Devolva o croqui corrigido em JSON.")
    assert _labelled_images(call["parts"]) == ["Quadro #2 · 0:04", "Quadro #3 · 0:06"]  # o quadro 99 não existe
    with pytest.raises(VisionError, match="não devolveu o JSON esperado"):  # sem "moveis" duas vezes
        analyst.adjust(current, "tira a mesa", [])


# =============================================================================== o serviço: casas, envio e análise
def test_service_analyzes_a_video_end_to_end(settings, tmp_path, fake_video):
    svc = make_service(settings, tmp_path)
    mid = upload(svc, tmp_path)["id"]
    job = svc.wait(30)
    assert job["status"] == "pronto" and job["error"] is None and job["progress"] == 1.0, job
    assert (job["kind"], job["map_id"], job["rooms_total"], job["rooms_done"]) == ("analise", mid, 11, 11)
    assert job["usage"] == {"input_tokens": 12000, "output_tokens": 6000, "model": "fake-visao", "cost": 0.084}
    assert [s["key"] for s in job["stages"]] == [k for k, _l, _w in STAGES] and all(s["state"] == "feito" for s in job["stages"])
    assert set(job) >= {"id", "status", "stage", "message", "started", "elapsed", "log", "room"} and job["log"][-1]["text"].startswith("planta pronta: 11 ambientes")
    # o modelo foi perguntado uma vez pelo roteiro e uma por cômodo; os quadros saíram uma vez só
    calls = svc.made[0].calls
    assert [c["system"] for c in calls].count(OUTLINE_SYSTEM) == 1 and [c["system"] for c in calls].count(ROOM_SYSTEM) == 11 and len(fake_video) == 1
    assert fake_video[0]["max_frames"] == settings.map3d_max_frames
    got = svc.get(mid)
    meta, plan = got["meta"], got["plan"]
    assert meta["status"] == "pronto" and meta["error"] is None and meta["name"] == "Casa do roteiro" and meta["frames"] == 12 and meta["has_plan"]
    assert meta["analysis"]["model"] == "fake-visao" and meta["analysis"]["input_tokens"] == 12000 and meta["analysis"]["cost"] == 0.084
    assert meta["video"]["duration"] == 22.0 and meta["video"]["stored"] and meta["stats"]["rooms"] == 11 and meta["principal"]
    check_plan(plan)
    rooms = by_id(plan["rooms"])
    for rid, (x, z, w, d, heading) in DEMO_ROOMS.items():
        assert (rooms[rid]["x"], rooms[rid]["z"], rooms[rid]["w"], rooms[rid]["d"]) == pytest.approx((x, z, w, d), abs=0.05) and rooms[rid]["heading"] == heading
    k = [r["id"] for r in DEMO_SKETCH["comodos"]].index("sala")
    assert rooms["sala"]["frames"] == [k, k + 1] and rooms["sala"]["times"] == [[2.0 * k, 2.0 * k + 2.0]]  # os quadros do trecho de cada cômodo
    assert len(plan["items"]) == 86 and plan["meta"]["model"] == "fake-visao" and plan["meta"]["source"] == "passeio.mp4"
    folder = svc.root / mid
    assert (folder / "analise" / "roteiro.json").is_file() and len(list((folder / "analise").glob("comodo-*.json"))) == 11
    # o vídeo não tem áudio: a narração fica "ouvida" (não é tentada de novo a cada análise)
    assert json.loads((folder / "transcricao.json").read_text()) == {"engine": "", "segments": [], "completa": True, "sem_audio": True}
    # o painel acompanhou pelo barramento
    kinds = [(d.get("kind"), d.get("what")) for k_, d, _keep in svc.events if k_ == "casa3d"]
    assert kinds[0] == ("mapa", "nova") and kinds[-1] == ("mapa", "plano") and ("job", None) in kinds
    assert any(not keep for _k, _d, keep in svc.events)  # o andamento miúdo não ocupa o histórico


def test_service_end_to_end_with_a_real_video(settings, tmp_path, video_file):
    """O mesmo caminho com um vídeo de verdade (o sintético, sem áudio): quadros tirados do arquivo, roteiro, cômodos e planta."""
    svc = make_service(settings, tmp_path)
    mid = svc.import_video(video_file, name="Casa do vídeo")["id"]
    job = svc.wait(60)
    assert job["status"] == "pronto", job
    got = svc.get(mid)
    assert got["meta"]["video"]["width"] == 320 and got["meta"]["video"]["duration"] == pytest.approx(8.0, abs=0.3) and got["meta"]["frames"] == 8
    assert got["meta"]["name"] == got["plan"]["name"] == "Casa do vídeo" and len(got["plan"]["rooms"]) == 11
    assert len(svc.frames(mid)) == 8 and svc.frame_path(mid, 0).read_bytes()[:2] == b"\xff\xd8"  # JPEG


def test_service_resumes_only_what_failed_and_redo_asks_everything(settings, tmp_path, fake_video):
    svc = make_service(settings, tmp_path, HouseVision(fail={"cozinha"}))
    mid = upload(svc, tmp_path)["id"]
    job = svc.wait(30)
    assert job["status"] == "pronto" and len(svc.made[0].calls) == 13  # roteiro + 10 cômodos + a cozinha duas vezes
    plan = svc.get(mid)["plan"]
    assert not [it for it in plan["items"] if it["room"] == "cozinha"] and any("Cozinha: o modelo não conseguiu" in w for w in plan["meta"]["warnings"])
    assert json.loads((svc.root / mid / "analise" / "comodo-cozinha.json").read_text())["_falhou"] is True
    svc.house.fail.clear()
    svc.analyze(mid)  # "faltantes": continua de onde parou
    assert svc.wait(30)["status"] == "pronto"
    assert [ROOM_ASK.search(c["parts"][0]["text"]).group(1) for c in svc.made[1].calls] == ["cozinha"]
    plan = svc.get(mid)["plan"]
    assert len([it for it in plan["items"] if it["room"] == "cozinha"]) == 10 and plan["meta"]["warnings"] == []
    svc.analyze(mid, redo="modelo")  # pergunta tudo ao modelo de novo, com os mesmos quadros e a mesma narração
    assert svc.wait(30)["status"] == "pronto" and len(svc.made[2].calls) == 12 and len(fake_video) == 1
    svc.analyze(mid, redo="tudo")  # do vídeo de novo: os quadros também
    assert svc.wait(30)["status"] == "pronto" and len(fake_video) == 2


def test_service_cancel_in_the_middle_then_resume(settings, tmp_path, fake_video):
    settings.map3d_parallel = 1  # um cômodo por vez: dá para saber o que ficou pronto
    house = HouseVision()
    gate, waiting = threading.Event(), threading.Event()

    def first_room_waits(system, parts):  # o roteiro passa; o primeiro cômodo segura até o teste soltar
        if system == ROOM_SYSTEM and not waiting.is_set():
            waiting.set()
            assert gate.wait(10)
        return house(system, parts)

    svc = make_service(settings, tmp_path, house)
    svc.vision_factory = lambda _s: svc.made.append(FakeVision(script=[first_room_waits] * 50)) or svc.made[-1]
    mid = upload(svc, tmp_path, analyze=False)["id"]
    try:
        svc.analyze(mid)
        assert waiting.wait(10)
        job = svc.job()
        assert job["status"] == "rodando" and job["stage"] == "comodos" and job["rooms_total"] == 11
        assert svc.cancel() is True
    finally:
        gate.set()
    job = svc.wait(30)
    assert job["status"] == "cancelado" and job["error"] == "análise cancelada" and svc.cancel() is False
    meta = svc.get(mid)["meta"]
    assert meta["status"] == "novo" and meta["error"] is None and not meta["has_plan"]  # sem planta ainda: volta a "novo"
    saved = sorted(p.name for p in (svc.root / mid / "analise").glob("comodo-*.json"))
    assert saved == ["comodo-garagem.json"]  # o cômodo que estava sendo descrito ficou guardado
    svc.analyze(mid)
    assert svc.wait(30)["status"] == "pronto"
    assert len(svc.made[-1].calls) == 10 and OUTLINE_SYSTEM not in [c["system"] for c in svc.made[-1].calls]  # nem o roteiro de novo
    assert len(svc.get(mid)["plan"]["rooms"]) == 11


def test_service_model_error_becomes_status_erro(settings, tmp_path, fake_video):
    svc = make_service(settings, tmp_path, HouseVision(broken=VisionError("o modelo recusou analisar o vídeo (cyber)")))
    mid = upload(svc, tmp_path)["id"]
    job = svc.wait(30)
    assert job["status"] == "erro" and job["error"] == "o modelo recusou analisar o vídeo (cyber)" and len(svc.made[0].calls) == 2
    meta = svc.get(mid)["meta"]
    assert meta["status"] == "erro" and meta["error"] == "o modelo recusou analisar o vídeo (cyber)"


def test_service_unreadable_video_becomes_status_erro(settings, tmp_path):
    pytest.importorskip("cv2")
    svc = make_service(settings, tmp_path)
    mid = upload(svc, tmp_path, content=b"nao sou um video " * 100)["id"]
    job = svc.wait(30)
    assert job["status"] == "erro" and "vídeo" in job["error"] and svc.get(mid)["meta"]["status"] == "erro"


def test_service_two_jobs_at_once_is_busy(settings, tmp_path, fake_video):
    gate = threading.Event()
    svc = make_service(settings, tmp_path, HouseVision(gate=gate))
    try:
        first = upload(svc, tmp_path)["id"]
        assert svc.house.waiting.wait(10)
        second = upload(svc, tmp_path, name="outra.mp4", analyze=False)["id"]
        demo_id = svc.create_demo()["id"]
        with pytest.raises(Busy):
            svc.analyze(second)
        with pytest.raises(Busy):
            svc.adjust(demo_id, "sala", "tira o tapete")
        with pytest.raises(Busy):
            svc.save_plan(first, demo())
        with pytest.raises(Busy):
            svc.delete(first)
        with pytest.raises(Busy):
            svc.delete_video(first)
        assert svc.get(first)["meta"]["status"] == "analisando"
        svc.save_plan(demo_id, demo())  # as outras casas continuam editáveis
    finally:
        gate.set()
    assert svc.wait(30)["status"] == "pronto"
    third = upload(svc, tmp_path, name="terceira.mp4")["id"]  # acabou: a próxima pode
    assert svc.wait(30)["status"] == "pronto" and svc.get(third)["meta"]["status"] == "pronto"


def test_owner_name_survives_the_analysis(settings, tmp_path, fake_video):
    """O nome que o dono deu (no envio ou depois) fica; sem nome, o do arquivo dá lugar ao que o roteiro sugere."""
    svc = make_service(settings, tmp_path)
    named = upload(svc, tmp_path, name="IMG_2034.mp4")["id"]
    assert svc.get(named)["meta"]["name"] == "IMG 2034"
    svc.wait(30)
    assert svc.get(named)["meta"]["name"] == "Casa do roteiro"
    given = svc.import_video(tmp_path / "IMG_2034.mp4", name="Casa da praia")["id"]
    svc.wait(30)
    assert svc.get(given)["meta"]["name"] == svc.get(given)["plan"]["name"] == "Casa da praia"
    svc.update(named, name="Nossa casa")
    svc.analyze(named, redo="modelo")
    svc.wait(30)
    assert svc.get(named)["meta"]["name"] == svc.get(named)["plan"]["name"] == "Nossa casa"


def test_owner_rename_during_the_assembly_is_kept(settings, tmp_path, fake_video, monkeypatch):
    """O dono troca o nome bem na hora em que a planta é montada: o nome dele fica. Antes, o fim da análise gravava o nome decidido
    antes da montagem por cima do que o dono acabara de dar."""
    from brain.map3d import layout as layout_mod

    svc = make_service(settings, tmp_path)
    mid = upload(svc, tmp_path, name="IMG_7.mp4", analyze=False)["id"]
    real = layout_mod.assemble

    def assemble_while_renaming(sketch):
        plan = real(sketch)
        svc.update(mid, name="Nossa casa", notes="trocado no meio")
        return plan

    monkeypatch.setattr(layout_mod, "assemble", assemble_while_renaming)
    svc.analyze(mid)
    assert svc.wait(30)["status"] == "pronto"
    got = svc.get(mid)
    assert got["meta"]["name"] == got["plan"]["name"] == "Nossa casa" and got["meta"]["notes"] == "trocado no meio"
    assert got["meta"]["analysis"]["model"] == "fake-visao" and got["meta"]["stats"]["rooms"] == 11


def test_undo_waits_for_the_job_and_keeps_the_name(settings, tmp_path, fake_video):
    """Trocar o nome não entra no histórico: voltar a versão desfaz a edição, não o nome dado depois. E durante um trabalho desta
    casa, voltar a versão espera (como gravar): antes, o cômodo que o ajuste estava mexendo sumia e o trabalho caía em KeyError."""
    svc = make_service(settings, tmp_path)
    mid = svc.create_blank("Casa A")["id"]
    plan = svc.get(mid)["plan"]
    plan["rooms"][0]["name"] = "Sala grande"
    svc.save_plan(mid, plan)
    svc.update(mid, name="Casa B")
    back = svc.undo(mid)
    assert back["name"] == svc.get(mid)["meta"]["name"] == "Casa B" and back["rooms"][0]["name"] == "Sala"
    svc.save_plan(mid, {**plan, "name": "Casa B"})  # o editor manda sempre o nome atual
    gate = threading.Event()
    svc.house.gate = gate
    svc.adjust(mid, "sala", "põe uma estante no fundo")
    try:
        assert svc.house.waiting.wait(10)
        with pytest.raises(Busy):
            svc.undo(mid)
    finally:
        gate.set()
    assert svc.wait(30)["status"] == "pronto" and svc.get(mid)["history"] == 2
    assert svc.undo(mid)["rooms"][0]["name"] == "Sala grande" and svc.get(mid)["meta"]["name"] == "Casa B"


def test_cancelled_narration_leaves_no_audio_behind(settings, tmp_path, fake_video, monkeypatch):
    """O áudio tirado do vídeo (narracao.m4a) só serve à transcrição: cancelada no meio, ele não fica esquecido na pasta da casa."""
    from brain.map3d import transcribe as stt

    svc = make_service(settings, tmp_path)
    mid = upload(svc, tmp_path, analyze=False)["id"]
    folder = svc.root / mid
    monkeypatch.setattr(videomod, "probe", lambda path: videomod.VideoInfo(duration=22.0, width=64, height=48, fps=30.0, has_audio=True, size=1))

    def narrate(segments):
        def engine(video, work_dir, settings, **kw):
            (Path(work_dir) / "narracao.m4a").write_bytes(b"audio" * 400)  # o ffmpeg já tirou o áudio do vídeo
            if segments is None:
                raise Cancelled("análise cancelada")
            return segments, "local"

        return engine

    monkeypatch.setattr(stt, "transcribe", narrate(None))
    svc.analyze(mid)
    assert svc.wait(30)["status"] == "cancelado" and not (folder / "narracao.m4a").exists()
    monkeypatch.setattr(stt, "transcribe", narrate([Segment(0.5, 2.0, "aqui é a garagem")]))
    svc.analyze(mid)
    assert svc.wait(30)["status"] == "pronto" and not (folder / "narracao.m4a").exists()
    assert json.loads((folder / "transcricao.json").read_text()) == {"engine": "local", "segments": [{"t0": 0.5, "t1": 2.0, "text": "aqui é a garagem"}],
                                                                     "completa": True}


def test_only_a_whole_narration_is_reused(settings, tmp_path, fake_video, monkeypatch):
    """A narração que falhou (ou que voltou sem alguns trechos) não fica no cache como transcrita: "Tentar de novo" e "modelo"
    ouvem de novo; a que veio inteira é reaproveitada; a montagem pura nem olha. A análise passa a trava do perfil como FUNÇÃO
    (conferida de novo a cada trecho), não o valor de quando começou."""
    from brain.map3d import transcribe as stt

    svc = make_service(settings, tmp_path)
    mid = upload(svc, tmp_path, analyze=False)["id"]
    folder = svc.root / mid
    monkeypatch.setattr(videomod, "probe", lambda path: videomod.VideoInfo(duration=22.0, width=64, height=48, fps=30.0, has_audio=True, size=1))
    heard: list = []
    outcome = {"missing": 1}

    def engine(video, work_dir, settings, *, report=None, cloud_ok=None, **kw):
        heard.append(cloud_ok)
        report.update(pieces=3, missing=outcome["missing"], complete=outcome["missing"] == 0, engine="openai")
        return [Segment(0.5, 2.0, "aqui é a garagem")], "openai"

    monkeypatch.setattr(stt, "transcribe", engine)

    def run(redo: str = "faltantes") -> dict:
        svc.analyze(mid, redo=redo)
        assert svc.wait(30)["status"] == "pronto"
        return json.loads((folder / "transcricao.json").read_text())

    data = run()
    assert data == {"engine": "openai", "segments": [{"t0": 0.5, "t1": 2.0, "text": "aqui é a garagem"}], "completa": False, "faltaram": 1, "trechos": 3}
    assert heard[0] == svc._cloud_ok and callable(heard[0])  # a trava vai como função
    assert run()["completa"] is False and len(heard) == 2  # "Tentar de novo": ouve de novo
    outcome["missing"] = 0
    assert run("modelo")["completa"] is True and len(heard) == 3
    run()
    run("modelo")
    run("montagem")
    assert len(heard) == 3  # inteira: reaproveitada; a montagem nem transcreve
    # as gravadas antes do campo "completa": com o motor anotado, todas as falas tinham voltado; sem motor, ouve de novo
    (folder / "transcricao.json").write_text(json.dumps({"engine": "openai", "segments": [{"t0": 1, "t1": 2, "text": "sala"}]}))
    run()
    assert len(heard) == 3
    (folder / "transcricao.json").write_text(json.dumps({"engine": "", "segments": []}))
    run()
    assert len(heard) == 4
    # sem o vídeo, a narração que houver é a que fica (nem a pela metade é jogada fora)
    (folder / "transcricao.json").write_text(json.dumps({"engine": "openai", "segments": [{"t0": 1, "t1": 2, "text": "sala"}], "completa": False}))
    svc.delete_video(mid)
    assert run()["segments"] == [{"t0": 1, "t1": 2, "text": "sala"}] and len(heard) == 4


def test_the_prompts_measure_check_and_stairs():
    """O bloco "CONFIRA AS MEDIDAS" só vai para quem DESCREVE (no ajuste ele contradiria "mantenha as medidas"); o corredor fala
    de lado curto e comprido (no JSON, "largura" é da esquerda à direita de quem entra); a régua do tempo só confere; a garagem
    é "pelo menos" por carro; e a escada pede a forma e o giro no começo da descrição."""
    from brain.map3d.analyst import FRAME_CONVENTION, MEASURE_CHECK

    assert FRAME_RULES == FRAME_CONVENTION + "\n\n" + MEASURE_CHECK and FRAME_RULES in ROOM_SYSTEM
    assert FRAME_CONVENTION in ADJUST_SYSTEM and "CONFIRA AS MEDIDAS" not in ADJUST_SYSTEM and "Mude só o que o pedido exige" in ADJUST_SYSTEM
    assert "lado curto" in MEASURE_CHECK and "de UM lado dele" in MEASURE_CHECK and "hall fica fora" in MEASURE_CHECK
    assert "Nunca some o tempo do trecho inteiro" in MEASURE_CHECK and "pelo menos 3 × 5,5 m por carro" in MEASURE_CHECK
    for words in ("em L", "em U", "caracol", "quem SOBE", "à esquerda ou à direita", "patamar", "leque", "de que pavimento a que pavimento",
                  "a caixa inteira que a escada ocupa no chão", "do piso deste pavimento ao piso do de cima"):
        assert words in ROOM_SYSTEM, words
    # o exemplo da soma é de UMA parede, a mesma do JSON de exemplo: sofá e vão da cozinha na parede da esquerda, 5,0 m = profundidade
    assert '"sofa", "descricao": "sofá cinza de três lugares", "parede": "esquerda", "posicao": 0.3, "largura": 2.2' in ROOM_SYSTEM
    assert '"vao", "parede": "esquerda", "posicao": 0.8, "largura": 1.6' in ROOM_SYSTEM and '"profundidade": 5.0' in ROOM_SYSTEM
    assert round(0.4 + 2.2 + 0.6 + 1.6 + 0.2, 6) == 5.0 and abs((0.3 * 5.0 - 1.1) - 0.4) < 1e-9 and abs((0.8 * 5.0 + 0.8) - 4.8) < 1e-9


def test_concurrent_writes_of_the_same_file_do_not_collide(tmp_path):
    """O trabalho grava o meta.json enquanto o dono renomeia a casa: com um temporário de nome fixo, uma das gravações achava o
    temporário já movido pela outra (FileNotFoundError) e o trabalho ou a rota caíam."""
    from brain.map3d.service import _write_json

    errors: list[BaseException] = []

    def writer(k: int) -> None:
        for i in range(150):
            try:
                _write_json(tmp_path / "meta.json", {"k": k, "i": i, "pad": "x" * 4000})
            except BaseException as exc:  # noqa: BLE001 - o teste conta qualquer falha
                errors.append(exc)

    threads = [threading.Thread(target=writer, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and json.loads((tmp_path / "meta.json").read_text())["i"] == 149
    assert [p.name for p in tmp_path.iterdir()] == ["meta.json"]  # nenhum temporário esquecido


def test_save_plan_without_a_name_keeps_the_house_name(settings, tmp_path):
    """A planta enviada sem nome não rebatiza a casa de "Minha casa"; e uma lista no lugar do meta não derruba a rota."""
    svc = make_service(settings, tmp_path)
    mid = svc.create_blank("Casa da praia")["id"]
    saved = svc.save_plan(mid, {"rooms": [{"id": "sala", "w": 5, "d": 4}], "meta": ["lixo"]})
    assert saved["name"] == svc.get(mid)["meta"]["name"] == "Casa da praia" and saved["rooms"][0]["w"] == 5.0
    r = panel(svc).put(f"/api/casa3d/maps/{mid}/plan", json={"plan": {"rooms": [{"id": "sala", "w": 6}], "meta": 7}})
    assert r.status_code == 200 and r.json()["plan"]["name"] == "Casa da praia" and r.json()["plan"]["rooms"][0]["w"] == 6.0


def test_service_upload_in_chunks(settings, tmp_path):
    svc = make_service(settings, tmp_path)
    data = bytes(range(256)) * 40
    up = svc.start_upload("passeio pela casa.MOV", len(data))
    assert re.fullmatch(r"[0-9a-f]{16}", up["id"]) and up["received"] == 0 and up["chunk"] == CHUNK
    uid = up["id"]
    assert svc.append_chunk(uid, 0, [data[:4000]]) == {"id": uid, "received": 4000, "size": len(data)}
    assert svc.append_chunk(uid, 1000, [b"x" * 10]) == {"id": uid, "received": 4000, "size": len(data), "resync": True}  # fora de ordem
    assert svc.append_chunk(uid, 9000, [b"x"])["resync"] and svc.upload_state(uid) == {"id": uid, "received": 4000, "size": len(data)}
    with pytest.raises(MapError, match="não terminou"):
        svc.finish_upload(uid)
    svc.append_chunk(uid, 4000, [data[4000:7000], data[7000:]])
    with pytest.raises(MapError, match="passou do tamanho declarado"):
        svc.append_chunk(uid, len(data), [b"a"])
    meta = svc.finish_upload(uid, notes="  casa   da praia ", analyze=False)
    assert (svc.root / meta["id"] / "video.mov").read_bytes() == data
    assert meta["name"] == "passeio pela casa" and meta["notes"] == "casa da praia" and meta["status"] == "novo" and meta["video"]["stored"]
    assert meta["video"]["size"] == len(data) and not list((svc.root / "_envios").iterdir())
    with pytest.raises(NotFound):
        svc.upload_state(uid)
    assert ("casa3d", {"kind": "mapa", "id": meta["id"], "what": "nova"}, True) in svc.events


def test_service_refuses_bad_uploads(settings, tmp_path, monkeypatch):
    from brain.map3d import service as service_mod

    svc = make_service(settings, tmp_path)
    with pytest.raises(MapError, match="não parece um vídeo"):
        svc.start_upload("planta.pdf", 100)
    with pytest.raises(MapError, match="não parece um vídeo"):
        svc.start_upload("sem_extensao", 100)
    with pytest.raises(MapError, match="arquivo vazio"):
        svc.start_upload("casa.mp4", 0)
    settings.map3d_max_upload_gb = 0.001  # ~1 MB
    with pytest.raises(MapError, match="limite"):
        svc.start_upload("casa.mp4", 5 * 1024 * 1024)
    settings.map3d_max_upload_gb = 8.0
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(service_mod.shutil, "disk_usage", lambda _p: usage(10 ** 12, 10 ** 12, 100 * 1024 ** 2))
    with pytest.raises(MapError, match="pouco espaço em disco"):
        svc.start_upload("casa.mp4", 50 * 1024 ** 2)
    monkeypatch.undo()
    up = svc.start_upload("../../etc/casa.mp4", 10)  # só o nome do arquivo conta
    assert svc._uploads[up["id"]]["name"] == "casa.mp4"
    svc.abort_upload(up["id"])
    with pytest.raises(NotFound):
        svc.upload_state(up["id"])
    stale = svc.root / "_envios" / "0123456789abcdef"  # restos de um envio de antes de o Bip reiniciar
    stale.mkdir(parents=True)
    svc.start_upload("casa.mp4", 10)
    assert not stale.exists()


def test_stale_uploads_go_before_the_disk_space_check(settings, tmp_path, monkeypatch):
    """O Bip reiniciou no meio de um envio grande: os restos ocupam justo o espaço que falta para enviar de novo. Eles saem antes da
    conta do espaço livre — antes, a recusa vinha primeiro e a limpeza nunca rodava."""
    from brain.map3d import service as service_mod

    svc = make_service(settings, tmp_path)
    stale = svc.root / "_envios" / "0123456789abcdef"
    stale.mkdir(parents=True)
    (stale / "video.part").write_bytes(b"x" * 1000)
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(service_mod.shutil, "disk_usage", lambda _p: usage(10 ** 12, 0, (600 if stale.exists() else 2000) * 1024 ** 2))
    up = svc.start_upload("casa.mp4", 200 * 1024 ** 2)
    assert up["received"] == 0 and not stale.exists() and (svc.root / "_envios" / up["id"] / "video.part").is_file()


def test_service_saves_plans_with_history_and_undo(settings, tmp_path):
    svc = make_service(settings, tmp_path)
    mid = svc.create_demo()["id"]
    with pytest.raises(MapError, match="planta inválida"):
        svc.save_plan(mid, {"rooms": "sala"})
    with pytest.raises(MapError, match="planta inválida"):
        svc.save_plan(mid, [1, 2])
    first = svc.get(mid)["plan"]
    edited = demo()
    edited["rooms"][0]["name"] = "Garagem coberta"
    edited["items"].append({"room": "garagem", "type": "foguete espacial", "x": 99, "z": -5})  # o editor manda; a normalização arruma
    edited["meta"] = {"warnings": ["confira a garagem"], "summary": "nova", "demo": False, "model": "inventado"}
    saved = svc.save_plan(mid, edited)
    assert saved["rooms"][0]["name"] == "Garagem coberta" and saved["items"][-1]["type"] == "objeto" and saved["items"][-1]["x"] == 5.4
    assert saved["meta"]["warnings"] == ["confira a garagem"] and saved["meta"]["summary"] == "nova"
    assert saved["meta"]["demo"] is True and saved["meta"]["source"] == "exemplo" and "model" not in saved["meta"]  # o resto do meta é do serviço
    assert svc.get(mid)["history"] == 1 and ("casa3d", {"kind": "mapa", "id": mid, "what": "plano"}, True) in svc.events
    for k in range(HISTORY + 4):
        edited["rooms"][0]["name"] = f"Garagem {k}"
        svc.save_plan(mid, edited)
    assert svc.get(mid)["history"] == HISTORY and svc.get(mid)["plan"]["rooms"][0]["name"] == f"Garagem {HISTORY + 3}"
    assert svc.undo(mid)["rooms"][0]["name"] == f"Garagem {HISTORY + 2}" and svc.undo(mid)["rooms"][0]["name"] == f"Garagem {HISTORY + 1}"
    assert svc.get(mid)["plan"]["rooms"][0]["name"] == f"Garagem {HISTORY + 1}" and svc.get(mid)["history"] == HISTORY - 2
    other = svc.create_blank("Outra")["id"]
    with pytest.raises(MapError, match="não há versão anterior"):
        svc.undo(other)
    assert first["rooms"][0]["name"] == "Garagem"


def test_service_principal_house(settings, tmp_path):
    svc = make_service(settings, tmp_path)
    assert svc.principal_id() is None and svc.principal_plan() is None
    demo_id = svc.create_demo()["id"]
    assert svc.principal_id() == demo_id  # só o exemplo: é ele
    a = svc.create_blank("Casa A")["id"]
    b = svc.create_blank("Casa B")["id"]
    assert svc.principal_id() == b  # a mais recente que não é o exemplo
    svc.update(a, notes="mexi nela")
    assert svc.principal_id() == a
    svc.update(b, principal=True)  # a marcada pelo dono vale sobre a mais recente
    assert svc.principal_id() == b and svc.get(b)["meta"]["principal"] and not svc.get(a)["meta"]["principal"]
    svc.update(a, principal=False)  # desmarcar outra casa não tira a marca da principal
    assert svc.principal_id() == b
    meta, plan = svc.principal_plan()
    assert meta["id"] == b and plan["name"] == "Casa B"
    svc.update(b, principal=False)  # sem marca: vale a mexida mais recente (desmarcar também mexe)
    assert svc._config()["principal"] is None and svc.principal_id() == b
    svc.update(demo_id, principal=True)  # o dono pode marcar até o exemplo
    assert svc.principal_id() == demo_id
    (svc.root / demo_id / "plan.json").unlink()  # marcada mas sem planta: não serve
    assert svc.principal_id() == b
    with pytest.raises(NotFound):
        svc.update("0000dead", principal=True)


def test_service_update_delete_demo_and_blank(settings, tmp_path, fake_video):
    svc = make_service(settings, tmp_path)
    d1, d2 = svc.create_demo(), svc.create_demo()
    assert d1["id"] == d2["id"] and d1["demo"] and [m["demo"] for m in svc.list()] == [True]  # o exemplo é um só
    blank = svc.create_blank("Casa da praia")
    plan = svc.get(blank["id"])["plan"]
    assert blank["name"] == plan["name"] == "Casa da praia" and blank["status"] == "pronto"
    assert [(r["id"], r["w"], r["d"]) for r in plan["rooms"]] == [("sala", 4.0, 4.0)] and plan["openings"][0]["main"]
    meta = svc.update(blank["id"], name="  Casa   de praia ", notes="perto do mar")
    assert meta["name"] == svc.get(blank["id"])["plan"]["name"] == "Casa de praia" and meta["notes"] == "perto do mar"
    assert svc.update(blank["id"], name="   ")["name"] == "Casa de praia"  # nome em branco não apaga o nome
    assert [m["id"] for m in svc.list()][0] == blank["id"]  # a mexida mais recente primeiro
    with_video = upload(svc, tmp_path, analyze=False)
    video = svc.root / with_video["id"] / "video.mp4"
    assert video.is_file() and with_video["video"]["stored"]
    meta = svc.delete_video(with_video["id"])
    assert not video.exists() and meta["video"]["stored"] is False and meta["video"]["name"] == "passeio.mp4"
    with pytest.raises(MapError, match="não tem vídeo"):
        svc.analyze(with_video["id"])
    svc.delete(blank["id"])
    with pytest.raises(NotFound):
        svc.get(blank["id"])
    assert blank["id"] not in {m["id"] for m in svc.list()} and ("casa3d", {"kind": "mapa", "id": blank["id"], "what": "apagada"}, True) in svc.events
    for bad in ("", "../x", "ABCDEF12", "0000dead"):
        with pytest.raises(NotFound):
            svc.get(bad)


def test_service_adjust_and_reanalyze_change_only_that_room(settings, tmp_path, fake_video):
    svc = make_service(settings, tmp_path)
    mid = upload(svc, tmp_path)["id"]
    assert svc.wait(30)["status"] == "pronto"
    before = svc.get(mid)["plan"]
    with pytest.raises(MapError, match="diga o que deve mudar"):
        svc.adjust(mid, "cozinha", "oi")
    with pytest.raises(NotFound):
        svc.adjust(mid, "sotao", "tira a lixeira")
    job = svc.adjust(mid, "cozinha", "tira a lixeira, a geladeira vai para o fundo")
    assert job["kind"] == "ajuste" and job["room"] == "cozinha" and job["stages"] == []
    assert svc.wait(30)["status"] == "pronto"
    after = svc.get(mid)["plan"]
    cozinha = {it["type"] for it in after["items"] if it["room"] == "cozinha"}
    assert "lixeira" not in cozinha and "planta" in cozinha and by_id(after["rooms"])["cozinha"]["wall"]["color"] == "#a9c9a0"
    others = lambda plan: [it for it in plan["items"] if it["room"] != "cozinha"]  # noqa: E731
    assert others(after) == others(before) and [r for r in after["rooms"] if r["id"] != "cozinha"] == [r for r in before["rooms"] if r["id"] != "cozinha"]
    assert svc.get(mid)["history"] == 1 and svc.undo(mid) == before  # um ajuste ruim se desfaz
    job = svc.reanalyze_room(mid, "lavanderia", "faltou o varal")
    assert job["kind"] == "comodo" and svc.wait(30)["status"] == "pronto"
    again = svc.get(mid)["plan"]
    lav = [it for it in again["items"] if it["room"] == "lavanderia"]
    assert "varal" in {it["type"] for it in lav} and len(lav) == len([it for it in before["items"] if it["room"] == "lavanderia"]) + 1
    k = [r["id"] for r in DEMO_SKETCH["comodos"]].index("lavanderia")
    assert by_id(again["rooms"])["lavanderia"]["frames"] == [k, k + 1]
    assert [it for it in again["items"] if it["room"] != "lavanderia"] == [it for it in before["items"] if it["room"] != "lavanderia"]
    blank = svc.create_blank()["id"]
    with pytest.raises(MapError, match="não veio de um vídeo analisado"):
        svc.reanalyze_room(blank, "sala")


def test_service_frames_png_and_status(settings, tmp_path, monkeypatch):
    svc = make_service(settings, tmp_path)
    mid = svc.create_demo()["id"]
    assert svc.frames(mid) == []
    frames = make_frames(svc.root / mid / "frames", 3)
    assert svc.frames(mid) == [{"i": 0, "t": 0.0}, {"i": 1, "t": 2.0}, {"i": 2, "t": 4.0}]
    assert svc.frame_path(mid, 1) == svc.root / mid / "frames" / frames[1]["file"]
    for bad in (3, -1, 99):
        with pytest.raises(NotFound):
            svc.frame_path(mid, bad)
    frames[2]["file"] = "../../meta.json"  # um frames.json adulterado não serve arquivo de fora da pasta
    (svc.root / mid / "frames" / "frames.json").write_text(json.dumps(frames))
    with pytest.raises(NotFound):
        svc.frame_path(mid, 2)
    try:
        import PIL  # noqa: F401
    except ImportError:
        pass
    else:
        assert svc.plan_png(mid, width=300)[:8] == b"\x89PNG\r\n\x1a\n"
    with pytest.raises(NotFound):
        svc.plan_png("0000dead")
    st = svc.status()
    assert st["vision"]["provider"] == "teste" and st["ready"] and st["chunk"] == CHUNK and st["stt"].startswith("narração desligada")
    _no_keys(settings, monkeypatch)
    plain = MapService(settings, tmp_path / "outra")  # sem o modelo de mentira e sem chave nenhuma
    assert plain.status()["ready"] is False and plain.status()["vision"]["available"] is False
    mid2 = plain.create_demo()["id"]
    with pytest.raises(MapError, match="não tem vídeo"):
        plain.analyze(mid2)
    with pytest.raises(MapError, match="OPENAI_API_KEY"):
        plain.adjust(mid2, "sala", "tira o tapete")


@pytest.mark.parametrize("url, home", [("http://localhost:8000/v1", True), ("http://192.168.0.20:8000/v1", True), ("http://visao.local/v1", True),
                                       ("10.0.0.5:8080", True), ("https://api.openai.com/v1", False), ("http://8.8.8.8/v1", False), (None, False)])
def test_vision_server_at_home_is_recognized(url, home):
    from brain.map3d.service import _local_endpoint

    assert _local_endpoint(url) is home


def test_privacy_profile_only_local_keeps_frames_and_audio_home(settings, tmp_path, monkeypatch):
    """Perfil "só local": a análise não manda quadros a um modelo de visão na nuvem nem o áudio à OpenAI; um servidor de visão
    da rede de casa continua valendo. A trava é conferida antes de CADA pergunta ao modelo."""
    from brain.map3d.service import PRIVATE_ONLY, _CloudGate

    _no_keys(settings, monkeypatch)
    settings.map3d_provider, settings.openai_api_key, settings.map3d_stt = "openai", "sk-teste", "openai"
    svc = MapService(settings, tmp_path / "casa3d")
    assert svc.status()["cloud"] is True and svc.status()["vision"]["available"] is True
    svc.cloud_allowed = lambda: False
    st = svc.status()
    assert st["cloud"] is False and st["ready"] is False and st["vision"]["reason"] == PRIVATE_ONLY and "só local" in st["stt"]
    mid = svc.create_demo()["id"]
    with pytest.raises(MapError, match="só local"):
        svc.adjust(mid, "sala", "tira o tapete")
    settings.map3d_base_url = "http://192.168.0.20:8000/v1"  # o servidor de visão da casa: nada sai do notebook
    assert svc.status()["vision"]["available"] is True

    def broken():
        raise RuntimeError("perfil ilegível")

    svc.cloud_allowed = broken  # na dúvida sobre o perfil, nada sai
    assert svc._cloud_ok() is False
    allowed = [True]
    gate = _CloudGate(FakeVision(script=[{"a": 1}]), lambda: allowed[0])
    assert gate.ask("s", []).data == {"a": 1} and gate.name == "fake-visao" and gate.provider == "fake"
    allowed[0] = False  # o dono mudou o perfil no meio da análise: a próxima pergunta nem sai
    with pytest.raises(MapError, match="só local"):
        gate.ask("s", [])


# =============================================================================== as rotas do painel
def test_api_overview_catalog_demo_blank_and_maps(settings, tmp_path):
    svc = make_service(settings, tmp_path)
    client = panel(svc)
    ov = client.get("/api/casa3d").json()
    assert ov["maps"] == [] and ov["job"] is None and ov["principal"] is None and ov["status"]["ready"]
    cat = client.get("/api/casa3d/catalog").json()
    assert len(cat["kinds"]) == len(CATALOG) and cat == json.loads(json.dumps(catalog_json()))
    d = client.post("/api/casa3d/demo").json()
    assert d["demo"] and client.post("/api/casa3d/demo").json()["id"] == d["id"]
    blank = client.post("/api/casa3d/blank", json={"name": "Casa da praia"}).json()
    assert blank["name"] == "Casa da praia" and client.post("/api/casa3d/blank").json()["name"] == "Minha casa"
    got = client.get(f"/api/casa3d/maps/{d['id']}").json()
    assert set(got) == {"meta", "plan", "history"} and len(got["plan"]["rooms"]) == 11
    meta = client.put(f"/api/casa3d/maps/{blank['id']}", json={"name": "Casa de praia", "notes": "perto do mar", "principal": True}).json()
    assert meta["name"] == "Casa de praia" and meta["notes"] == "perto do mar" and meta["principal"]
    assert client.get("/api/casa3d").json()["principal"] == blank["id"]
    assert client.put(f"/api/casa3d/maps/{blank['id']}", json={"name": 5, "principal": "sim"}).json()["name"] == "Casa de praia"  # tipos errados: ignorados
    plan = client.put(f"/api/casa3d/maps/{blank['id']}/plan", json={"plan": {"rooms": [{"id": "Sala Grande", "w": "x"}], "items": [{"room": "Sala Grande"}]}}).json()["plan"]
    assert plan["rooms"][0]["id"] == "sala_grande" and plan["rooms"][0]["w"] == 3.0 and plan["items"][0]["room"] == "sala_grande"  # normalizada
    assert client.post(f"/api/casa3d/maps/{blank['id']}/undo").json()["plan"]["rooms"][0]["id"] == "sala"
    r = client.post(f"/api/casa3d/maps/{blank['id']}/undo")
    assert r.status_code == 400 and r.json() == {"detail": "não há versão anterior desta planta", "code": "invalido"}
    assert client.delete(f"/api/casa3d/maps/{blank['id']}").json() == {"ok": True}
    r = client.get(f"/api/casa3d/maps/{blank['id']}")
    assert r.status_code == 404 and r.json() == {"detail": "casa não encontrada", "code": "nao_encontrada"}
    assert client.get("/api/casa3d/maps/..%2Fetc").status_code == 404 and client.delete("/api/casa3d/maps/zzz").json()["code"] == "nao_encontrada"
    r = client.put(f"/api/casa3d/maps/{d['id']}/plan", json={"plan": 5})
    assert r.status_code == 400 and r.json() == {"detail": "planta inválida", "code": "invalido"}
    assert client.get("/api/casa3d/job").json() == {"job": None} and client.post("/api/casa3d/job/cancel").json() == {"cancelled": False}


def test_api_upload_flow(settings, tmp_path):
    svc = make_service(settings, tmp_path)
    client = panel(svc)
    data = b"\x00\x01video" * 600
    r = client.post("/api/casa3d/uploads", json={"name": "casa.mp4", "size": len(data)})
    uid = r.json()["id"]
    assert r.status_code == 200 and r.json()["received"] == 0 and r.json()["chunk"] == CHUNK
    assert client.put(f"/api/casa3d/uploads/{uid}?offset=0", content=data[:2500]).json() == {"id": uid, "received": 2500, "size": len(data)}
    assert client.get(f"/api/casa3d/uploads/{uid}").json() == {"id": uid, "received": 2500, "size": len(data)}
    r = client.put(f"/api/casa3d/uploads/{uid}?offset=100", content=b"zz")  # a rede piscou: o painel retoma de onde parou
    assert r.json() == {"id": uid, "received": 2500, "size": len(data), "resync": True}
    assert client.put(f"/api/casa3d/uploads/{uid}?offset=-1", content=b"zz").status_code == 422
    assert client.put(f"/api/casa3d/uploads/{uid}?offset=2500", content=data[2500:]).json()["received"] == len(data)
    r = client.put(f"/api/casa3d/uploads/{uid}?offset={len(data)}", content=b"a mais")
    assert r.status_code == 400 and r.json()["code"] == "invalido"
    meta = client.post(f"/api/casa3d/uploads/{uid}/finish", json={"name": "Casa da praia", "notes": "dois andares", "analyze": False}).json()
    assert meta["name"] == "Casa da praia" and meta["status"] == "novo" and meta["video"]["stored"] and meta["video"]["size"] == len(data)
    assert (svc.root / meta["id"] / "video.mp4").read_bytes() == data and client.get(f"/api/casa3d/uploads/{uid}").status_code == 404
    assert client.delete(f"/api/casa3d/uploads/{uid}").json() == {"ok": True}
    r = client.post("/api/casa3d/uploads", json={"name": "planta.pdf", "size": 10})
    assert r.status_code == 400 and r.json()["code"] == "invalido" and "não parece um vídeo" in r.json()["detail"]
    assert client.post("/api/casa3d/uploads", json={"name": "casa.mp4", "size": "muito"}).json()["detail"] == "arquivo vazio"
    r = client.post("/api/casa3d/uploads", content=b'{"name": "casa.mp4", "size": Infinity}', headers={"content-type": "application/json"})
    assert r.status_code == 400 and r.json()["detail"] == "arquivo vazio"  # o JSON do Python aceita Infinity: não pode dar 500
    for path in ("/api/casa3d/uploads/xyz", "/api/casa3d/uploads/0123456789abcdef"):
        r = client.get(path)
        assert r.status_code == 404 and r.json()["code"] == "nao_encontrada"
    assert client.put("/api/casa3d/uploads/xyz?offset=0", content=b"a").status_code == 404
    assert client.post("/api/casa3d/uploads/0123456789abcdef/finish", json={}).status_code == 404
    up = client.post("/api/casa3d/uploads", json={"name": "casa.mp4", "size": 10}).json()
    assert client.delete(f"/api/casa3d/uploads/{up['id']}").json() == {"ok": True} and client.get(f"/api/casa3d/uploads/{up['id']}").status_code == 404


def test_api_analysis_busy_frames_and_png(settings, tmp_path, fake_video):
    gate = threading.Event()
    svc = make_service(settings, tmp_path, HouseVision(gate=gate))
    client = panel(svc)
    data = b"video" * 300
    uid = client.post("/api/casa3d/uploads", json={"name": "casa.mp4", "size": len(data)}).json()["id"]
    client.put(f"/api/casa3d/uploads/{uid}?offset=0", content=data)
    mid = client.post(f"/api/casa3d/uploads/{uid}/finish", json={"analyze": False}).json()["id"]
    try:
        job = client.post(f"/api/casa3d/maps/{mid}/analyze", json={"redo": "qualquer"}).json()["job"]
        assert job["kind"] == "analise" and job["status"] == "rodando" and job["map_id"] == mid
        assert svc.house.waiting.wait(10)
        for method, path, body in (("post", f"/api/casa3d/maps/{mid}/analyze", {}), ("put", f"/api/casa3d/maps/{mid}/plan", {"plan": demo()}),
                                   ("delete", f"/api/casa3d/maps/{mid}", None), ("delete", f"/api/casa3d/maps/{mid}/video", None)):
            r = getattr(client, method)(path, **({"json": body} if body is not None else {}))
            assert r.status_code == 409 and r.json()["code"] == "ocupado", (method, path)
        assert client.get("/api/casa3d/job").json()["job"]["status"] == "rodando"
        from brain.map3d.api import maps_summary

        assert maps_summary(lambda: svc) == {"total": 1, "running": True}
    finally:
        gate.set()
    assert svc.wait(30)["status"] == "pronto"
    frames = client.get(f"/api/casa3d/maps/{mid}/frames").json()["frames"]
    assert len(frames) == 12 and frames[1] == {"i": 1, "t": 2.0}
    r = client.get(f"/api/casa3d/maps/{mid}/frames/1.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content == (svc.root / mid / "frames" / "00002.jpg").read_bytes()
    assert client.get(f"/api/casa3d/maps/{mid}/frames/99.jpg").json()["code"] == "nao_encontrada"
    assert client.get(f"/api/casa3d/maps/{mid}/frames/abc.jpg").status_code == 422
    Image = pytest.importorskip("PIL.Image")
    r = client.get(f"/api/casa3d/maps/{mid}/planta.png?w=400")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and Image.open(io.BytesIO(r.content)).size[0] == 400
    assert client.get(f"/api/casa3d/maps/{mid}/planta.png?w=50").status_code == 422
    adjust = client.post(f"/api/casa3d/maps/{mid}/adjust", json={"room": "cozinha", "text": "tira a lixeira"}).json()["job"]
    assert adjust["kind"] == "ajuste" and svc.wait(30)["status"] == "pronto"
    again = client.post(f"/api/casa3d/maps/{mid}/rooms/lavanderia/reanalyze", json={"hint": "faltou o varal"}).json()["job"]
    assert again["kind"] == "comodo" and svc.wait(30)["status"] == "pronto"
    assert client.post(f"/api/casa3d/maps/{mid}/adjust", json={"room": "sotao", "text": "tira a lixeira"}).json()["code"] == "nao_encontrada"
    assert client.delete(f"/api/casa3d/maps/{mid}/video").json()["video"]["stored"] is False


def test_api_when_casa3d_is_off_and_the_state_summary():
    from brain.map3d.api import maps_summary

    client = panel(None)
    r = client.get("/api/casa3d")
    assert r.status_code == 409 and r.json()["code"] == "off"
    assert client.post("/api/casa3d/uploads", json={"name": "a.mp4", "size": 1}).json()["code"] == "off"
    assert client.put("/api/casa3d/uploads/0123456789abcdef?offset=0", content=b"a").json()["code"] == "off"
    assert len(client.get("/api/casa3d/catalog").json()["kinds"]) == len(CATALOG)  # o catálogo não depende do serviço
    assert maps_summary(lambda: None) is None

    def broken():
        raise OSError("disco sumiu")

    assert maps_summary(broken) is None  # o estado geral não cai por causa da Casa 3D


def test_casa3d_routes_are_owner_only():
    from brain.home.api import access_level

    for method, path in (("GET", "/api/casa3d"), ("GET", "/api/casa3d/maps/x"), ("GET", "/api/casa3d/maps/0a1b2c3d/planta.png"),
                         ("GET", "/api/casa3d/maps/0a1b2c3d/frames/1.jpg"), ("POST", "/api/casa3d/uploads"), ("PUT", "/api/casa3d/uploads/0123456789abcdef"),
                         ("DELETE", "/api/casa3d/maps/0a1b2c3d"), ("GET", "/api/casa3d/catalog")):
        assert access_level(path, method) == "owner", (method, path)


def test_panel_app_wires_casa3d_into_state_and_the_tool_service(settings):
    """O app inteiro, uma vez só: o serviço das rotas é o da ferramenta (`agent.tools.maps`), publica no barramento do painel e
    o /api/state traz o resumo. Cada `create_app` deixa duas threads vivas até o app ser coletado (e `panel_tools` guarda o
    último app criado): no fim, a referência volta a ser a de antes e o app é coletado."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from brain.cli import build_fake_agent
    from brain.web import panel_tools
    from brain.web.app import create_app
    from brain.web.events import EventBus

    agent = build_fake_agent(settings, "casa3d")
    bus = EventBus()
    client = None
    before = (panel_tools._APP, panel_tools._BUS)
    try:
        client = TestClient(create_app(agent, bus=bus))
        svc = client.app.state.agent.tools.maps
        assert isinstance(svc, MapService) and svc.root == Path(settings.db_path).parent / "casa3d"
        assert client.get("/api/state").json()["casa3d"] == {"total": 0, "running": False}
        mid = client.post("/api/casa3d/demo").json()["id"]
        assert client.get("/api/state").json()["casa3d"] == {"total": 1, "running": False}
        assert any(e["kind"] == "casa3d" and e["data"].get("id") == mid for e in bus.history)
        assert len(client.get(f"/api/casa3d/maps/{mid}").json()["plan"]["rooms"]) == 11
    finally:
        if agent.tools is not None:
            agent.tools.reminders.stop()
            agent.tools.close()
        agent.store.close()
        panel_tools._APP, panel_tools._BUS = before
        client = None
        gc.collect()


# =============================================================================== a ferramenta mapa_casa
@pytest.fixture
def agent(settings):
    from brain.cli import build_fake_agent

    settings.tools_enabled = True
    a = build_fake_agent(settings, "casa3d")
    yield a
    if a.tools is not None:
        a.tools.reminders.stop()
        a.tools.close()
    a.store.close()


def _ctx(agent, *, owner: bool = True):
    from brain.tools import ToolContext

    with agent.lock:
        c = ToolContext.from_agent(agent)
    c.speaker, c.unknown = (agent.owner, False) if owner else (None, True)
    return c


def test_mapa_casa_without_a_plan(agent):
    from brain.tools.housemap import mapa_casa

    reg = agent.tools
    tool = reg.tools["mapa_casa"]
    assert tool.level == "casa" and tool.category == "casa" and reg.maps is not None
    assert tool.unavailable() == "nenhuma planta ainda (painel › Casa 3D)"
    res = reg.run("mapa_casa", {"acao": "onde", "objeto": "geladeira"}, _ctx(agent))
    assert not res.ok and "indisponível" in res.text
    res = mapa_casa(_ctx(agent), {"acao": "resumo"})
    assert not res.ok and res.text.startswith("ainda não há planta da casa")
    assert "mapa_casa" not in reg.guidance()  # sem planta, o modelo nem fica sabendo dela


def test_mapa_casa_answers_from_the_demo_house(agent):
    reg = agent.tools
    reg.maps.create_demo()
    assert reg.tools["mapa_casa"].unavailable() is None and "`mapa_casa`" in reg.guidance()
    run = lambda **args: reg.run("mapa_casa", args, _ctx(agent))  # noqa: E731
    res = run(acao="onde", objeto="geladeira")
    assert res.ok and res.summary == "geladeira inox duplex → Cozinha"
    assert "geladeira inox duplex: Cozinha, na parede da direita de quem entra, logo na entrada" in res.text
    res = run(acao="onde", objeto="guarda-roupa")
    assert res.ok and "Quarto do Theo" in res.text and "Suíte" in res.text and "cesto" not in res.text
    res = run(acao="onde", objeto="cozinha")  # pergunta pelo cômodo: a resposta é o cômodo, não a "pia da cozinha"
    assert res.ok and res.summary == "Cozinha" and res.text.startswith("Cozinha (3.3 × 3.0 m, 10 m²). liga com Lavanderia, Sala.")
    res = run(acao="onde", objeto="unicórnio dourado")
    assert not res.ok and "não há “unicórnio dourado” na planta da casa. Não invente" in res.text
    assert not run(acao="onde").ok
    res = run(acao="comodo", comodo="quarto do theo")
    assert res.ok and res.text.startswith("Quarto do Theo (") and "liga com Corredor" in res.text
    res = run(acao="comodo", comodo="sótão")
    assert not res.ok and "Os que existem: Garagem, Jardim da frente, Sala" in res.text
    res = run(acao="resumo")
    assert res.ok and res.text.startswith("Casa de exemplo: 11 ambientes") and res.summary == "11 ambientes"
    guest = reg.run("mapa_casa", {"acao": "resumo"}, _ctx(agent, owner=False))
    assert not guest.ok and "recusado" in guest.text  # a planta da casa não é para uma visita


def test_mapa_casa_a_room_named_without_letters_matches_nothing(agent):
    """Um cômodo chamado "?!" no editor cabia em qualquer pergunta: "onde estão os óculos?" respondia com ele."""
    reg = agent.tools
    mid = reg.maps.create_demo()["id"]
    plan = reg.maps.get(mid)["plan"]
    plan["rooms"][0]["name"] = "?!"
    reg.maps.save_plan(mid, plan)
    res = reg.run("mapa_casa", {"acao": "onde", "objeto": "óculos escuros"}, _ctx(agent))
    assert not res.ok and "não há “óculos escuros” na planta" in res.text
    assert reg.run("mapa_casa", {"acao": "onde", "objeto": "geladeira"}, _ctx(agent)).summary == "geladeira inox duplex → Cozinha"


def test_mapa_casa_shows_the_plan_on_the_screen(agent):
    pytest.importorskip("PIL")
    reg = agent.tools
    reg.maps.create_demo()
    shown: list[dict] = []
    reg.announcers.append(shown.append)
    res = reg.run("mapa_casa", {"acao": "mostrar", "objeto": "geladeira"}, _ctx(agent))
    assert res.ok and res.text == "A planta da casa está na tela. Destaquei geladeira inox duplex, que fica em Cozinha."
    path = Path(reg.workspace) / res.data["file"]
    assert re.fullmatch(r"casa3d/planta-\d{8}-\d{6}-\d{3}(-\d+)?\.png", res.data["file"]) and path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    [card] = shown
    assert card["kind"] == "mostrar" and card["card"] == {"type": "imagem", "title": "Casa de exemplo", "image": f"/api/tools/files/{res.data['file']}"}
    first = path.read_bytes()
    again = reg.run("mapa_casa", {"acao": "onde", "objeto": "sofá", "mostrar": True}, _ctx(agent))
    assert again.ok and again.data["file"].startswith("casa3d/planta-") and len(shown) == 2
    # no mesmo segundo, cada cartão tem a sua imagem: o do sofá não apaga a da geladeira
    assert again.data["file"] != res.data["file"] and path.read_bytes() == first and (Path(reg.workspace) / again.data["file"]).is_file()


def test_mapa_casa_shows_the_floor_of_what_was_found(agent):
    """A imagem é de UM pavimento: num sobrado, a geladeira da cozinha de cima aparece destacada na planta de cima — no
    pavimento padrão (o primeiro, a garagem) o destaque ficava fora da imagem. O título do cartão diz qual pavimento é."""
    pil = pytest.importorskip("PIL.Image")
    reg = agent.tools
    mid = reg.maps.create_blank("Sobrado")["id"]
    reg.maps.save_plan(mid, {"name": "Sobrado", "levels": [{"id": "rua", "name": "Garagem", "elevation": 0}, {"id": "cima", "name": "Andar de cima", "elevation": 2.9}],
                             "rooms": [{"id": "garagem", "name": "Garagem", "type": "garagem", "level": "rua", "x": 0, "z": 0, "w": 3, "d": 5.5},
                                       {"id": "cozinha", "name": "Cozinha", "type": "cozinha", "level": "cima", "x": 0, "z": 0, "w": 3, "d": 3}],
                             "items": [{"id": "geladeira", "type": "geladeira", "label": "geladeira branca", "room": "cozinha", "x": 0.5, "z": 1.5, "w": 0.7, "d": 0.7, "h": 1.8}]})
    shown: list[dict] = []
    reg.announcers.append(shown.append)
    res = reg.run("mapa_casa", {"acao": "onde", "objeto": "geladeira", "mostrar": True}, _ctx(agent))
    assert res.ok and shown[-1]["card"]["title"] == "Sobrado — Andar de cima"
    import numpy as np

    rgb = np.asarray(pil.open(Path(reg.workspace) / res.data["file"]).convert("RGB")).astype(int)
    amber = int((np.abs(rgb - np.array([242, 193, 78])) < 14).all(axis=-1).sum())
    assert amber > 200  # o destaque está na imagem
    res = reg.run("mapa_casa", {"acao": "mostrar"}, _ctx(agent))  # sem objeto: o primeiro pavimento, e o título diz qual
    assert res.ok and shown[-1]["card"]["title"] == "Sobrado — Garagem"
    assert reg.maps.plan_png(mid, width=300, level="nao_existe")[:8] == b"\x89PNG\r\n\x1a\n"  # pavimento que não existe: o primeiro


def test_tool_selector_picks_mapa_casa():
    from brain.tools.select import pick_tools, wants_tools

    for said in ("onde fica a geladeira?", "em que cômodo está o aspirador?", "me mostra a planta da casa", "quantos quartos tem a casa?"):
        assert "mapa_casa" in wants_tools(said), said
    assert "mapa_casa" not in pick_tools("bom dia, tudo bem?")
