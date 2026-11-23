"""O Bip operando o próprio painel por voz: CRUD, desfazer, limites e catálogo."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("cv2")

from test_home import home  # noqa: E402,F401  (fixture)
from brain.web import panel_tools as pt  # noqa: E402
from brain.web.panel_tools import PanelOperator, check_request  # noqa: E402


@pytest.fixture
def op(home):  # noqa: F811
    agent, bus, ctx, app, eng, lari = home
    return PanelOperator(agent, publish=bus.publish), agent, lari


def test_bloqueios():
    assert check_request("POST", "/api/selfcode/proposals/x/approve")
    assert check_request("GET", "/api/events")
    assert check_request("GET", "/etc/passwd")
    assert check_request("GET", "/api/../x")
    assert check_request("GET", "/api/brain/overview") is None


def test_ler_qualquer_coisa(op):
    o, agent, _ = op
    r = o.run("GET", "/api/brain/overview")
    assert r["ok"] and isinstance(r["data"], dict)
    assert o.run("GET", "/api/family")["ok"]
    assert o.run("GET", "/api/profile")["ok"]
    assert not o.run("GET", "/api/selfcode/restart")["ok"]


def test_crud_de_fato_e_desfazer(op):
    o, agent, lari = op
    r = o.run("POST", "/api/brain/facts", {"text": "Lari adora jabuticaba", "about": "Lari", "importance": 3})
    assert r["ok"], r
    fid = r["data"]["fact"]["id"]
    assert "desfazer" in r["result"]
    e = o.run("PUT", f"/api/brain/facts/{fid}", {"text": "Lari adora manga"})
    assert e["ok"]
    nid = e["data"]["fact"]["id"]
    assert agent.store.get_fact(nid).text == "Lari adora manga"
    assert "desfeito" in o.undo(1)
    assert "Lari adora jabuticaba" in [f.text for f in agent.store.list_facts(limit=50)]
    cur = next(f for f in agent.store.list_facts(limit=50) if f.text == "Lari adora jabuticaba")
    assert o.run("DELETE", f"/api/brain/facts/{cur.id}")["ok"]
    assert agent.store.get_fact(cur.id) is None
    o.undo(1)  # recria
    assert any(f.text == "Lari adora jabuticaba" for f in agent.store.list_facts(limit=50))


def test_perfil_edita_e_volta(op):
    o, agent, _ = op
    before = agent.profile.to_dict()["traits"]["humor"]
    assert o.run("PUT", "/api/profile", {"traits": {"humor": 5}})["ok"]
    assert agent.profile.to_dict()["traits"]["humor"] == 5
    o.undo(1)
    assert agent.profile.to_dict()["traits"]["humor"] == before


def test_so_o_dono(op, monkeypatch):
    o, agent, lari = op
    cls = type(agent)
    state = {"who": lari, "unknown": False}
    monkeypatch.setattr(cls, "speaker", property(lambda self: state["who"]))
    monkeypatch.setattr(cls, "speaker_is_unknown", property(lambda self: state["unknown"]))
    assert not o.owner_speaking()
    state["who"] = agent.owner
    assert o.owner_speaking()
    state["unknown"] = True
    assert not o.owner_speaking()


def test_catalogo(op):
    o, *_ = op
    out = o.search("fatos memória")
    assert "/api/brain/facts" in out and "Dicas de corpo" in out
    assert "nenhuma" in o.search("zzzqqq")


def test_auditoria(op):
    o, *_ = op
    o.run("POST", "/api/brain/facts", {"text": "teste de auditoria", "about": "Lari"})
    log = o.audit_log()
    assert log and log[0]["method"] == "POST" and log[0]["undoable"]


# ------------------------------------------------------------------ pelas duas vozes
def _client_(app):
    from fastapi.testclient import TestClient
    from test_home import UA_IPHONE
    c = TestClient(app, headers={"User-Agent": UA_IPHONE})
    assert c.get("/").status_code == 200
    return c


def test_voz_do_aparelho_so_o_dono_mostra_e_edita(home):  # noqa: F811
    from test_home import _show, _vec
    agent, bus, ctx, app, eng, lari = home
    c = _client_(app)
    _show(c, eng, _vec(1))  # a Lari está na frente do aparelho
    r = c.post("/api/voice/tool", json={"name": "mostrar", "arguments": {"visao": "grafo_relacoes"}}).json()
    assert "recusado" in r["result"] and "visual" not in r
    r = c.post("/api/voice/tool", json={"name": "painel", "arguments": {"metodo": "POST", "caminho": "/api/brain/facts", "corpo": {"text": "Lari odeia chuva", "about": "Lari"}}}).json()
    assert "recusado" in r["result"]
    _show(c, eng, _vec(2))  # agora é o dono (Leo)
    r = c.post("/api/voice/tool", json={"name": "mostrar", "arguments": {"visao": "grafo_relacoes"}}).json()
    assert r["visual"]["blocks"][0]["type"] == "graph" and "Lari" in r["result"]
    r = c.post("/api/voice/tool", json={"name": "painel", "arguments": {"metodo": "POST", "caminho": "/api/brain/facts", "corpo": {"text": "Lari odeia chuva", "about": "Lari"}}}).json()
    assert "inserido" in r["result"] or "Lari odeia chuva" in r["result"]
    assert any(f.text == "Lari odeia chuva" for f in agent.store.list_facts(limit=50))
    assert "desfeito" in c.post("/api/voice/tool", json={"name": "desfazer", "arguments": {}}).json()["result"]
    assert not any(f.text == "Lari odeia chuva" for f in agent.store.list_facts(limit=50))
    assert c.post("/api/voice/tool", json={"name": "fechar_visual", "arguments": {}}).json()["close_visual"]


def test_painel_desligavel_e_ferramentas_na_sessao(home):  # noqa: F811
    from brain.sim.realtime import session_config, session_tools
    agent, *_ = home
    names = {t["name"] for t in session_tools(agent.s)}
    assert {"painel", "mostrar", "desfazer", "painel_buscar", "fechar_visual"} <= names
    off = agent.s.model_copy(update={"panel_voice": False})
    assert "painel" not in {t["name"] for t in session_tools(off)}
    assert {t["name"] for t in session_config(agent.s, "instr")["tools"]} >= {"mostrar"}


# ------------------------------------------------------------------ placas: o que a voz não alcança
def test_bloqueios_das_placas():
    bid = "5ce522750714"
    for method, path in (("PUT", "/api/boards/wifi"), ("GET", "/api/boards/wifi"), ("DELETE", "/api/boards/wifi"), ("POST", "/api/boards/usb/probe"),
                         ("POST", "/api/boards/usb/setup"), ("GET", "/api/boards/job"), ("POST", "/api/boards/job/cancel"), ("POST", f"/api/boards/{bid}/forget")):
        assert check_request(method, path), (method, path)
    assert check_request("GET", "/api/boards") is None and check_request("PUT", f"/api/boards/{bid}") is None
    # o caminho escrito de outro jeito chega à mesma rota no servidor: o bloqueio vale igual (para as rotas antigas também)
    for path in ("/api/boards/%77ifi", "/api/boards/./wifi", "/api/x/%2e%2e/boards/wifi", f"/api/boards/{bid}/%66orget", "/api/selfcode/./restart",
                 "/api/selfcode/%72estart", "/api/%65vents"):
        assert check_request("POST", path), path
    assert check_request("GET", "/api/brain/search?q=caf%C3%A9") is None  # % na consulta (e em nome de arquivo) continua valendo
    assert check_request("GET", "/api/tools/files/desenhos/gato%20azul.png") is None


def test_dicas_e_sinonimos_das_placas():
    for word in ("placa", "placas", "sensor", "sensores", "esp", "microcontrolador"):
        assert pt.SYNONYMS[word] == ("boards",), word
    hint = dict(pt.HINTS)["/api/boards"]
    assert "PUT /{id} corpo {name?, place?}" in hint and "DELETE" not in hint  # não existe DELETE de placa; esquecer é só no painel
