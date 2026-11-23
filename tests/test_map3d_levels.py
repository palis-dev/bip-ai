"""Casa 3D — pavimentos e escadas, o texto da escada sem corte e o "remontar sem custo".

O que a casa de três pavimentos do dono mostrou: a caixa da escada tem pé-direito duplo (o modelo escreve 5,5 m) e, somada, ela
empurrava o andar dos quartos para 8,7 m; a altura de cada escada era o chute do modelo (1,15; 2,1; 2,9 m), não a distância
até o piso de cima; e o rótulo da escada era cortado no meio da frase — justo onde ela diz para que lado vira. A casa daqui é
inventada (três pavimentos, uma escada externa e uma interna em L), e nenhum teste fala com modelo nenhum: o "remontar" roda
com um modelo de visão que falha se for chamado.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from brain.map3d import service as service_mod
from brain.map3d.errors import MapError
from brain.map3d.layout import apply_room_sketch, assemble, room_to_sketch
from brain.map3d.schema import DETAILS_MAX, LABEL_MAX, clip, normalize_plan, split_text
from brain.map3d.service import NO_SKETCHES, MapService

L_STAIR = ("Escada em L, com cerca de 1 m de largura útil e degraus de pedra clara. Quem vem da sala sobe junto à parede branca da "
           "direita; degraus em leque fazem a curva de 90° à esquerda. O lance seguinte sobe reto até o corredor dos quartos, com a "
           "parede verde à direita de quem sobe. A face voltada para a sala é branca, com um vão livre embaixo do lance.")


def ab(tipo: str, parede: str, posicao, leva_a: str | None = None, **kw) -> dict:
    return {"tipo": tipo, "parede": parede, "posicao": posicao, **({"leva_a": leva_a} if leva_a else {}), **kw}


def stair(altura, descricao: str = "escada reta de concreto", **kw) -> dict:
    return {"tipo": "escada", "descricao": descricao, "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.5, "largura": 1.0, "profundidade": 2.6,
            **({"altura": altura} if altura is not None else {}), **kw}


def sobrado() -> dict:
    """Três pavimentos: a rua (garagem fechada de 2,6 m, entrada aberta e a escada externa que sobe à varanda), o principal
    (sala e cozinha de 2,7 m, a varanda e a caixa da escada interna, de pé-direito duplo) e o dos quartos."""
    return {
        "nome": "Sobrado de teste",
        "pavimentos": [{"id": "rua", "nome": "Nível da rua"}, {"id": "principal", "nome": "Principal"}, {"id": "quartos", "nome": "Quartos"}],
        "percurso": ["entrada", "garagem", "entrada", "escada_ext", "varanda", "sala", "cozinha", "sala", "escada_int", "corredor", "quarto"],
        "comodos": [
            {"id": "entrada", "nome": "Entrada", "tipo": "outro", "externo": True, "pavimento": "rua", "largura": 4.0, "profundidade": 3.0,
             "aberturas": [ab("vao", "entrada", 0.5, "rua", e_entrada=True), ab("portao", "esquerda", 0.5, "garagem"), ab("portao", "fundo", 0.7, "escada_ext")]},
            {"id": "garagem", "nome": "Garagem", "tipo": "garagem", "externo": False, "pavimento": "rua", "largura": 3.0, "profundidade": 5.5,
             "pe_direito": 2.6, "entrada": {"de": "entrada"}, "aberturas": [ab("portao", "entrada", 0.5, "entrada", e_entrada=True)]},
            {"id": "escada_ext", "nome": "Escada de fora", "tipo": "escada", "externo": True, "pavimento": "rua", "largura": 2.0, "profundidade": 4.0,
             "entrada": {"de": "entrada"}, "aberturas": [ab("portao", "entrada", 0.3, "entrada", e_entrada=True), ab("vao", "fundo", 0.5, "varanda")],
             "moveis": [stair(2.1, "escada em L, vira à direita de quem sobe, degraus em leque na curva, da rua à varanda", largura=2.0, profundidade=3.6)]},
            {"id": "varanda", "nome": "Varanda", "tipo": "varanda", "externo": True, "pavimento": "principal", "largura": 3.0, "profundidade": 3.0,
             "entrada": {"de": "escada_ext"}, "aberturas": [ab("vao", "entrada", 0.5, "escada_ext", e_entrada=True), ab("porta", "fundo", 0.5, "sala")]},
            {"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "principal", "largura": 4.5, "profundidade": 5.0, "pe_direito": 2.7,
             "entrada": {"de": "varanda"},
             "aberturas": [ab("porta", "entrada", 0.5, "varanda", e_entrada=True), ab("vao", "esquerda", 0.5, "cozinha"), ab("vao", "fundo", 0.6, "escada_int")],
             "moveis": [stair(1.0, "o começo da escada dos quartos, visto da sala", parede="fundo", posicao=0.8, largura=1.0, profundidade=0.8),
                        {"tipo": "sofa", "descricao": "sofá cinza", "parede": "direita", "posicao": 0.5, "largura": 2.2}]},
            {"id": "cozinha", "nome": "Cozinha", "tipo": "cozinha", "pavimento": "principal", "largura": 3.0, "profundidade": 3.5, "pe_direito": 2.7,
             "entrada": {"de": "sala"}, "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True)]},
            {"id": "escada_int", "nome": "Escada dos quartos", "tipo": "escada", "pavimento": "principal", "largura": 3.6, "profundidade": 2.0,
             "pe_direito": 5.5, "entrada": {"de": "sala"},
             "aberturas": [ab("vao", "entrada", 0.5, "sala", e_entrada=True), ab("vao", "esquerda", 0.7, "corredor")],
             "moveis": [stair(2.9, L_STAIR, largura=3.6, profundidade=2.0),
                        {"tipo": "quadro", "descricao": "quadro no alto da parede verde", "parede": "fundo", "posicao": 0.8, "altura_do_chao": 3.8}]},
            {"id": "corredor", "nome": "Corredor de cima", "tipo": "corredor", "pavimento": "quartos", "largura": 3.0, "profundidade": 1.2, "pe_direito": 2.65,
             "entrada": {"de": "escada_int"}, "aberturas": [ab("vao", "entrada", 0.5, "escada_int", e_entrada=True), ab("porta", "fundo", 0.5, "quarto")]},
            {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "quartos", "largura": 3.5, "profundidade": 3.5, "pe_direito": 2.7,
             "entrada": {"de": "corredor"}, "aberturas": [ab("porta", "entrada", 0.5, "corredor", e_entrada=True)],
             "moveis": [stair(1.4, "escada de mão encostada na parede", parede="direita", posicao=0.5, largura=0.5, profundidade=0.2)]},
        ],
    }


def by_id(rows: list[dict]) -> dict[str, dict]:
    return {r["id"]: r for r in rows}


def stairs(plan: dict) -> dict[str, dict]:
    return {it["room"]: it for it in plan["items"] if it["type"] == "escada"}


# =============================================================================== pavimentos
def test_each_floor_sits_on_the_typical_ceiling_of_the_one_below():
    """O andar de cima fica sobre o pé-direito TÍPICO do de baixo (a mediana dos cômodos fechados, sem caixa de escada nem
    pé-direito duplo) mais a laje de 0,2 m — a caixa de escada de 5,5 m não empurra o andar dos quartos para o céu."""
    plan = assemble(sobrado())
    assert [(lv["id"], lv["elevation"]) for lv in plan["levels"]] == [("rua", 0.0), ("principal", 2.8), ("quartos", 5.7)]
    # a garagem fechada (2,6 m) é o pé-direito da rua: a entrada aberta e a escada de fora não contam
    assert plan == normalize_plan(plan)


def test_double_heights_and_open_floors_do_not_set_the_floor_above():
    sk = sobrado()
    rooms = by_id(sk["comodos"])
    rooms["sala"]["pe_direito"] = 5.2  # a sala de pé-direito duplo também não conta: sobra a cozinha (2,7 m)
    rooms["cozinha"]["pe_direito"] = 2.9
    rooms["garagem"]["externo"] = True  # garagem aberta: a rua não tem cômodo fechado — vale o padrão (2,7 m)
    plan = assemble(sk)
    assert [lv["elevation"] for lv in plan["levels"]] == [0.0, 2.9, 6.0]
    assert by_id(plan["rooms"])["sala"]["h"] == 5.2  # o pé-direito duplo da sala fica (só a caixa de escada é ajustada)


def test_the_stair_box_keeps_the_ceiling_of_its_floor():
    """A caixa de escada mais alta que o típico do pavimento fica com o típico: a escada atravessa o teto até o piso de cima
    (o vão no piso de cima é o desenho que abre). Uma caixa mais baixa que o típico fica como foi dita."""
    sk = sobrado()
    plan = assemble(sk)
    rooms = by_id(plan["rooms"])
    assert rooms["escada_int"]["h"] == 2.7 and rooms["escada_ext"]["h"] == 2.6  # 5,5 m → 2,7; sem pé-direito dito (2,7) → 2,6 da rua
    quadro = next(it for it in plan["items"] if it["type"] == "quadro")
    # o quadro "a 3,8 m" fica inteiro dentro da caixa: o topo dele não fura o teto (e a laje) que a caixa ganhou
    assert quadro["room"] == "escada_int" and quadro["y"] + quadro["h"] <= rooms["escada_int"]["h"] + 1e-6 and quadro["y"] > 1.5
    by_id(sk["comodos"])["escada_int"]["pe_direito"] = 2.4
    assert by_id(assemble(sk)["rooms"])["escada_int"]["h"] == 2.4


# =============================================================================== a altura de cada escada
def test_each_stair_climbs_to_the_floor_above():
    """A altura de uma escada é a distância do piso do pavimento dela ao piso do de cima — o modelo só chuta. A externa (da rua
    à varanda) segue a mesma regra. Um pedaço de escada (menos de 40% do andar: os degraus para a área de serviço) fica como foi
    dito; "o começo da escada" visto da sala é a escada da caixa contada de novo e sai (tests/test_map3d_stairs.py); no último
    pavimento, não há o que subir: fica a altura dita."""
    sk = sobrado()
    by_id(sk["comodos"])["cozinha"]["moveis"] = [stair(1.0, "dois degraus para a área de serviço", parede="esquerda", posicao=0.5, largura=1.0, profundidade=0.6)]
    plan = assemble(sk)
    got = stairs(plan)
    assert got["escada_ext"]["h"] == 2.8  # da rua (0) ao principal (2,8): o modelo disse 2,1
    assert got["escada_int"]["h"] == 2.9  # do principal (2,8) aos quartos (5,7)
    assert got["cozinha"]["h"] == 1.0  # 1,0 < 40% de 2,9: é um pedaço, fica
    assert "sala" not in got and any("Sala: a escada “o começo da escada dos quartos" in w for w in plan["meta"]["warnings"])
    assert got["quarto"]["h"] == 1.4  # nos quartos não há pavimento acima


@pytest.mark.parametrize("said, want", [(None, 2.9), ("", 2.9), ("alta", 2.9), (0, 2.9), (1.15, 1.15), (1.17, 2.9), (2.0, 2.9), (4.5, 2.9), ("1,0", 1.0)])
def test_stair_height_rule(said, want):
    sk = sobrado()
    by_id(sk["comodos"])["escada_int"]["moveis"][0] = stair(said, L_STAIR, largura=3.6, profundidade=2.0)
    assert stairs(assemble(sk))["escada_int"]["h"] == pytest.approx(want)


def test_a_stair_redone_by_the_model_follows_the_same_rules():
    """Reanalisar ou ajustar a caixa da escada pelo modelo: o croqui novo passa pelas mesmas regras (o pé-direito volta ao do
    pavimento e a escada sobe até o piso de cima)."""
    plan = assemble(sobrado())
    sketch = room_to_sketch(plan, "escada_int")
    sketch["pe_direito"] = 5.5
    for m in sketch["moveis"]:
        if m["tipo"] == "escada":
            m["altura"] = 2.2
    redone = apply_room_sketch(plan, "escada_int", sketch)
    assert by_id(redone["rooms"])["escada_int"]["h"] == 2.7 and stairs(redone)["escada_int"]["h"] == 2.9
    # ida e volta pelo croqui sem mudança: a caixa, a escada e o texto dela ficam como estavam
    again = apply_room_sketch(plan, "escada_int", room_to_sketch(plan, "escada_int"))
    assert by_id(again["rooms"]) == by_id(plan["rooms"]) and again["levels"] == plan["levels"]
    keys = ("w", "d", "h", "label", "details", "rot")
    assert {k: stairs(again)["escada_int"][k] for k in keys} == {k: stairs(plan)["escada_int"][k] for k in keys}
    assert (stairs(again)["escada_int"]["x"], stairs(again)["escada_int"]["z"]) == pytest.approx((stairs(plan)["escada_int"]["x"], stairs(plan)["escada_int"]["z"]), abs=0.02)


# =============================================================================== o texto da escada, sem corte
def test_the_stair_description_reaches_the_item_without_a_cut():
    """O desenho 3D lê a forma e o lado da escada no texto do móvel (rótulo + detalhes). A descrição longa do modelo chega
    inteira: o rótulo termina numa frase inteira e o resto segue nos detalhes — "à esquerda" não vira "à esq"."""
    it = stairs(assemble(sobrado()))["escada_int"]
    assert len(it["label"]) <= LABEL_MAX and len(it["details"]) <= DETAILS_MAX
    assert it["label"].endswith((".", ";")) and f"{it['label']} {it['details']}" == L_STAIR and "em L" in it["label"]
    assert "degraus em leque fazem a curva de 90° à esquerda" in it["details"]  # a oração do giro inteira, num lugar só
    ext = stairs(assemble(sobrado()))["escada_ext"]  # a descrição curta, como o prompt pede: forma e giro no começo
    assert ext["label"] == "escada em L, vira à direita de quem sobe, degraus em leque na curva, da rua à varanda" and ext["details"] == ""


def test_long_text_is_cut_between_sentences_or_words():
    head, rest = split_text(L_STAIR, LABEL_MAX)
    assert len(head) <= LABEL_MAX and head.endswith(";") and f"{head} {rest}" == L_STAIR  # o último fim de frase ou de oração que cabe
    # o detalhe longo: o que cabe até o último fim de frase ou oração — num caso da casa do dono, a curva vinha depois de um ";"
    tail = ("O primeiro lance sobe rente à parede branca da direita, com a lateral esquerda aberta para a sala. Os degraus têm espelhos fechados "
            "e bordas ligeiramente salientes. No alto do trecho visível, os degraus mudam de direção para a esquerda, junto à superfície verde "
            "do fundo; vê-se parte de um guarda-corpo de vidro.")
    assert clip(tail, DETAILS_MAX).endswith("mudam de direção para a esquerda, junto à superfície verde do fundo;")
    # a primeira frase curta demais (menos de 40% do limite) não vira o rótulo inteiro: o corte vai entre palavras
    head, rest = split_text("Escada reta. " + "degraus de madeira clara " * 10, LABEL_MAX)
    assert len(head) > 0.4 * LABEL_MAX and f"{head} {rest}" == " ".join(("Escada reta. " + "degraus de madeira clara " * 10).split())
    # uma frase só, maior que o rótulo: o corte cai entre duas palavras, e nada se perde na emenda
    one = "escada em caracol de ferro preto com corrimão de madeira " * 4 + "que vira à direita de quem sobe"
    head, rest = split_text(one, LABEL_MAX)
    assert len(head) <= LABEL_MAX and not head.endswith(" ") and f"{head} {rest}" == " ".join(one.split())
    assert one.split()[len(head.split()) - 1] == head.split()[-1]  # a última palavra do rótulo está inteira
    assert split_text("curta", LABEL_MAX) == ("curta", "") and split_text("x" * 200, 160) == ("x" * 160, "x" * 40)
    assert clip(None, 10) == "" and clip("  a   b  ", 10) == "a b"


def test_the_saved_plan_never_cuts_a_word_in_half():
    """A planta gravada (o editor, um croqui antigo) também corta rótulo e detalhes entre palavras — e normalizar de novo não muda."""
    plan = normalize_plan({"rooms": [{"id": "sala"}], "items": [{"room": "sala", "type": "escada", "label": L_STAIR, "details": L_STAIR * 2}]})
    it = plan["items"][0]
    assert L_STAIR.startswith(it["label"]) and L_STAIR[len(it["label"])] in " ."
    assert len(it["details"]) <= DETAILS_MAX and (L_STAIR * 2).startswith(it["details"]) and normalize_plan(plan) == plan


# =============================================================================== remontar sem custo
class NoModel:
    """A fábrica de modelo de visão do serviço: no remontar, NADA pode chamá-la."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, _settings):
        self.calls += 1
        raise AssertionError("o remontar perguntou ao modelo de visão")


def _house_with_sketches(svc: MapService, *, failed: tuple[str, ...] = (), missing: tuple[str, ...] = ()) -> str:
    """Uma casa já analisada: o roteiro e os croquis em analise/, uma planta velha (com um aviso que não vale mais) e sem vídeo."""
    mid = svc.create_blank("Sobrado")["id"]
    folder = svc.root / mid
    sk = sobrado()
    outline = {"nome": "Sobrado do roteiro", "resumo": "Casa de três pavimentos.", "pavimentos": sk["pavimentos"], "percurso": sk["percurso"],
               "comodos": [{"id": r["id"], "nome": r["nome"], "tipo": r["tipo"], "pavimento": r["pavimento"], "externo": r.get("externo"),
                            "entrada": r.get("entrada") or {"de": "rua", "como": "porta"}, "trechos": [], "vizinhos": [], "obs": ""} for r in sk["comodos"]]}
    (folder / "analise").mkdir()
    (folder / "analise" / "roteiro.json").write_text(json.dumps(outline, ensure_ascii=False), encoding="utf-8")
    for r in sk["comodos"]:
        if r["id"] in missing:
            continue
        data = {**r, "_falhou": True, "moveis": []} if r["id"] in failed else r
        (folder / "analise" / f"comodo-{r['id']}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    old = assemble(sk)
    old["meta"]["warnings"] = ["aviso velho que a montagem de agora não daria"]
    old["meta"].update({"model": "gpt-6.2-astra", "source": "passeio.mov"})
    svc.save_plan(mid, old)  # (a primeira versão, a casa em branco, vai para o histórico)
    (folder / "plan.json").write_text(json.dumps(normalize_plan(old), ensure_ascii=False), encoding="utf-8")  # com o meta da análise
    meta = json.loads((folder / "meta.json").read_text())
    meta["analysis"] = {"provider": "openai", "model": "gpt-6.2-astra", "frames": 240, "input_tokens": 1000, "output_tokens": 500, "cost": 0.5, "warnings": 1}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (folder / "transcricao.json").write_text(json.dumps({"engine": "openai", "segments": [], "completa": False}), encoding="utf-8")
    return mid


@pytest.fixture
def remount(settings, tmp_path, monkeypatch):
    """O serviço com um modelo de visão que falha se for chamado — e a narração, o vídeo e os clientes dos SDKs também."""
    import openai

    from brain.map3d import transcribe as stt, video as videomod

    def never(what):
        def boom(*_a, **_k):
            raise AssertionError(f"o remontar chamou {what}")
        return boom

    monkeypatch.setattr(stt, "transcribe", never("a transcrição"))
    monkeypatch.setattr(videomod, "probe", never("o leitor de vídeo"))
    monkeypatch.setattr(videomod, "select_keyframes", never("os quadros"))
    monkeypatch.setattr(openai, "OpenAI", never("o cliente da OpenAI"))
    settings.map3d_stt = "off"
    model = NoModel()
    events: list = []
    svc = MapService(settings, tmp_path / "casa3d", publish=lambda kind, data, keep=True: events.append((kind, data)), vision_factory=model)
    svc.model, svc.events = model, events
    return svc


def test_remount_rebuilds_the_plan_from_the_saved_sketches_at_no_cost(remount):
    svc = remount
    mid = _house_with_sketches(svc, failed=("cozinha",))
    folder = svc.root / mid
    history = svc.get(mid)["history"]
    narration = (folder / "transcricao.json").read_bytes()
    job = svc.analyze(mid, redo="montagem")
    assert job["kind"] == "analise" and job["redo"] == "montagem"
    job = svc.wait(30)
    assert job["status"] == "pronto", job
    assert svc.model.calls == 0 and job["usage"]["input_tokens"] == job["usage"]["output_tokens"] == 0  # custo zero
    assert all(s["state"] == "feito" for s in job["stages"]) and job["log"][-1]["text"].startswith("planta remontada sem custo")
    got = svc.get(mid)
    plan, meta = got["plan"], got["meta"]
    assert got["history"] == history + 1  # a versão de antes foi para o histórico
    assert [lv["elevation"] for lv in plan["levels"]] == [0.0, 2.8, 5.7] and stairs(plan)["escada_int"]["h"] == 2.9
    # os avisos são os da montagem de agora (o velho saiu); a cozinha que falhou entrou vazia, com o aviso da análise
    warnings = plan["meta"]["warnings"]
    assert "aviso velho que a montagem de agora não daria" not in warnings
    assert warnings[0] == "Cozinha: o modelo não conseguiu descrever este ambiente — ele entrou vazio; use “Reanalisar” ou monte no editor."
    assert plan["meta"]["model"] == "gpt-6.2-astra" and plan["meta"]["source"] == "passeio.mov"  # quem descreveu continua sendo o modelo de antes
    assert meta["status"] == "pronto" and meta["analysis"]["input_tokens"] == 1000 and meta["analysis"]["warnings"] == len(warnings)
    assert meta["analysis"]["reassembled"] > 0 and meta["name"] == plan["name"] == "Sobrado de teste"  # o nome dado fica (não o do roteiro)
    assert (folder / "transcricao.json").read_bytes() == narration  # a narração nem foi olhada
    assert svc.undo(mid)["meta"]["warnings"] == ["aviso velho que a montagem de agora não daria"]  # e dá para voltar


def test_remount_without_sketches_says_why(remount):
    svc = remount
    blank = svc.create_blank("Desenhada à mão")["id"]
    with pytest.raises(MapError) as err:
        svc.analyze(blank, redo="montagem")
    assert str(err.value) == NO_SKETCHES and svc.job() is None
    demo = svc.create_demo()["id"]
    with pytest.raises(MapError, match="croquis do modelo"):
        svc.analyze(demo, redo="montagem")


def test_remount_of_a_half_analysed_house_and_in_local_only(remount):
    """O cômodo que a análise não chegou a descrever entra vazio, avisando; e o remontar vale até no perfil "só local" (nada sai)."""
    svc = remount
    mid = _house_with_sketches(svc, missing=("quarto",))
    svc.cloud_allowed = lambda: False
    svc.analyze(mid, redo="montagem")
    assert svc.wait(30)["status"] == "pronto" and svc.model.calls == 0
    plan = svc.get(mid)["plan"]
    assert any(w.startswith("Quarto: este ambiente ainda não foi descrito pelo modelo") for w in plan["meta"]["warnings"])
    assert not [it for it in plan["items"] if it["room"] == "quarto"]


def test_remount_that_fails_keeps_the_house(remount, monkeypatch):
    """Um remontar que dá erro não marca a casa como estragada: a planta de antes continua valendo."""
    from brain.map3d import layout as layout_mod

    svc = remount
    mid = _house_with_sketches(svc)
    before = svc.get(mid)["plan"]
    monkeypatch.setattr(layout_mod, "assemble", lambda _sk: (_ for _ in ()).throw(MapError("croqui ilegível")))
    svc.analyze(mid, redo="montagem")
    job = svc.wait(30)
    assert job["status"] == "erro" and job["error"] == "croqui ilegível"
    got = svc.get(mid)
    assert got["meta"]["status"] == "pronto" and got["meta"]["error"] is None and got["plan"] == before


def test_remount_route(remount):
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from brain.map3d.api import install_map3d

    svc = remount
    app = FastAPI()
    install_map3d(app, lambda: svc)
    client = TestClient(app)
    mid = _house_with_sketches(svc)
    job = client.post(f"/api/casa3d/maps/{mid}/analyze", json={"redo": "montagem"}).json()["job"]
    assert job["redo"] == "montagem" and svc.wait(30)["status"] == "pronto" and svc.model.calls == 0
    blank = svc.create_blank()["id"]
    r = client.post(f"/api/casa3d/maps/{blank}/analyze", json={"redo": "montagem"})
    assert r.status_code == 400 and r.json() == {"detail": NO_SKETCHES, "code": "invalido"}


def test_remount_waits_for_a_running_job(remount):
    """Só um trabalho por vez, como os outros: o remontar não atropela uma análise em andamento."""
    from brain.map3d.service import Busy

    svc = remount
    mid = _house_with_sketches(svc)
    gate = threading.Event()
    svc._start("ajuste", mid, lambda: gate.wait(10))
    try:
        with pytest.raises(Busy):
            svc.analyze(mid, redo="montagem")
    finally:
        gate.set()
    svc.wait(10)


def test_status_says_when_the_analysis_stays_home(settings, monkeypatch):
    """A tela não pode chamar de nuvem o que é local: `vision.local` diz se o servidor de visão é da rede de casa (e não um
    modelo `:cloud` do Ollama, que roda na nuvem mesmo pedido ao daemon local)."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    s = settings.model_copy(update={"openai_api_key": "sk-teste", "anthropic_api_key": None, "map3d_provider": "openai", "map3d_stt": "off",
                                    "map3d_base_url": None, "cloud_base_url": None})
    assert MapService(s, Path("/nao/existe")).status()["vision"]["local"] is False
    home = s.model_copy(update={"map3d_base_url": "http://192.168.0.20:8000/v1"})
    assert MapService(home, Path("/nao/existe")).status()["vision"]["local"] is True
    ollama_cloud = home.model_copy(update={"map3d_base_url": "http://localhost:11434/v1", "map3d_model": "qwen3.5:cloud"})
    svc = MapService(ollama_cloud, Path("/nao/existe"))
    assert svc.status()["vision"]["local"] is False and svc._vision_leaves() is True
    svc.cloud_allowed = lambda: False
    assert svc.status()["vision"]["available"] is False  # no "só local", o modelo :cloud não analisa
    assert service_mod.cloud_model("gpt-oss:120b-cloud") and not service_mod.cloud_model("qwen2.5vl:7b")


def test_the_room_request_names_the_floors(settings, tmp_path):
    """Com mais de um pavimento, o pedido de cada cômodo lista os pavimentos (de baixo para cima) e diz em qual cada cômodo
    fica — é com isso que o modelo escreve "do principal ao andar dos quartos" na escada."""
    from brain.map3d.analyst import ROOM_SYSTEM, HouseAnalyst
    from brain.map3d.vision import FakeVision

    sk = sobrado()
    outline = {"pavimentos": sk["pavimentos"], "percurso": sk["percurso"],
               "comodos": [{"id": r["id"], "nome": r["nome"], "tipo": r["tipo"], "pavimento": r["pavimento"], "externo": r.get("externo"),
                            "entrada": r.get("entrada") or {"de": "rua"}, "trechos": []} for r in sk["comodos"]]}
    vision = FakeVision(script=[{"largura": 3.6, "profundidade": 2.0}])
    HouseAnalyst(vision, settings, tmp_path, [], []).room(outline, outline["comodos"][6])
    head = vision.calls[0]["parts"][0]["text"]
    assert vision.calls[0]["system"] == ROOM_SYSTEM
    assert head.startswith("Pavimentos, de baixo para cima: rua — Nível da rua; principal — Principal; quartos — Quartos.\n")
    assert "- escada_int — Escada dos quartos — escada — pavimento principal" in head and "- corredor — Corredor de cima — corredor — pavimento quartos" in head
    single = {**outline, "pavimentos": [{"id": "terreo", "nome": "Térreo"}]}  # um pavimento só: o pedido fica como sempre foi
    vision = FakeVision(script=[{"largura": 3.0}])
    HouseAnalyst(vision, settings, tmp_path, [], []).room(single, single["comodos"][4])
    assert "Pavimentos" not in vision.calls[0]["parts"][0]["text"] and "— pavimento" not in vision.calls[0]["parts"][0]["text"]
