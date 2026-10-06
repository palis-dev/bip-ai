import numpy as np

from brain.core.agent import Agent
from brain.core.persona import system_prompt
from brain.llm.client import FakeChatClient
from brain.profile import PERSONALITIES, Profile, profile_options
from brain.router.classifier import Router


def _agent(settings, store, embedder, cloud=None):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, FakeChatClient(), cloud, router, session_id="prof")


def test_profile_roundtrip_and_merge(store):
    p = Profile.load(store)
    assert p.voice == "marin" and p.personality == "curioso" and p.intelligence == 50
    p2 = p.merge({"personality": "brincalhao", "intelligence": 90, "voice": "cedar", "speed": 1.3, "humanity": 15, "traits": {"calma": 10}})
    assert p2.personality == "brincalhao" and p2.traits["humor"] == PERSONALITIES["brincalhao"]["traits"]["humor"] and p2.traits["calma"] == 10
    assert p2.voice == "cedar" and p2.speed == 1.3 and p2.humanity == 15 and p2.updated_at
    p2.save(store)
    again = Profile.load(store)
    assert again.to_dict() == p2.to_dict()
    # valores inválidos são saneados
    bad = Profile.from_dict({"voice": "xyz", "personality": "nada", "intelligence": 500, "speed": "rapido"})
    assert bad.voice == "marin" and bad.personality == "curioso" and bad.intelligence == 100 and bad.speed == 1.05
    assert bad.local_voice == "Luciana" and Profile(voice="cedar").local_voice == "Felipe"
    opts = profile_options()
    assert {v["id"] for v in opts["voices"]} >= {"marin", "cedar", "coral"} and len(opts["personalities"]) == 6


def test_profile_changes_the_prompt():
    robotic = Profile(humanity=5, personality="sabio", verbosity=10)
    human = Profile(humanity=95, personality="brincalhao", verbosity=90, custom_instructions="chame o Leo de capitão")
    a = system_prompt("Bip", "Leo", "", profile=robotic)
    b = system_prompt("Bip", "Leo", "", profile=human)
    assert "máquina educada" in a and "1 frase" in a and "Personalidade sábio" in a
    assert "interjeições curtas" in b and "parágrafo curto" in b and "piada leve" in b and "capitão" in b
    assert "Personalidade brincalhão" in b
    # sem perfil continua funcionando (compatibilidade)
    c = system_prompt("Bip", "Leo", "memória")
    assert "curioso, carinhoso" in c and "## Memórias" in c
    # modo criança e restrições entram como seções próprias
    d = system_prompt("Bip", "Leo", "", profile=human, child_block="- amigo da mesma idade", rules_block="- sem videogame")
    assert "## Modo criança" in d and "## Restrições da família" in d and d.index("## Modo criança") < d.index("## Restrições")


def test_intelligence_moves_the_router(settings):
    r = Router(settings)
    emb = np.zeros(8, dtype=np.float32)  # sem modelo treinado: heurística
    text = "Quais são as notícias de hoje sobre a cotação do dólar?"
    low = r.decide(text, emb, intelligence=5)
    mid = r.decide(text, emb, intelligence=50)
    high = r.decide(text, emb, intelligence=100)
    assert mid.route == "cloud"
    assert low.route != "cloud" and "inteligência baixa" in " ".join(low.reasons)
    assert high.route == "cloud" and high.probs["cloud"] > mid.probs["cloud"] > low.probs["cloud"]
    # com inteligência mínima a nuvem é desligada mesmo que a decisão bruta fosse nuvem
    forced = r.decide("notícias de hoje: cotação do dólar, previsão do clima e resultado do jogo", emb, intelligence=10)
    assert forced.route != "cloud"
    # pergunta aberta, nada pessoal: inteligência alta empurra para a nuvem mesmo sem palavras de atualidade
    open_q = "Qual a diferença entre um vulcão e um gêiser?"
    assert r.decide(open_q, emb, intelligence=100).probs["cloud"] > r.decide(open_q, emb, intelligence=50).probs["cloud"]
    # pessoal continua local mesmo com inteligência máxima
    personal = r.decide("Lembra o nome da minha noiva?", emb, mem_top=0.8, mem_hits=3, entities=1, intelligence=100)
    assert personal.route == "local"


def test_agent_applies_profile_to_routing_and_notifies(settings, store, embedder):
    cloud = FakeChatClient(responder=lambda m, t, j: "[feliz] (nuvem) resposta")
    agent = _agent(settings, store, embedder, cloud=cloud)
    seen = []
    agent.on_profile_change.append(lambda old, new: seen.append((old.voice, new.voice)))
    agent.set_profile({"intelligence": 0})
    r = agent.respond("Quais são as notícias de hoje sobre a cotação do dólar?")
    assert r.route != "cloud" and r.model == "fake"
    agent.set_profile({"intelligence": 100, "voice": "cedar"})
    r = agent.respond("Quais são as notícias de hoje sobre a cotação do dólar?")
    assert r.route == "cloud" and "(nuvem)" in r.text
    assert seen == [("marin", "marin"), ("marin", "cedar")]
    assert Profile.load(store).voice == "cedar"
    # a persona do perfil entra no prompt local
    agent.set_profile({"personality": "sereno", "humanity": 10})
    agent.respond("oi")
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "Personalidade sereno" in sys and "máquina educada" in sys
