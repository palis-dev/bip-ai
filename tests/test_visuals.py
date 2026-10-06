"""Do JSON do painel para a especificação visual."""

import json

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("cv2")

from test_home import home  # noqa: E402,F401
from brain.web import panel_tools as pt, visuals  # noqa: E402


@pytest.fixture
def app_up(home):  # noqa: F811
    agent, bus, ctx, app, eng, lari = home
    agent.kb.add_fact(lari, "Lari adora manga", importance=3)
    agent.store.upsert_entity("Ana", relation="mãe")
    return agent, lari


def _types(spec):
    return [b["type"] for b in spec["blocks"]]


@pytest.mark.parametrize("v", ["grafo_relacoes", "memoria", "perfil", "emocoes", "sentimento", "evolucao", "conversas", "aparelhos", "parental", "corpo", "sistema"])
def test_todas_as_visoes_montam(app_up, v):
    spec = visuals.build(v)
    assert spec["title"] and spec["blocks"], v
    json.dumps(spec)  # só dado


def test_grafo_tem_nos_e_arestas(app_up):
    spec = visuals.build("grafo_relacoes")
    g = spec["blocks"][0]
    assert g["type"] == "graph" and {n["label"] for n in g["nodes"]} >= {"Leo", "Lari", "Ana"}
    assert any(n["group"] == "dono" for n in g["nodes"])


def test_pessoa_por_nome_e_busca(app_up):
    spec = visuals.build("pessoa", pessoa="lari")
    assert spec["title"] == "Lari" and "person" in _types(spec)
    assert "cards" in _types(visuals.build("busca", consulta="Lari"))
    with pytest.raises(pt.PanelError):
        visuals.build("pessoa", pessoa="Fulano Inexistente")


def test_automatico_e_blocos_do_modelo(app_up):
    spec = visuals.build(caminho="/api/brain/overview")
    assert spec["blocks"]
    with pytest.raises(pt.PanelError):
        visuals.build(caminho="/api/events")
    s = visuals.build(blocos=[{"type": "kpis", "items": [{"label": "x", "value": 1}]}, {"type": "script", "src": "x"}], titulo="Meu")
    assert _types(s) == ["kpis"] and s["title"] == "Meu"
    with pytest.raises(pt.PanelError):
        visuals.build("nao_existe")
