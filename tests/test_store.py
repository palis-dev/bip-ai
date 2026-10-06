from brain.memory.models import Fact
from brain.memory.store import fts_query


def test_entities_upsert_and_lookup(store):
    e = store.upsert_entity("Larissa", relation="noiva", aliases=["Lari"])
    assert e.id is not None
    assert store.find_entity("lari").id == e.id
    assert store.find_entity("LARISSA").id == e.id
    assert store.find_entity_by_relation("Noiva").id == e.id
    e2 = store.upsert_entity("larissa", aliases=["Lá"])
    assert e2.id == e.id and set(e2.aliases) == {"Lari", "Lá"} and e2.relation == "noiva"


def test_fact_fts_ignores_accents(store, embedder):
    vec = embedder.embed(["A mãe de Leo se chama Ana"])[0]
    f = store.add_fact(Fact(id=None, layer="people", text="A mãe de Leo se chama Ana"), vec)
    hits = store.search_facts_text("quem e a mae do leo")
    assert hits and hits[0][0] == f.id
    assert fts_query("quem é a mãe?") == '"quem" OR "mae"'


def test_vector_search_filters_by_layer_and_entity(store, embedder):
    e = store.upsert_entity("Antônio", relation="pai")
    texts = [("owner", None, "Leo gosta de café sem açúcar"), ("people", e.id, "Antônio gosta de pescar"), ("world", None, "O céu é azul")]
    for layer, eid, t in texts:
        store.add_fact(Fact(id=None, layer=layer, entity_id=eid, text=t), embedder.embed([t])[0])
    q = embedder.embed(["gosta de pescar"], kind="query")[0]
    top = store.search_facts_vector(q, top_n=1)
    assert store.get_fact(top[0][0]).text == "Antônio gosta de pescar"
    only_owner = store.search_facts_vector(q, top_n=5, layers=["owner"])
    assert all(store.get_fact(i).layer == "owner" for i, _ in only_owner)
    only_e = store.search_facts_vector(q, top_n=5, entity_id=e.id)
    assert [store.get_fact(i).entity_id for i, _ in only_e] == [e.id]


def test_supersede_hides_from_search(store, embedder):
    t = "Leo gosta de café com açúcar"
    f = store.add_fact(Fact(id=None, layer="owner", text=t), embedder.embed([t])[0])
    store.supersede_fact(f.id)
    assert store.search_facts_vector(embedder.embed([t], kind="query")[0]) == []
    assert store.search_facts_text(t) == []
    assert store.count_facts() == 0 and store.count_facts(status="superada") == 1


def test_episodes_and_turn_log(store, embedder):
    v = embedder.embed(["oi"])[0]
    store.add_episode("s1", "user", "oi", embedding=v)
    store.add_episode("s1", "robot", "[feliz] oi!")
    assert [e.role for e in store.recent_episodes("s1", 10)] == ["user", "robot"]
    assert len(store.unconsolidated_episodes()) == 2
    store.mark_consolidated([e.id for e in store.unconsolidated_episodes()])
    assert store.unconsolidated_episodes() == []
    tid = store.log_turn("s1", "oi", "local", {"local": 0.9}, "fake", 0.1, False)
    store.set_feedback(tid, "bom")
    store.set_label(tid, "local")
    assert store.labeled_turns()[0]["label"] == "local"
    assert store.route_stats() == {"local": 1}
