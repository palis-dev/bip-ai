from brain.guard.privacy import minimize_for_cloud, restore_names, scrub_pii
from brain.memory.models import Entity, Fact, RetrievedFact


def test_scrub_pii():
    assert scrub_pii("meu cpf é 123.456.789-09 e o email leo@x.com") == "meu cpf é [CPF] e o email [EMAIL]"
    assert "[TELEFONE]" in scrub_pii("liga pra (31) 99999-8888")


def test_minimize_drops_private_and_pseudonymizes():
    lari = Entity(id=1, name="Larissa", relation="noiva", aliases=["Lari"])
    facts = [
        RetrievedFact(fact=Fact(id=1, layer="people", entity_id=1, text="Larissa adora chocolate meio amargo"), score=0.9, entity=lari),
        RetrievedFact(fact=Fact(id=2, layer="owner", text="Leo tem pressão alta", sensitivity="privada"), score=0.8),
        RetrievedFact(fact=Fact(id=3, layer="owner", text="Leo gosta de café sem açúcar"), score=0.7),
    ]
    ctx = minimize_for_cloud("O que eu dou de presente pra Lari? Leo aqui.", facts, [lari], "Leo")
    assert ctx.dropped_private == 1
    assert ctx.memory_lines == ["[NOIVA] (noiva): [NOIVA] adora chocolate meio amargo", "[DONO] gosta de café sem açúcar"]
    assert ctx.user_text == "O que eu dou de presente pra [NOIVA]? [DONO] aqui."
    assert ctx.name_map == {"[DONO]": "Leo", "[NOIVA]": "Larissa"}
    assert restore_names("Dá um chocolate pra [NOIVA], [DONO]!", ctx.name_map) == "Dá um chocolate pra Larissa, Leo!"


def test_minimize_without_pseudonyms_keeps_names():
    ctx = minimize_for_cloud("oi Leo", [], [], "Leo", pseudonymize=False)
    assert ctx.user_text == "oi Leo" and ctx.name_map == {}
