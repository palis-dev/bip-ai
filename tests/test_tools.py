"""As ferramentas do Bip: registro e permissões, internet (com rede falsa), utilidades, casa, e o laço de ferramentas do
cérebro de texto. Nenhum teste toca a internet de verdade nem o computador."""

import json
from pathlib import Path
import time

import httpx
import pytest

from brain.cli import build_fake_agent
from brain.llm.client import FakeChatClient
from brain.tools import ToolContext, build_tools
from brain.tools import web as webmod
from brain.tools.basic import safe_eval
from brain.tools.loop import chat_with_tools, parse_inline_calls


@pytest.fixture
def agent(settings, tmp_path):
    settings.tools_enabled = True
    a = build_fake_agent(settings, "ferramentas")
    yield a
    if a.tools is not None:
        a.tools.reminders.stop()
        a.tools.close()
    a.store.close()


def ctx(agent, **kw):
    with agent.lock:
        return ToolContext.from_agent(agent, **kw)


def owner_ctx(agent, **kw):
    c = ctx(agent, **kw)
    c.speaker, c.unknown = agent.owner, False
    return c


def guest_ctx(agent, **kw):  # ninguém reconhecido (visita)
    c = ctx(agent, **kw)
    c.speaker, c.unknown = None, True
    return c


# =============================================================================== registro e permissões
def test_levels_enable_and_unavailable(agent):
    reg = agent.tools
    assert "pesquisar" in reg.tools and "calcular" in reg.tools and "lembrete" in reg.tools
    assert "executar_comando" not in reg.tools  # controle do computador desligado por padrão
    assert reg.allowed("calcular", guest_ctx(agent))[0]  # livre: até uma visita
    # desenhar precisa da chave
    assert reg.describe("gerar_imagem")["unavailable"]
    # nível "dono"
    reg.tools["calcular"].level = "dono"
    ok, why = reg.allowed("calcular", guest_ctx(agent))
    assert not ok and "Leo" in why
    assert reg.allowed("calcular", owner_ctx(agent))[0]
    reg.tools["calcular"].level = "livre"
    # desligar no painel
    reg.set_permission("calcular", enabled=False)
    assert not reg.allowed("calcular", owner_ctx(agent))[0]
    reg.set_permission("calcular", enabled=True, level="casa")
    assert reg.level("calcular") == "casa"
    assert not reg.allowed("calcular", guest_ctx(agent))[0]  # casa: só quem ele conhece
    assert reg.allowed("calcular", owner_ctx(agent))[0]


def test_web_then_strong_tool_waits_for_a_person(agent):
    reg = agent.tools
    reg.set_permission("arquivos", level="livre")
    c = owner_ctx(agent, channel="notebook")
    reg.note_human("notebook")
    assert not reg.tainted("notebook")
    reg.note_web("notebook")  # leu a internet
    assert reg.tainted("notebook")
    out = reg.run("arquivos", {"acao": "escrever", "caminho": "x.txt", "conteudo": "oi"}, c)
    assert not out.ok and ("confirme" in out.text.lower() or "nova fala" in out.text.lower() or "ainda não" in out.text)
    reg.note_human("notebook")  # uma pessoa falou de novo
    assert reg.run("arquivos", {"acao": "escrever", "caminho": "x.txt", "conteudo": "oi"}, c).ok


def test_no_arbitrary_execution_tools(agent):
    # o Bip não roda comandos nem código do sistema (fora do escopo deste build)
    assert "executar_comando" not in agent.tools.tools and "rodar_python" not in agent.tools.tools
    assert "arquivos" in agent.tools.tools and agent.tools.level("arquivos") == "casa"


# =============================================================================== utilidades
def test_calcular_e_agora(agent):
    assert safe_eval("15% de 240") == 36
    out = agent.tools.run("calcular", {"expressao": "(2+3)*4"}, ctx(agent))
    assert out.ok and out.data["value"] == 20 and "= 20" in out.text
    assert not agent.tools.run("calcular", {"expressao": "import os"}, ctx(agent)).ok
    now = agent.tools.run("agora", {"ate": "25/12"}, ctx(agent))
    assert now.ok and ("dias" in now.text or "dia" in now.text)


# =============================================================================== casa
def test_lembrete_dispara_e_lista(agent):
    reg = agent.tools
    fired = []
    reg.announcers.append(lambda p: fired.append(p))
    out = reg.run("lembrete", {"texto": "tirar o bolo", "em_segundos": 1}, owner_ctx(agent))
    assert out.ok and "bolo" in out.text
    assert reg.run("lembretes", {}, ctx(agent)).text.count("bolo") == 1
    reg.reminders.tick(now=time.time() + 2)
    assert any("bolo" in p.get("text", "") for p in fired)
    assert "nenhum" in reg.run("lembretes", {}, ctx(agent)).text.lower()


def test_listas_da_casa(agent):
    reg = agent.tools
    reg.run("lista", {"acao": "adicionar", "nome": "compras", "itens": ["leite", "pão", "café"]}, ctx(agent))
    out = reg.run("lista", {"acao": "ver", "nome": "compras"}, ctx(agent))
    assert "leite" in out.text and out.data["list"]["items"]
    reg.run("lista", {"acao": "marcar", "nome": "compras", "itens": ["leite"]}, ctx(agent))
    lst = reg.lists.get("compras")
    assert next(i for i in lst["items"] if i["text"] == "leite")["done"]
    reg.run("lista", {"acao": "remover", "nome": "compras", "itens": ["pão"]}, ctx(agent))
    assert not any(i["text"] == "pão" for i in reg.lists.get("compras")["items"])


def test_avisar_e_mostrar(agent):
    reg = agent.tools
    seen = []
    reg.announcers.append(lambda p: seen.append(p))
    reg.run("avisar", {"mensagem": "o jantar está pronto", "para": "todos"}, owner_ctx(agent))
    reg.run("mostrar", {"titulo": "Receita", "itens": ["2 ovos", "farinha"]}, owner_ctx(agent))
    kinds = [p["kind"] for p in seen]
    assert "aviso" in kinds and "mostrar" in kinds
    card = next(p for p in seen if p["kind"] == "mostrar")["card"]
    assert card["items"] == ["2 ovos", "farinha"]


# =============================================================================== internet (rede falsa)
@pytest.fixture
def fake_net(monkeypatch):
    routes: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        for key, resp in routes.items():
            if key in host or key in str(request.url):
                return resp() if callable(resp) else resp
        return httpx.Response(404, text="não encontrado")

    monkeypatch.setattr(webmod, "_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(webmod, "_resolve", lambda host: ["93.184.216.34"])  # nunca resolve de verdade
    return routes


def test_pesquisar_ddg_e_privacidade(agent, fake_net, monkeypatch):
    monkeypatch.setattr(agent.s, "openai_api_key", None)
    html = """<div class="result"><a class="result__a" href="https://exemplo.com/a">Astronomia 2026</a>
              <div class="result__snippet">eclipse em março</div></div>"""
    fake_net["duckduckgo.com"] = httpx.Response(200, text=html)
    out = agent.tools.run("pesquisar", {"consulta": "eclipse 2026"}, ctx(agent))
    assert out.ok and "exemplo.com" in out.text and "não confiáveis" in out.text
    assert out.data["provider"] == "duckduckgo"
    # dado pessoal é barrado antes de sair
    bad = agent.tools.run("pesquisar", {"consulta": "meu cpf é 123.456.789-00"}, ctx(agent))
    assert not bad.ok and "recusada" in bad.text


def test_abrir_pagina_le_texto_e_bloqueia_rede_local(agent, fake_net):
    page = "<html><head><title>Receita</title></head><body><article><h1>Bolo</h1><p>Misture tudo e asse.</p></article></body></html>"
    fake_net["exemplo.com"] = httpx.Response(200, text=page, headers={"content-type": "text/html"})
    out = agent.tools.run("abrir_pagina", {"url": "https://exemplo.com/bolo"}, ctx(agent))
    assert out.ok and "Misture tudo" in out.text and out.data["title"] == "Receita"
    local = agent.tools.run("abrir_pagina", {"url": "http://192.168.0.1/admin"}, ctx(agent))
    assert not local.ok and "rede de casa" in local.text


def test_clima_e_cotacao(agent, fake_net):
    fake_net["geocoding-api.open-meteo.com"] = httpx.Response(200, json={"results": [{"name": "Belo Horizonte", "admin1": "MG", "latitude": -19.9, "longitude": -43.9}]})
    fake_net["api.open-meteo.com"] = httpx.Response(200, json={
        "current": {"temperature_2m": 24.0, "apparent_temperature": 25.0, "relative_humidity_2m": 60, "weather_code": 2, "wind_speed_10m": 8},
        "daily": {"time": ["2026-10-07", "2026-10-08"], "weather_code": [2, 61], "temperature_2m_min": [17, 16], "temperature_2m_max": [28, 24],
                  "precipitation_probability_max": [10, 80], "uv_index_max": [9, 6]}})
    out = agent.tools.run("clima", {"cidade": "BH"}, ctx(agent))
    assert out.ok and "Belo Horizonte" in out.text and "24.0°C" in out.text and out.data["card"]["days"]
    assert agent.tools.state.get("cidade") == "Belo Horizonte"  # aprendeu a cidade da casa

    fake_net["economia.awesomeapi.com.br"] = httpx.Response(200, json={
        "USDBRL": {"code": "USD", "codein": "BRL", "name": "Dólar/Real", "bid": "5.40", "pctChange": "-0.5", "create_date": "2026-10-07 10:00:00"}})
    c = agent.tools.run("cotacao", {"moedas": "USD"}, ctx(agent))
    assert c.ok and "Dólar" in c.text and c.data["rows"][0]["valor"] == 5.40


def test_wikipedia(agent, fake_net):
    fake_net["/w/api.php"] = httpx.Response(200, json=["Marte", ["Marte"], [""], ["https://pt.wikipedia.org/wiki/Marte"]])
    fake_net["/page/summary/"] = httpx.Response(200, json={"title": "Marte", "extract": "Marte é o quarto planeta do Sistema Solar.",
                                                           "content_urls": {"desktop": {"page": "https://pt.wikipedia.org/wiki/Marte"}}})
    out = agent.tools.run("wikipedia", {"assunto": "Marte"}, ctx(agent))
    assert out.ok and "quarto planeta" in out.text and out.data["card"]["title"] == "Marte"


# =============================================================================== o laço de ferramentas do cérebro de texto
def test_parse_inline_calls():
    calls = parse_inline_calls('ok <tool_call>{"name": "calcular", "arguments": {"expressao": "2+2"}}</tool_call>', {"calcular"})
    assert calls and calls[0]["name"] == "calcular" and json.loads(calls[0]["arguments"])["expressao"] == "2+2"
    assert parse_inline_calls('<tool_call>{"name": "x"}</tool_call>', {"calcular"}) == []


def test_chat_with_tools_executes_then_answers(agent):
    # 1ª resposta do modelo: pede a ferramenta; 2ª: responde com o resultado
    client = FakeChatClient(queue=[{"tool_calls": [{"name": "calcular", "arguments": {"expressao": "12*12"}}]},
                            "[feliz] São 144!"])
    client.supports_tools = True
    res, used = chat_with_tools(client, [{"role": "system", "content": "oi"}, {"role": "user", "content": "quanto é 12 vezes 12?"}],
                                agent.tools, ctx(agent), kind="text", max_rounds=3, max_tokens=200)
    assert "144" in res.text and used and used[0]["name"] == "calcular" and used[0]["ok"]
    # a chamada da ferramenta virou mensagem 'tool' no histórico enviado ao modelo
    assert any(m.get("role") == "tool" and "144" in m["content"] for m in client.calls[-1]["messages"])


def test_text_brain_uses_tools_end_to_end(settings, tmp_path):
    settings.tools_enabled = True
    settings.tools_text_cloud = False  # aqui é o laço de ferramentas do modelo local

    def responder(messages, thinking, json_mode):
        if json_mode:
            return "[]"
        if any(m.get("role") == "tool" for m in messages):
            return "[animado] Deu 36!"
        return {"tool_calls": [{"name": "calcular", "arguments": {"expressao": "15% de 240"}}]}

    a = build_fake_agent(settings, "t2")
    a.local.responder = responder
    a.cloud.responder = lambda *x: "[feliz] nuvem"
    try:
        reply = a.respond("quanto é 15% de 240?")
        assert "36" in reply.text and reply.tools_used and reply.tools_used[0]["name"] == "calcular"
    finally:
        a.tools.reminders.stop()
        a.store.close()


# =============================================================================== API do painel e serviço de arquivos
def test_tools_panel_api_and_file_serving(settings, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from brain.web.app import create_app
    from brain.web.events import EventBus

    settings.tools_enabled = True
    a = build_fake_agent(settings, "painel")
    app = create_app(a, bus=EventBus())
    c = TestClient(app)
    try:
        d = c.get("/api/tools").json()
        assert d["enabled"] and any(cat["key"] == "internet" for cat in d["categories"])
        names = [t["name"] for cat in d["categories"] for t in cat["tools"]]
        assert "pesquisar" in names and "lembrete" in names and "calcular" in names and "executar_comando" not in names
        r = c.put("/api/tools/pesquisar", json={"level": "dono", "enabled": False}).json()
        assert r["level"] == "dono" and r["enabled"] is False
        assert not a.tools.enabled("pesquisar") and a.tools.level("pesquisar") == "dono"
        assert c.put("/api/tools/pesquisar", json={"level": "imperador"}).status_code == 400
        assert c.put("/api/tools/naoexiste", json={"enabled": True}).status_code == 404
        # servir um arquivo da pasta do Bip, e barrar travessia
        ws = Path(a.tools.workspace)
        (ws / "imagens").mkdir(parents=True, exist_ok=True)
        (ws / "imagens" / "x.txt").write_text("oi")
        assert c.get("/api/tools/files/imagens/x.txt").text == "oi"
        assert c.get("/api/tools/files/../../etc/passwd").status_code == 404
    finally:
        a.tools.reminders.stop()
        a.store.close()


def test_tools_access_levels_in_home():
    from brain.home.api import access_level

    assert access_level("/api/tools", "GET") == "owner"
    assert access_level("/api/tools/pesquisar", "PUT") == "owner"
    assert access_level("/api/tools/files/imagens/x.png", "GET") == "device"  # cartões aparecem em qualquer aparelho


def test_local_text_sends_only_the_tools_the_speech_asks_for(agent):
    from brain.tools.select import pick_tools

    assert pick_tools("oi") == set() and pick_tools("tudo bem com você?") == set()
    assert pick_tools("vai chover amanhã?") == {"clima"}
    assert {"lembrete", "lembretes"} <= pick_tools("me lembra daqui a 10 minutos de tirar o bolo")
    assert "calcular" in pick_tools("quanto é 12 x 7?") and "cotacao" in pick_tools("quanto tá o dólar?")
    assert "clima" in pick_tools("vai fazer frio em Curitiba?", "e amanhã?")  # a fala anterior vale para a continuação
    assert {"pesquisar", "abrir_pagina"} <= pick_tools("quem ganhou o jogo ontem?")
    client = FakeChatClient(queue=["[feliz] Oi!"])
    client.supports_tools = True
    res, used = chat_with_tools(client, [{"role": "system", "content": "s"}, {"role": "user", "content": "oi"}], agent.tools, ctx(agent), kind="text")
    assert res.text and not used and not client.calls[-1].get("tools")  # um "oi" vai sem as ~2.400 palavras das ferramentas
    client = FakeChatClient(queue=["[feliz] Vou ver o tempo."])
    client.supports_tools = True
    chat_with_tools(client, [{"role": "system", "content": "s"}, {"role": "user", "content": "vai chover hoje?"}], agent.tools, ctx(agent), kind="text")
    assert [t["function"]["name"] for t in client.calls[-1]["tools"]] == ["clima"]


def test_small_model_that_only_promises_gets_one_nudge(agent):
    client = FakeChatClient(queue=["[feliz] Vou checar o clima pra você.", {"tool_calls": [{"name": "calcular", "arguments": {"expressao": "2+2"}}]},
                                   "[feliz] Dá 4!"])
    client.supports_tools = True
    res, used = chat_with_tools(client, [{"role": "system", "content": "s"}, {"role": "user", "content": "quanto é 2+2?"}], agent.tools, ctx(agent), kind="text")
    assert used and used[0]["name"] == "calcular" and "4" in res.text
    assert "não prometa" in client.calls[1]["messages"][-1]["content"]


def test_tool_requests_go_to_the_cloud_and_small_talk_stays_home(settings):
    from brain.tools.select import wants_tools

    assert wants_tools("e amanhã?", "vai chover hoje em Curitiba?") == {"clima"}
    assert wants_tools("obrigado, Bip!", "vai chover hoje?") == set()  # agradecer não é continuação
    settings.tools_enabled = True
    a = build_fake_agent(settings, "nuvem")
    a.local.responder = lambda *x: "[]" if x[2] else "[feliz] Oi, tudo bem!"

    def cloud(messages, thinking, json_mode):
        if any(m.get("role") == "tool" for m in messages):
            return "[feliz] Marquei, daqui a 5 minutos eu te lembro!"
        return {"tool_calls": [{"name": "lembrete", "arguments": {"texto": "beber água", "em_minutos": 5}}]}

    a.cloud.responder = cloud
    a.cloud.supports_tools = True
    try:
        if not a.cloud_available:
            pytest.skip("cérebro falso sem nuvem")
        hi = a.respond("oi")
        assert hi.route == "local" and "Oi" in hi.text
        r = a.respond("me lembra daqui a 5 minutos de beber água")
        assert r.route == "cloud" and "pede ferramenta" in " ".join(r.decision.reasons)
        assert r.tools_used and r.tools_used[0]["name"] == "lembrete" and r.tools_used[0]["ok"]
        assert any("beber água" in str(x.public()) for x in a.tools.reminders.active())
    finally:
        a.tools.reminders.stop()
        a.store.close()
