import json

from brain.llm.client import FakeChatClient
from brain.memory.consolidation import Consolidator, extract_json


def test_extract_json_tolerates_fences_and_prose():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Claro! Aqui está: {"fatos": []} espero ter ajudado') == {"fatos": []}
    assert extract_json("nada aqui") is None


def test_consolidation_creates_entities_and_facts(store, embedder, settings):
    extraction = json.dumps({"fatos": [
        {"camada": "people", "pessoa": "Antônio", "relacao": "pai", "tipo": "relacao",
         "texto": "O pai de Leo se chama Antônio.", "importancia": 5, "sensibilidade": "normal"},
        {"camada": "owner", "pessoa": None, "relacao": None, "tipo": "preferencia",
         "texto": "Leo gosta de café sem açúcar.", "importancia": 3, "sensibilidade": "normal"},
        {"camada": "owner", "pessoa": "Leo", "relacao": None, "tipo": "fato",
         "texto": "Leo tem pressão alta.", "importancia": 4, "sensibilidade": "privada"},
        {"camada": "people", "pessoa": None, "relacao": "mãe", "tipo": "evento",
         "texto": "A mãe de Leo chega de viagem amanhã.", "importancia": 2, "sensibilidade": "normal"},
    ]}, ensure_ascii=False)
    llm = FakeChatClient(queue=[extraction])
    store.add_episode("s1", "user", "Meu pai se chama Antônio. Eu gosto de café sem açúcar e tenho pressão alta. Minha mãe chega amanhã.")
    store.add_episode("s1", "robot", "[curioso] Que legal!")
    rep = Consolidator(store, embedder, llm, settings).run()
    assert rep.episodes == 2 and rep.extracted == 4 and rep.inserted == 4
    assert {e.label for e in store.list_entities()} == {"Leo (dono)", "Antônio (pai)", "Mãe de Leo (mãe)"}
    mae = store.find_entity("Mãe de Leo")
    assert mae.placeholder and mae.gender == "F"
    assert store.unconsolidated_episodes() == []
    priv = [f for f in store.list_facts() if f.sensitivity == "privada"]
    assert len(priv) == 1 and priv[0].layer == "owner"
    assert llm.calls[0]["json_mode"] is True


def test_consolidation_dedups_and_updates(store, embedder, settings):
    first = json.dumps({"fatos": [{"camada": "owner", "pessoa": None, "relacao": None, "tipo": "preferencia",
                                   "texto": "Leo gosta de café sem açúcar.", "importancia": 3, "sensibilidade": "normal"}]})
    same = first
    changed = json.dumps({"fatos": [{"camada": "owner", "pessoa": None, "relacao": None, "tipo": "preferencia",
                                     "texto": "Leo gosta de café com açúcar.", "importancia": 3, "sensibilidade": "normal"}]})
    llm = FakeChatClient(queue=[first, same, changed, '{"acao": "atualiza"}'])
    c = Consolidator(store, embedder, llm, settings)
    store.add_episode("s1", "user", "gosto de café sem açúcar")
    assert c.run().inserted == 1
    store.add_episode("s1", "user", "gosto de café sem açúcar, já disse")
    rep = c.run()
    assert rep.duplicates == 1 and rep.inserted == 0
    store.add_episode("s1", "user", "mudei: agora gosto de café com açúcar")
    rep = c.run()
    assert rep.updated == 1
    active = store.list_facts()
    assert len(active) == 1 and "com açúcar" in active[0].text
    assert store.count_facts(status="superada") == 1


def test_placeholder_person_gets_named_later(store, embedder, settings):
    rep_llm = FakeChatClient(queue=[
        json.dumps({"fatos": [{"camada": "people", "pessoa": None, "relacao": "mãe", "tipo": "fato",
                               "texto": "A mãe de Leo mora em Contagem.", "importancia": 3, "sensibilidade": "normal"}]}),
        json.dumps({"fatos": [{"camada": "people", "pessoa": "Ana", "relacao": "mãe", "tipo": "fato",
                               "texto": "Ana, mãe de Leo, adora jardinagem.", "importancia": 3, "sensibilidade": "normal"}]}),
    ])
    c = Consolidator(store, embedder, rep_llm, settings)
    store.add_episode("s1", "user", "minha mãe mora em Contagem")
    c.run()
    store.add_episode("s1", "user", "minha mãe, a Ana, adora jardinagem")
    c.run()
    ents = [e for e in store.list_entities() if not e.is_owner]
    assert len(ents) == 1 and ents[0].name == "Ana" and ents[0].relation == "mãe" and not ents[0].placeholder
    assert len(store.list_facts(entity_id=ents[0].id)) == 2  # o placeholder "Mãe de Leo" virou Ana, com os fatos
