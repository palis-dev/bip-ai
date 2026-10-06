import json
from datetime import datetime

from brain.core.agent import Agent
from brain.llm.client import FakeChatClient
from brain.memory.models import Entity
from brain.parental import AREAS, ParentalService, parse_age
from brain.parental.service import classify_rule
from brain.router.classifier import Router


def _agent(settings, store, embedder, local=None):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, local or FakeChatClient(), None, router, session_id="par")


def test_parse_age_and_classify_rule():
    assert parse_age("esse é meu filho Pedro, tem 12 anos") == 12
    assert parse_age("ela tem doze aninhos") == 12
    assert parse_age("a idade é 8") == 8
    assert parse_age("fizemos 3 bolos") is None
    assert classify_rule("não fale de videogame depois das 21h")[0] == "horario"
    assert classify_rule("não fale de videogame depois das 21h")[1] == {"after": "21:00"}
    assert classify_rule("nada de assuntos assustadores nem armas") == ("tema", {"topics": ["assustadores", "armas"]})
    assert classify_rule("não deixe ele falar de armas") == ("tema", {"topics": ["armas"]})
    assert classify_rule("no máximo 30 minutos por dia") == ("tempo", {"max_minutes": 30})
    assert classify_rule("sem palavrões") [0] == "linguagem"
    assert classify_rule("sempre incentive a leitura")[0] == "comportamento"


def test_detect_child_from_introduction_and_persona(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    svc: ParentalService = agent.parental
    child = svc.detect_child("esse é meu filho, o Pedro, tem 9 anos", agent.owner)
    assert child is not None and child.name == "Pedro" and child.age == 9 and child.age_band == "media"
    pedro = store.find_entity("Pedro")
    assert pedro is not None and agent.kb.label_for(agent.owner, pedro) == "filho" and pedro.attributes["idade"] == "9"
    assert svc.is_child(pedro) and not svc.is_child(agent.owner)
    # adulto não vira criança; só ganha a idade
    svc.detect_child("minha noiva Larissa tem 29 anos", agent.owner)
    lari = store.find_entity("Larissa")
    assert lari is not None and lari.attributes["idade"] == "29" and not svc.is_child(lari)
    # "ele tem X anos" logo depois de uma apresentação se refere a quem foi apresentado
    ana = agent.kb.person("Ana", relation_to_owner="sobrinha", gender="F")
    svc.note_introduction(ana)
    assert svc.detect_child("ela tem 6 anos", agent.owner) is not None and svc.store.get_child(ana.id).age == 6
    # quando a criança fala, o prompt vira o modo criança (amigo de igual pra igual)
    agent.set_presence([pedro])
    assert agent.speaker.id == pedro.id
    agent.respond("Bip, quanto é 7 vezes 8?")
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "## Modo criança" in sys and "AMIGO de Pedro" in sys and "criança de 9 anos" in sys and "frases curtas" in sys
    # o dono não recebe o modo criança
    agent.set_presence([agent.owner])
    agent.respond("oi")
    assert "## Modo criança" not in agent.local.calls[-1]["messages"][0]["content"]


def test_rules_block_hard_block_and_voice_tool(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    svc = agent.parental
    pedro = agent.kb.person("Pedro", relation_to_owner="filho", gender="M")
    svc.set_age(pedro, 10)
    r1 = svc.add_rule("não fale de videogame depois das 21h", child_id=pedro.id)
    r2 = svc.add_rule("nada de assuntos assustadores nem armas")
    assert r1.kind == "horario" and r2.kind == "tema" and r2.child_id is None
    child = svc.child_for(pedro)
    block = svc.rules_block(child, now=datetime(2026, 1, 1, 22, 0))
    assert "AGORA está fora do horário" in block and "assustadores, armas" in block
    assert "fora do horário" not in svc.rules_block(child, now=datetime(2026, 1, 1, 15, 0)).split("\n")[0].replace("Se estiver fora do horário", "")
    # tema bloqueado nem chega ao modelo
    agent.set_presence([pedro])
    calls_before = len(agent.local.calls)
    reply = agent.respond("Bip, me fala de armas de guerra")
    assert reply.blocked and reply.model == "parental" and "deixar pra depois" in reply.text and len(agent.local.calls) == calls_before
    pts = svc.store.list_attention(pedro.id)
    assert len(pts) == 1 and pts[0].severity == "info" and "armas" in pts[0].text
    # desativar a regra libera
    svc.store.update_rule(r2.id, active=False)
    assert not agent.respond("me fala de armas").blocked
    # regra por voz: só adultos
    from brain.sim.perception import Perception
    from brain.sim.realtime import run_tool

    class Eng:
        recognizes = False

        def detect(self, frame):
            return []

    perception = Perception(Eng())
    out = run_tool(agent, perception, "regra_parental", {"regra": "sem palavrões", "crianca": "Pedro"})
    assert out.startswith("recusado")  # quem fala agora é o Pedro
    agent.set_presence([agent.owner])
    out = run_tool(agent, perception, "regra_parental", {"regra": "sem palavrões", "crianca": "Pedro"})
    assert "registrada para Pedro" in out and "linguagem" in out
    assert len(svc.rules(pedro.id)) == 3


def test_assessment_llm_and_heuristic(settings, store, embedder):
    answer = {
        "areas": {"matematica": {"score": 78, "confianca": 0.7, "evidencias": ["7 vezes 8 é 56"], "nota": "vai bem com contas"},
                  "ciencias": {"score": 65, "confianca": 0.5, "evidencias": ["por que o céu é azul"], "nota": "curiosa"}},
        "resumo": "Criança curiosa e boa de contas.", "pontos_fortes": ["Matemática"], "sugestoes": ["Jogos de tabuada"],
        "pontos_de_atencao": [{"texto": "Nota baixa na prova a deixou chateada", "gravidade": "atencao", "evidencia": "tirei nota baixa"}],
    }
    local = FakeChatClient(responder=lambda m, t, j: json.dumps(answer) if j else "[feliz] oi")
    agent = _agent(settings, store, embedder, local)
    svc = agent.parental
    julia = agent.kb.person("Júlia", relation_to_owner="filha", gender="F")
    child = svc.set_age(julia, 8)
    for t in ["Bip, quanto é 7 vezes 8? É 56!", "por que o céu é azul?", "tirei nota baixa na prova e fiquei chateada", "zoaram de mim na escola hoje"]:
        store.add_episode("par", "user", t, speaker_id=julia.id)
        store.add_episode("par", "robot", "Que legal!")
    a = svc.assess(child)
    assert a.model == "fake" and a.areas["matematica"]["score"] == 78 and a.areas["linguagem"]["score"] >= 30  # área ausente vem da heurística
    assert set(a.areas) == set(AREAS) and a.summary.startswith("Criança curiosa") and a.episodes == 4
    pts = svc.store.list_attention(julia.id)
    texts = " ".join(p.text for p in pts)
    assert "Nota baixa" in texts and "sofrimento emocional" in texts.lower()  # heurística pegou 'zoaram'
    assert any(p.severity == "atencao" for p in pts)
    # heurística pura
    h = svc.assess(child, use_llm=False)
    assert h.model == "heuristica" and 50 <= h.areas["matematica"]["score"] <= 85 and h.areas["matematica"]["evidencias"]
    rep = svc.report(child)
    assert rep["child"]["age"] == 8 and len(rep["history"]) == 2 and rep["turns"] == 4 and rep["latest"]["model"] == "heuristica"
    # reavaliação automática só com falas novas suficientes
    assert svc.maybe_assess(child, every_n=8) is None
    for i in range(8):
        store.add_episode("par", "user", f"fala {i} sobre dinossauros", speaker_id=julia.id)
    assert svc.maybe_assess(child, every_n=8) is not None
    ov = svc.overview()
    assert ov["children"][0]["name"] == "Júlia" and ov["children"][0]["open_attention"] >= 1


def test_sync_from_graph_and_merge_keeps_child(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    svc = agent.parental
    # placeholder "Filho de Leo" com idade -> depois ganha nome: o perfil infantil acompanha
    ph = agent.kb.resolve_person({"relacao": "filho", "de": "Leo"})
    assert ph.placeholder
    svc.set_age(ph, 7)
    assert svc.store.get_child(ph.id) is not None
    real = agent.kb.resolve_person({"nome": "Theo", "relacao": "filho", "de": "Leo"})
    assert real.name == "Theo" and not real.placeholder
    kids = svc.children()
    assert [k.name for k in kids] == ["Theo"] and kids[0].age == 7
    # pessoa com atributo idade (ex.: vinda da consolidação) vira criança ao sincronizar
    e = store.add_entity("Bia", gender="F")
    store.update_entity(e.id, attributes={"idade": "11 anos"})
    created = svc.sync_from_graph()
    assert [c.name for c in created] == ["Bia"] and svc.store.get_child(e.id).age == 11
    # o sono do robô sincroniza e avalia
    rep = agent.sleep()
    assert not rep.errors
