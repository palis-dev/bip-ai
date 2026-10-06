from brain.core.agent import Agent
from brain.core.persona import HELP_MARKER, VISION_HINT
from brain.llm.client import FakeChatClient, message_text
from brain.router.classifier import Router


def _agent(settings, store, embedder, local, cloud=None):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, local, cloud, router, session_id="v1")


def test_look_sends_image_locally_and_remembers(settings, store, embedder):
    local = FakeChatClient(queue=["[curioso] Vejo o Leo sentado com uma caneca."])
    cloud = FakeChatClient()
    agent = _agent(settings, store, embedder, local, cloud)
    reply = agent.look("QUJD", "O que você vê?")
    assert reply.route == "vision" and reply.text.startswith("Vejo o Leo") and reply.emotion == "curioso"
    msgs = local.calls[0]["messages"]
    assert VISION_HINT in msgs[0]["content"] and HELP_MARKER not in msgs[0]["content"]
    parts = msgs[-1]["content"]
    assert isinstance(parts, list) and parts[1]["image_url"]["url"] == "data:image/jpeg;base64,QUJD"
    assert message_text(msgs[-1]) == "O que você vê?"
    assert cloud.calls == []  # imagem nunca vai para a nuvem
    eps = store.recent_episodes("v1", 10)
    assert [e.role for e in eps] == ["obs"] and eps[0].text.startswith("vi pela câmera")
    assert store.route_stats() == {"vision": 1}


def test_presence_and_observations_reach_prompt_but_not_cloud(settings, store, embedder):
    pai = store.upsert_entity("Antônio", relation="pai")
    local = FakeChatClient(queue=["[feliz] Oi!"])
    cloud = FakeChatClient(queue=["[feliz] nuvem"])
    agent = _agent(settings, store, embedder, local, cloud)
    agent.set_presence([pai, None])
    agent.observe("Antônio apareceu na frente da câmera")
    agent.respond("oi")
    system = local.calls[0]["messages"][0]["content"]
    assert "## Agora" in system and "Antônio (pai), alguém que você não conhece" in system
    assert "Antônio apareceu na frente da câmera" in system
    # histórico de chat não inclui observações
    assert [m["role"] for m in local.calls[0]["messages"][1:]] == ["user"]
    agent.respond("Quais são as últimas notícias sobre inteligência artificial hoje?")
    cloud_system = cloud.calls[0]["messages"][0]["content"]
    assert "Na sua frente" not in cloud_system and "Antônio" not in cloud_system


def test_greet_records_only_robot_speech(settings, store, embedder):
    local = FakeChatClient(queue=["[carinhoso] Oi, Antônio! Pescou hoje?"])
    agent = _agent(settings, store, embedder, local)
    reply = agent.greet("Antônio")
    assert reply.route == "proactive" and reply.emotion == "carinhoso"
    assert [e.role for e in store.recent_episodes("v1", 10)] == ["robot"]
    assert "acabou de aparecer" in message_text(local.calls[0]["messages"][-1])


def test_set_presence_keeps_since(settings, store, embedder):
    pai = store.upsert_entity("Antônio", relation="pai")
    agent = _agent(settings, store, embedder, FakeChatClient())
    agent.set_presence([pai])
    since = agent.presence[0].since
    agent.set_presence([pai, None])
    assert agent.presence[0].since == since and agent.presence[1].entity is None
    agent.set_presence([])
    assert agent.presence == []
