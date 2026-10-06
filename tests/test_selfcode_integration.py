"""Pipeline de código ligado ao Bip: pedido do dono na conversa, vigia de erros do event loop, API do painel e comandos."""

from __future__ import annotations

import time

import pytest

from brain.cli import build_fake_agent, selfcode_command
from brain.core.scheduler import BrainLoop, Task
from brain.selfcode.llm import FakeCodeModel
from brain.selfcode.service import SelfCodeService

UTIL = """def soma(a, b):
    return a + b
"""


def plan(files):
    return {"entendimento": "mexer em util", "arquivos": files}


def proposal_mult():
    return {"resumo": "Adiciona mult()", "motivo": "multiplicar", "risco": "baixo", "arquivos": [
        {"caminho": "brain/util.py", "acao": "editar", "trechos": [{"procurar": "def soma(a, b):\n    return a + b\n",
                                                                   "substituir": "def soma(a, b):\n    return a + b\n\n\ndef mult(a, b):\n    return a * b\n"}]},
        {"caminho": "tests/test_mult.py", "acao": "criar", "conteudo": "from brain.util import mult\n\n\ndef test_mult():\n    assert mult(3, 4) == 12\n"}]}


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "brain").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "brain" / "__init__.py").write_text("")
    (root / "brain" / "util.py").write_text(UTIL)
    (root / "tests" / "test_util.py").write_text("from brain.util import soma\n\n\ndef test_soma():\n    assert soma(1, 2) == 3\n")
    return root


@pytest.fixture
def agent(settings, project, tmp_path):
    a = build_fake_agent(settings, "sc")
    a.selfcode = SelfCodeService(settings, root=project, data_dir=tmp_path / "sc", model=FakeCodeModel(script=[plan([]), proposal_mult()]))
    yield a
    a.selfcode.close()
    if a.loop is not None:
        a.loop.stop(timeout=1.0)
    a.store.close()


def test_owner_asks_in_conversation_and_gets_a_proposal(agent):
    r = agent.respond("Bip, cria no seu código uma função mult para multiplicar dois números")
    assert r.model == "selfcode" and "Combinado" in r.text and r.emotion == "animado"
    assert agent.selfcode.wait_idle(60)
    props = agent.selfcode.store.list_proposals(5)
    assert props and props[0]["status"] == "pronta"
    intent = agent.selfcode.store.get_intent(props[0]["intent_id"])
    assert intent["source"] == "dono" and intent["kind"] == "feature" and "mult" in intent["title"]
    again = agent.respond("Bip, cria no seu código uma função mult para multiplicar dois números")
    assert "Já estou cuidando" in again.text
    normal = agent.respond("Oi Bip, tudo bem?")  # conversa normal não abre intenção
    assert normal.model != "selfcode"


def test_someone_else_cannot_change_the_code(agent):
    ana = agent.kb.resolve_person("Ana", speaker=agent.owner)
    agent.set_voice_speaker(ana, 0.9)
    r = agent.respond("corrige no seu código a câmera que trava")
    assert "só com o" in r.text and not agent.selfcode.store.list_intents()


def test_without_api_key_the_reply_says_so(settings, tmp_path):
    a = build_fake_agent(settings, "x")
    try:
        assert a.selfcode is not None and not a.selfcode.model.available
        r = a.respond("Bip, melhora o seu software pra responder mais rápido")
        assert "chave da OpenAI" in r.text
    finally:
        a.selfcode.close()
        a.store.close()


def test_failing_loop_task_becomes_a_fix_intent(settings, project, tmp_path):
    s = settings.model_copy(update={"selfcode_auto_from_errors": True, "selfcode_auto_propose": False})
    a = build_fake_agent(s, "err")
    a.selfcode.close()
    a.selfcode = SelfCodeService(s, root=project, data_dir=tmp_path / "sc2", model=FakeCodeModel())
    loop = a.attach_loop(BrainLoop(workers=1))
    loop.start()

    def boom(ctx):
        return {}["chave-que-nao-existe"]

    try:
        for _ in range(2):
            t = loop.submit(Task(kind="teste", fn=boom))
            assert t.done_event.wait(5)
        deadline = time.time() + 5
        while not a.selfcode.store.list_intents() and time.time() < deadline:
            time.sleep(0.02)
        intents = a.selfcode.store.list_intents()
        assert len(intents) == 1 and intents[0]["source"] == "erro" and "KeyError" in intents[0]["title"]
        assert "chave-que-nao-existe" in intents[0]["evidence"]["traceback"]
        assert intents[0]["status"] == "nova"  # auto_propose desligado: só anota
    finally:
        loop.stop(timeout=1.0)
        a.selfcode.close()
        a.store.close()


def test_terminal_commands(agent):
    out = selfcode_command(agent, "/codigo", "feature: função mult para multiplicar")
    assert "intenção #" in out and "na fila" in out
    assert agent.selfcode.wait_idle(60)
    listing = selfcode_command(agent, "/propostas", "")
    assert "proposta #1 [pronta]" in listing
    detail = selfcode_command(agent, "/proposta", "1")
    assert "+def mult" in detail
    restarted = []
    agent.selfcode.restart_handler = restarted.append
    assert "aplicada" in selfcode_command(agent, "/aprovar", "1")
    assert "não deu" in selfcode_command(agent, "/aprovar", "1")
    assert "def mult" in (agent.selfcode.root / "brain" / "util.py").read_text()


fastapi = pytest.importorskip("fastapi")


def test_web_api_full_flow(agent):
    from fastapi.testclient import TestClient

    from brain.web.app import create_app
    from brain.web.events import EventBus

    bus = EventBus()
    c = TestClient(create_app(agent, bus=bus))
    st = c.get("/api/state").json()
    assert st["boot_id"] == agent.selfcode.boot_id and st["selfcode"]["review"] == 0
    assert c.post("/api/selfcode/intents", json={"kind": "feature", "title": "x"}).status_code == 400
    r = c.post("/api/selfcode/intents", json={"kind": "feature", "title": "Função mult", "description": "multiplicar"}).json()
    assert r["intent"]["status"] in ("na_fila", "analisando", "proposta")
    assert agent.selfcode.wait_idle(60)
    d = c.get("/api/selfcode").json()
    pid = d["proposals"][0]["id"]
    assert d["proposals"][0]["status"] == "pronta" and d["model"] == "fake-code"
    assert d["reports"][0]["etapa"] == "aguardando aprovação" and d["reports"][0]["eventos"]
    det = c.get(f"/api/selfcode/proposals/{pid}").json()
    assert det["can_approve"] and "+def mult" in det["diff"] and det["intent"]["source"] == "painel"
    assert c.get("/api/state").json()["selfcode"]["review"] == 1
    assert any(e["kind"] == "selfcode" for e in bus.history)
    # sem reinício registrado, aplica e avisa que precisa reiniciar
    restarted = []
    agent.selfcode.restart_handler = restarted.append
    out = c.post(f"/api/selfcode/proposals/{pid}/approve", json={}).json()
    assert out["restarting"] is True and out["proposal"]["status"] == "aplicada"
    assert c.post(f"/api/selfcode/proposals/{pid}/approve", json={}).status_code == 409
    assert c.get("/api/selfcode/proposals/999").status_code == 404
    time.sleep(1.5)
    assert restarted
    intents = c.get(f"/api/selfcode/intents/{det['intent_id']}").json()
    assert intents["logs"] and intents["proposals"][0]["status"] == "aplicada"
    assert intents["report"]["percentual"] == 90 and intents["report"]["marcos"][4]["ts"] is not None
    assert c.get(f"/api/selfcode/proposals/{pid}").json()["report"]["proposal_id"] == pid
