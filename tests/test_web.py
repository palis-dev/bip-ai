import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from brain.cli import build_fake_agent  # noqa: E402
from brain.web.app import create_app  # noqa: E402
from brain.web.edit_agent import Focus, rule_based_actions, run_text_turn  # noqa: E402
from brain.web.events import EventBus  # noqa: E402


@pytest.fixture
def client(settings):
    agent = build_fake_agent(settings, "web")
    bus = EventBus()
    app = create_app(agent, bus=bus)
    c = TestClient(app)
    c.agent, c.bus = agent, bus
    yield c
    agent.store.close()


def test_state_profile_and_preview(client):
    st = client.get("/api/state").json()
    assert st["robot"] == "Bip" and st["counts"]["facts"] == 3 and st["profile"]["voice"] == "marin" and st["realtime_available"] is False
    r = client.put("/api/profile", json={"personality": "brincalhao", "intelligence": 95, "voice": "cedar", "humanity": 20}).json()
    assert r["profile"]["personality"] == "brincalhao" and "Cedar" in r["summary"] and r["effects"]["router_samples"]["mundo"]["route"] == "cloud"
    assert client.agent.profile.voice == "cedar"
    low = client.post("/api/profile/preview", json={"intelligence": 0}).json()
    assert low["effects"]["router_samples"]["mundo"]["route"] != "cloud" and client.agent.profile.intelligence == 95  # preview não salva
    kinds = [e["kind"] for e in client.bus.history]
    assert "profile" in kinds
    assert client.get("/").status_code == 200 and "app.js" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200


def test_brain_crud_search_and_person(client):
    r = client.post("/api/brain/relations", json={"a": "Larissa", "how": "noiva", "b": "eu"}).json()
    assert r["label_for_owner"] == "noiva"
    assert client.post("/api/brain/relations", json={"a": "Ana", "how": "mãe", "b": "Larissa"}).json()["label_for_owner"] == "sogra"
    f = client.post("/api/brain/facts", json={"text": "Ana mora em Campinas", "about": "Ana", "predicate": "cidade", "value": "Campinas"}).json()
    assert f["action"] == "inserido" and f["fact"]["entity"]["label"] == "Ana (sogra)"
    fid = f["fact"]["id"]
    s = client.post("/api/brain/stories", json={"title": "Jardim da Ana", "text": "Ana plantou um jardim inteiro de rosas no quintal quando a Larissa era pequena e as duas regavam juntas.", "participants": ["Ana", "Larissa"], "when": "infância"}).json()
    sid = s["document"]["id"]
    res = client.get("/api/brain/search", params={"q": "minha sogra foi pra São Paulo"}).json()
    assert [p["name"] for p in res["people"]] == ["Ana"] and any(x["id"] == fid for x in res["facts"]) and [d["id"] for d in res["documents"]] == [sid]
    assert res["references"] == [{"relation": "sogra", "of": "Leo"}]
    # editar o fato (atributo): o valor acompanha e o antigo vira histórico
    e = client.put(f"/api/brain/facts/{fid}", json={"text": "Ana mora em São Paulo"}).json()["fact"]
    assert e["text"] == "Ana mora em São Paulo" and e["value"] == "São Paulo" and e["id"] != fid
    ana_id = res["people"][0]["id"]
    person = client.get(f"/api/brain/people/{ana_id}").json()
    assert [x["text"] for x in person["facts"]] == ["Ana mora em São Paulo"] and len(person["history"]) == 1
    assert person["relatives"] and person["entity"]["attributes"]["cidade"] == "São Paulo"
    assert client.get("/api/brain/overview").json()["counts"]["superseded"] == 1
    # editar história, apagar fato e história
    assert client.put(f"/api/brain/stories/{sid}", json={"when": "verão de 2005"}).json()["document"]["when"] == "verão de 2005"
    assert client.delete(f"/api/brain/facts/{e['id']}").json()["deleted"] and client.delete(f"/api/brain/facts/{e['id']}").status_code == 404
    assert client.delete(f"/api/brain/stories/{sid}").json()["deleted"]
    fam = client.get("/api/family").json()
    assert len(fam["nodes"]) == 3 and any(ed["how"] == "sogra" or ed["how"] == "mãe" for ed in fam["edges"])
    # pessoa: editar e apagar
    up = client.put(f"/api/brain/people/{ana_id}", json={"gender": "F", "attributes": {"profissão": "professora"}, "age": 58}).json()
    assert up["attributes"]["profissão"] == "professora" and up["attributes"]["idade"] == "58"
    assert client.delete(f"/api/brain/people/{client.agent.owner.id}").status_code == 400
    assert client.delete(f"/api/brain/people/{ana_id}").json()["deleted"]


def test_edit_agent_tools_and_text_fallback(client):
    agent = client.agent
    client.post("/api/brain/relations", json={"a": "Rosa", "how": "avó", "b": "eu"})
    f = client.post("/api/brain/facts", json={"text": "Rosa mora em Minas Gerais", "about": "Rosa", "predicate": "cidade", "value": "Minas Gerais"}).json()["fact"]
    cfg = client.get("/api/brain/edit-agent/config").json()
    assert cfg["realtime"] is False and "atualizar_fato" in cfg["tools"]
    assert client.post("/api/brain/edit-agent/session", json={}).status_code == 503  # sem chave
    # ferramenta direta (como o navegador faria depois de um function_call do Realtime)
    out = client.post("/api/brain/edit-agent/tool", json={"name": "atualizar_fato", "arguments": json.dumps({"id": f["id"], "texto": "Rosa mora em São Paulo"})}).json()
    assert out["changed"] and "São Paulo" in out["result"]
    rosa = agent.store.find_entity("Rosa")
    assert rosa.attributes["cidade"] == "São Paulo"
    # texto (plano B): o LLM falso não devolve ações -> interpretador por regras
    cur = client.get(f"/api/brain/people/{rosa.id}").json()["facts"][0]
    t = client.post("/api/brain/edit-agent/text", json={"text": "minha vó foi pra Campinas", "focus": {"query": "minha vó", "fact_ids": [cur["id"]]}}).json()
    assert t["source"] == "regras" and t["changed"] and t["actions"][0]["ferramenta"] == "criar_fato"
    assert agent.store.find_entity("Rosa").attributes["cidade"] == "Campinas"
    t = client.post("/api/brain/edit-agent/text", json={"text": f"apaga o fato {cur['id']}", "focus": {}}).json()
    assert t["actions"] == [{"ferramenta": "apagar_fato", "args": {"id": cur["id"]}}]
    # regras do interpretador
    acts, _ = rule_based_actions(agent, "muda o fato 12 para Rosa adora pão de queijo", Focus(fact_ids=[12]))
    assert acts == [{"ferramenta": "atualizar_fato", "args": {"id": 12, "texto": "Rosa adora pão de queijo"}}]
    acts, _ = rule_based_actions(agent, "apaga essa história", Focus(story_ids=[3]))
    assert acts == [{"ferramenta": "apagar_historia", "args": {"id": 3}}]
    acts, _ = rule_based_actions(agent, "o Pedro tem 9 anos", Focus())
    assert acts == [{"ferramenta": "definir_idade", "args": {"pessoa": "Pedro", "idade": 9}}]
    acts, reply = rule_based_actions(agent, "não fale de armas com ele", Focus(mode="parental"))
    assert acts[0]["ferramenta"] == "adicionar_restricao"
    turn = run_text_turn(agent, "deixa o Bip mais brincalhão", Focus())
    assert turn.reply  # sem ação possível, ainda responde algo


def test_parental_api(client):
    agent = client.agent
    # criança detectada pela conversa
    r = client.post("/api/chat", json={"text": "esse é meu filho Pedro, tem 9 anos"}).json()
    assert r["queued"] is False and r["reply"]["text"]
    ov = client.get("/api/parental").json()
    assert [(k["name"], k["age"]) for k in ov["children"]] == [("Pedro", 9)]
    pid = ov["children"][0]["entity_id"]
    rule = client.post("/api/parental/rules", json={"text": "não fale de videogame depois das 21h", "child_id": pid}).json()
    assert rule["kind"] == "horario" and rule["params"] == {"after": "21:00"}
    g = client.post("/api/parental/rules", json={"text": "nada de assuntos assustadores"}).json()
    assert g["child_id"] is None and g["kind"] == "tema"
    assert len(client.get("/api/parental/rules", params={"child_id": pid}).json()["rules"]) == 2
    assert client.put(f"/api/parental/rules/{g['id']}", json={"active": False}).json()["active"] is False
    # a criança conversa; avaliação
    for t in ["quanto é 7 vezes 8?", "por que o céu é azul?"]:
        agent.store.add_episode(agent.session_id, "user", t, speaker_id=pid)
    a = client.post(f"/api/parental/children/{pid}/assess").json()
    assert a["assessment"]["episodes"] == 2 and set(a["assessment"]["areas"]) >= {"matematica", "ciencias"}
    rep = client.get(f"/api/parental/children/{pid}").json()
    assert rep["latest"] and rep["turns"] == 2 and len(rep["recent"]) >= 2 and rep["rules"]
    upd = client.put(f"/api/parental/children/{pid}", json={"age": 10, "interests": ["dinossauros"], "enabled": True}).json()
    assert upd["age"] == 10 and upd["interests"] == ["dinossauros"]
    # criança manual
    new = client.post("/api/parental/children", json={"name": "Júlia", "relation": "sobrinha", "age": 6}).json()
    assert new["age"] == 6 and agent.kb.label_for(agent.owner, agent.store.find_entity("Júlia")) == "sobrinha"
    assert client.delete(f"/api/parental/rules/{rule['id']}").json()["deleted"]
    assert client.delete(f"/api/parental/children/{new['entity_id']}").json()["deleted"]
    kinds = [e["kind"] for e in client.bus.history]
    assert "parental" in kinds and "reply" in kinds


def test_affect_log_sleep_and_events(client):
    agent = client.agent
    client.post("/api/chat", json={"text": "QUE RAIVA, ODEIO ISSO!!!"})
    a = client.get("/api/affect").json()
    assert a["state"]["label"] in ("bravo", "gritando") and a["description"] and a["context_block"]
    t = client.post("/api/affect/text", json={"text": "amei, que legal!"}).json()
    assert t["dominant"] == "alegria"
    assert client.post("/api/affect/reset").json()["ok"] and client.get("/api/affect").json()["state"]["label"] == "neutro"
    log = client.get("/api/log").json()["episodes"]
    assert log[0]["role"] == "user" and log[0]["speaker"] == "Leo"
    s = client.post("/api/sleep").json()
    assert "episódios" in s["summary"]
    # SSE: o barramento reproduz o histórico e entrega eventos novos (testado direto no gerador; o endpoint é infinito)
    import asyncio

    async def read_stream():
        gen = client.bus.stream(since=0, keepalive_s=0.2)
        first = await gen.__anext__()
        client.bus.publish("memory", {"what": "teste"})
        seen = [first]
        for _ in range(40):
            chunk = await gen.__anext__()
            seen.append(chunk)
            if "\"what\": \"teste\"" in chunk:
                break
        await gen.aclose()
        return seen

    chunks = asyncio.run(read_stream())
    assert chunks[0].startswith("id: 1\nevent: ") and any("\"what\": \"teste\"" in c for c in chunks)
    assert client.bus.subscribers == 0
    assert agent.affect.listeners and agent.on_profile_change


def test_emotion_api(client):
    agent = client.agent
    lari = agent.kb.person("Larissa", relation_to_owner="noiva", gender="F")
    # o dono ofende; a Larissa elogia — os sentimentos ficam separados por pessoa
    r = client.post("/api/emotion/appraise", json={"text": "Bip, você é burro!"}).json()
    assert [e["kind"] for e in r["events"]] == ["insulto"] and "irritado" in r["feeling"]
    r = client.post("/api/emotion/appraise", json={"text": "você é o melhor, Bip! kkk", "about": "Larissa"}).json()
    assert {e["kind"] for e in r["events"]} == {"elogio", "piada"} and r["relationship"]["annoyance"] == 0.0
    emo = client.get("/api/emotion").json()
    by_id = {rel["entity_id"]: rel for rel in emo["relationships"]}
    assert by_id[agent.owner.id]["annoyance"] >= 0.3 and by_id[lari.id]["annoyance"] == 0.0 and by_id[lari.id]["pride"] > 0.2
    assert "Com Leo: um pouco irritado" in emo["feelings_block"] and emo["mood"]["label"] and "picture" in emo["senses"]
    assert {e["kind"] for e in emo["events"]} >= {"insulto", "elogio", "piada"}
    # por pessoa, perdão e ajuste manual
    p = client.get(f"/api/emotion/people/{agent.owner.id}").json()
    assert p["entity"]["name"] == "Leo" and p["relationship"]["insults"] == 1 and len(p["events"]) == 1
    assert client.post(f"/api/emotion/people/{agent.owner.id}/forgive").json()["annoyance"] == 0.0
    adj = client.put(f"/api/emotion/people/{lari.id}", json={"formality": 0.9, "humor": 0.1, "allow_sarcasm": False}).json()
    assert adj["formality"] == 0.9 and adj["allow_sarcasm"] is False and "formal e polido" in adj["style_words"]
    assert client.get("/api/emotion/people/9999").status_code == 404
    kinds = [e["kind"] for e in client.bus.history]
    assert "emotion" in kinds
    # reset de uma pessoa só
    client.post("/api/emotion/reset", json={"entity_id": lari.id})
    assert client.get(f"/api/emotion/people/{lari.id}").json()["relationship"]["praises"] == 0
    assert client.get(f"/api/emotion/people/{agent.owner.id}").json()["relationship"]["insults"] == 1


def test_evolution_api(client):
    agent = client.agent
    agent.s.evolution_use_llm = False
    st = client.get("/api/state").json()
    assert st["evolution"]["enabled"] and st["evolution"]["cycles"] == 0 and "environment" in st["evolution"]
    # conversa prolixa e neutra → um ciclo forçado propõe/aplica
    for _ in range(8):
        agent.store.add_episode(agent.session_id, "user", "oi", speaker_id=agent.owner.id)
        agent.store.add_episode(agent.session_id, "robot", "Que legal! " + "blá " * 40)
        agent.store.log_turn(agent.session_id, "oi", "local", {}, "fake", 1.0, False, emotion="neutro", reply_text="Que legal! " + "blá " * 40, speaker_id=agent.owner.id)
    v0 = agent.profile.verbosity
    r = client.post("/api/evolution/cycle", json={"use_llm": False}).json()
    assert r["report"]["applied"] and agent.profile.verbosity == v0 - 10
    d = client.get("/api/evolution").json()
    assert d["self_model"]["cycles"] == 1 and d["goals"]["humano"]["score"] <= 60 and d["changes"] and d["snapshot"]["turns"] == 8
    assert any(e["kind"] == "evolution" for e in client.bus.history)
    # desfazer pelo painel
    ch = [c for c in d["changes"] if c["key"] == "profile.verbosity"][0]
    out = client.post(f"/api/evolution/changes/{ch['id']}/revert").json()
    assert out["status"] == "revertida" and agent.profile.verbosity == v0
    assert client.post("/api/evolution/changes/nao-existe/revert").status_code == 404
    # travas, princípio do dono, regra
    assert client.put("/api/evolution/locks", json={"locks": ["humanity", "xyz"]}).json()["locks"] == ["humanity"]
    pr = client.post("/api/evolution/principles", json={"text": "Chame o Leo de Léo quando estiver brincando"}).json()
    assert pr["principle"]["source"] == "dono" and any(p["text"].startswith("Chame o Leo") for p in pr["principles"])
    assert client.delete(f"/api/evolution/principles/{pr['principle']['id']}").json()["principles"] == [p for p in pr["principles"] if p["id"] != pr["principle"]["id"]]
    assert client.delete("/api/evolution/rules/nao-existe").status_code == 404
    # o dono mexe no perfil pelo painel → âncora acompanha
    client.put("/api/profile", json={"verbosity": 70})
    assert client.get("/api/evolution").json()["self_model"]["anchors"]["verbosity"] == 70
    # reset limpa tudo e volta às âncoras
    d = client.post("/api/evolution/reset").json()
    assert not d["changes"] and d["self_model"]["cycles"] == 0 and agent.profile.verbosity == 70


def test_body_api(client):
    d = client.get("/api/body").json()
    assert len(d["joints"]) == 16 and d["driver"]["driver"] == "sim" and d["emotion"] == "neutro"
    r = client.post("/api/body/gesture", json={"name": "acenar"}).json()
    assert r["ms"] > 1000 and client.post("/api/body/gesture", json={"name": "voar"}).status_code == 404
    r = client.post("/api/body/express", json={"emotion": "triste", "intensity": 1.0}).json()
    assert r["pose"]["head_pitch"] > 15 and client.get("/api/body").json()["emotion"] == "triste"
    assert client.post("/api/body/express", json={"emotion": "zzz"}).status_code == 404
    assert client.post("/api/body/talk", json={"on": True, "level": 0.8}).json()["talk"] is True
    assert client.post("/api/body/look", json={"x": 0.5, "y": 0}).json()["look"][0] < 0
    sent = client.post("/api/body/cmd", json={"cmd": '{"cmd":"pose","joints":{"head_yaw":30,"foo":1},"ms":200}'}).json()
    assert sent["sent"] == {"cmd": "pose", "joints": {"head_yaw": 30.0}, "ms": 200} and sent["resp"]["ok"] is True
    assert client.post("/api/body/cmd", json={"cmd": "{nao json"}).status_code == 400
    assert client.post("/api/body/cmd", json={"cmd": {"cmd": "voar"}}).status_code == 400
    assert client.post("/api/body/home").json()["emotion"] == "neutro"
    client.post("/api/body/stop")
    kinds = [e["kind"] for e in client.bus.history]
    assert "body" in kinds and any(e["data"].get("kind") == "cmd" for e in client.bus.history if e["kind"] == "body")
    lines = client.get("/api/body").json()["log"]
    assert lines and all("line" in ln for ln in lines)


def test_loop_api(client):
    from brain.core.scheduler import BrainLoop, Priority, Task

    assert client.get("/api/loop").json() == {"enabled": False}
    agent = client.agent
    loop = agent.attach_loop(BrainLoop(workers=1))
    agent.attach_loop(loop)  # idempotente: não embrulha o modelo duas vezes
    assert not hasattr(agent.local.inner, "inner")
    import threading

    block = threading.Event()
    running = loop.submit(Task(kind="responder", label="pergunta longa", fn=lambda ctx: block.wait(2), est_s=6))
    queued = loop.submit(Task(kind="sono", fn=lambda ctx: None, priority=Priority.BACKGROUND))
    import time

    t0 = time.time()
    while running.state != "running" and time.time() - t0 < 2:
        time.sleep(0.01)
    d = client.get("/api/loop").json()
    assert d["enabled"] and [t["kind"] for t in d["active"]] == ["responder"] and [t["kind"] for t in d["queued"]] == ["sono"]
    assert d["model"]["breaker_open"] is False and d["model_gate"]["capacity"] == 1
    assert client.get("/api/state").json()["loop"]["queued"] == 1
    assert client.post(f"/api/loop/cancel/{queued.id}").json() == {"ok": True} and queued.state == "cancelled"
    assert client.post("/api/loop/cancel/99999").status_code == 404
    block.set()
    loop.stop(timeout=1.0)
