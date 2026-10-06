from brain.memory.entities import detect_entities
from brain.memory.models import Fact
from brain.memory.retrieval import Recall


def _seed(store, embedder):
    pai = store.upsert_entity("Antônio", relation="pai")
    mae = store.upsert_entity("Ana", relation="mãe", aliases=["Aninha"])
    facts = [
        ("owner", None, "Leo gosta de café sem açúcar", 4),
        ("owner", None, "Leo trabalha com engenharia de software", 3),
        ("people", pai.id, "Antônio gosta de pescar no fim de semana", 3),
        ("people", mae.id, "Ana faz aniversário em março", 5),
        ("life", None, "A casa tem um quintal com uma mangueira", 2),
        ("world", None, "Café é feito a partir de grãos torrados", 1),
    ]
    for layer, eid, t, imp in facts:
        store.add_fact(Fact(id=None, layer=layer, entity_id=eid, text=t, importance=imp), embedder.embed([t])[0])
    return pai, mae


def test_detect_entities_by_name_alias_and_relation(store, embedder):
    pai, mae = _seed(store, embedder)
    m = detect_entities("Vou ligar pra Aninha e pro meu pai hoje", store)
    assert m.ids == {pai.id, mae.id}
    m2 = detect_entities("minha irmã chega amanhã", store)
    assert m2.entities == [] and m2.unknown_relations == ["irmã"]


def test_recall_boosts_mentioned_person(store, embedder, settings):
    pai, mae = _seed(store, embedder)
    recall = Recall(store, embedder, settings)
    res = recall.recall("o que meu pai gosta de fazer?", session_id="s1")
    assert res.facts, "deveria lembrar algo"
    assert res.facts[0].fact.entity_id == pai.id
    assert res.mentions.ids == {pai.id}
    ctx = recall.format_context(res, "Leo")
    assert "### Antônio" in ctx and "Antônio gosta de pescar" in ctx  # ficha da pessoa citada


def test_recall_lexical_match_with_accents(store, embedder, settings):
    _seed(store, embedder)
    recall = Recall(store, embedder, settings)
    res = recall.recall("quando é o aniversario da Ana?", session_id="s1")
    assert any("aniversário em março" in rf.fact.text for rf in res.facts)
    assert res.top_similarity > 0


def test_recall_touches_access_counters(store, embedder, settings):
    _seed(store, embedder)
    recall = Recall(store, embedder, settings)
    res = recall.recall("como o Leo gosta do café?", session_id="s1")
    fid = res.facts[0].fact.id
    assert store.get_fact(fid).access_count == 1
