from brain.core.agent import Agent
from brain.core.persona import HELP_MARKER, parse_emotion
from brain.llm.client import FakeChatClient
from brain.memory.models import Fact
from brain.router.classifier import Router


def test_parse_emotion():
    assert parse_emotion("[feliz] Oi!") == ("feliz", "Oi!")
    assert parse_emotion("[zangado] grr") == ("neutro", "grr")
    assert parse_emotion("sem etiqueta") == ("neutro", "sem etiqueta")


def _agent(settings, store, embedder, local, cloud=None):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, local, cloud, router, session_id="t1")


def test_turn_uses_memory_and_logs(settings, store, embedder):
    t = "Larissa adora chocolate meio amargo"
    lari = store.upsert_entity("Larissa", relation="noiva")
    store.add_fact(Fact(id=None, layer="people", entity_id=lari.id, text=t, importance=4), embedder.embed([t])[0])
    local = FakeChatClient(queue=["[carinhoso] Chocolate meio amargo, claro!"])
    agent = _agent(settings, store, embedder, local)
    reply = agent.respond("o que a Larissa gosta de comer?")
    assert reply.emotion == "carinhoso" and reply.text == "Chocolate meio amargo, claro!"
    assert reply.route == "local" and not reply.escalated
    assert any("chocolate" in rf.fact.text for rf in reply.recalled)
    system = local.calls[0]["messages"][0]["content"]
    assert "### Larissa" in system and "Larissa adora chocolate meio amargo" in system  # ficha da pessoa citada
    assert HELP_MARKER not in system  # sem nuvem, não pede ajuda
    eps = store.recent_episodes("t1", 10)
    assert [e.role for e in eps] == ["user", "robot"]
    assert store.route_stats() == {"local": 1}
    # fatos "self" são semeados na primeira execução
    assert store.list_facts(layer="self")


def test_history_is_not_duplicated(settings, store, embedder):
    local = FakeChatClient(queue=["[feliz] oi", "[feliz] de novo"])
    agent = _agent(settings, store, embedder, local)
    agent.respond("primeira")
    agent.respond("segunda")
    msgs = local.calls[1]["messages"]
    roles = [m["role"] for m in msgs]
    assert roles == ["system", "user", "assistant", "user"]
    assert msgs[1]["content"] == "primeira" and msgs[-1]["content"] == "segunda"


def test_escalation_to_cloud_with_pseudonyms(settings, store, embedder):
    t = "Larissa adora chocolate meio amargo"
    lari = store.upsert_entity("Larissa", relation="noiva")
    store.add_fact(Fact(id=None, layer="people", entity_id=lari.id, text=t, importance=4), embedder.embed([t])[0])
    local = FakeChatClient(queue=[f"{HELP_MARKER} [pensativo] não sei bem"])
    cloud = FakeChatClient(queue=["[feliz] Um bombom pra [NOIVA] e um abraço pro [DONO]!"])
    agent = _agent(settings, store, embedder, local, cloud)
    reply = agent.respond("Que presente de chocolate a Larissa ia gostar? Sugere algo chique")
    assert reply.escalated and reply.route == "cloud"
    assert reply.text == "Um bombom pra Larissa e um abraço pro Leo!"
    sent = cloud.calls[0]["messages"]
    assert "Larissa" not in sent[0]["content"] and "[NOIVA]" in sent[0]["content"]
    assert "Larissa" not in sent[-1]["content"] and "[NOIVA]" in sent[-1]["content"]
    assert reply.cloud_context is not None and reply.cloud_context.name_map["[NOIVA]"] == "Larissa"


def test_cloud_route_directly(settings, store, embedder):
    local = FakeChatClient()
    cloud = FakeChatClient(queue=["[curioso] Resposta da nuvem"])
    agent = _agent(settings, store, embedder, local, cloud)
    reply = agent.respond("Quais são as últimas notícias sobre inteligência artificial hoje?")
    assert reply.route == "cloud" and reply.text == "Resposta da nuvem"
    assert local.calls == []


def test_periodic_consolidation(settings, store, embedder):
    settings.consolidate_every_n_turns = 2
    extraction = '{"fatos": [{"camada": "owner", "pessoa": null, "relacao": null, "tipo": "preferencia", "texto": "Leo gosta de pizza.", "importancia": 3, "sensibilidade": "normal"}]}'
    local = FakeChatClient(queue=["[feliz] ok", "[feliz] ok", extraction])
    agent = _agent(settings, store, embedder, local)
    assert agent.respond("eu gosto de pizza").consolidation is None
    r2 = agent.respond("muito mesmo")
    assert r2.consolidation is not None and r2.consolidation.inserted == 1
    assert any("pizza" in f.text for f in store.list_facts(layer="owner"))
