import json
import sqlite3

import numpy as np
import pytest

from brain.config import Settings
from brain.llm.client import FakeChatClient
from brain.llm.embedder import HashEmbedder
from brain.memory.consolidation import Consolidator
from brain.memory.graph import Kinship, parse_relation_word
from brain.memory.knowledge import KnowledgeBase, PersonRef, guess_gender
from brain.memory.models import PARENT_OF, PARTNER_OF, RELATED_TO, SIBLING_OF
from brain.memory.retrieval import Recall
from brain.memory.store import MemoryStore
from brain.memory.vector import NumpyIndex, build_vector_index


def _kb(settings, store, embedder) -> KnowledgeBase:
    kb = KnowledgeBase(store, embedder, settings)
    kb.ensure_owner()
    return kb


def _family(kb: KnowledgeBase):
    """Leo (dono) noivo de Larissa; Antônio e Rita pais de Leo; Ana e Carlos pais de Larissa;
    Pedro irmão de Leo; Bia filha de Pedro; Zé irmão de Antônio."""
    leo = kb.ensure_owner()
    lari = kb.person("Larissa", relation_to_owner="noiva")
    ant = kb.person("Antônio", relation_to_owner="pai")
    rita = kb.person("Rita", relation_to_owner="mãe")
    ana = kb.resolve_person(PersonRef(name="Ana", relation="mãe", of="Larissa"))
    carlos = kb.resolve_person(PersonRef(name="Carlos", relation="pai", of="Larissa"))
    pedro = kb.person("Pedro", relation_to_owner="irmão")
    bia = kb.resolve_person(PersonRef(name="Bia", relation="filha", of="Pedro"))
    ze = kb.resolve_person(PersonRef(name="Zé", relation="irmão", of="Antônio"))
    return dict(leo=leo, lari=lari, ant=ant, rita=rita, ana=ana, carlos=carlos, pedro=pedro, bia=bia, ze=ze)


def test_parse_relation_words():
    assert parse_relation_word("sogra") == ("parent_in_law", "F", None)
    assert parse_relation_word("Noivo") == ("partner", "M", "noivado")
    assert parse_relation_word("avó") == ("grandparent", "F", None)
    assert parse_relation_word("minha mãe") == ("parent", "F", None)
    assert parse_relation_word("gerente") is None
    assert guess_gender("Larissa") == "F" and guess_gender("Antônio") == "M" and guess_gender("Luca") == "M"


def test_kinship_labels_from_every_perspective(settings, store, embedder):
    kb = _kb(settings, store, embedder)
    f = _family(kb)
    kin = Kinship(store)
    lab = lambda a, b: kin.label(f[a].id, f[b].id)  # noqa: E731
    assert lab("leo", "lari") == "noiva" and lab("lari", "leo") == "noivo"
    assert lab("leo", "ana") == "sogra" and lab("ana", "leo") == "genro"
    assert lab("lari", "ana") == "mãe" and lab("lari", "ant") == "sogro" and lab("ant", "lari") == "nora"
    assert lab("leo", "pedro") == "irmão" and lab("lari", "pedro") == "cunhado" and lab("pedro", "lari") == "cunhada"
    assert lab("leo", "bia") == "sobrinha" and lab("bia", "leo") == "tio" and lab("bia", "ant") == "avô"
    assert lab("ant", "bia") == "neta" and lab("leo", "ze") == "tio" and lab("ze", "leo") == "sobrinho"
    assert lab("leo", "carlos") == "sogro" and lab("rita", "ana") is None  # consogras: sem caminho (ainda)


def test_relative_references_resolve_to_the_same_node(settings, store, embedder):
    kb = _kb(settings, store, embedder)
    f = _family(kb)
    # "minha sogra" (Leo) == "minha mãe" (Larissa) == "a mãe da Larissa" (qualquer um)
    a = kb.resolve_person("minha sogra", speaker=f["leo"])
    b = kb.resolve_person("minha mãe", speaker=f["lari"])
    c = kb.resolve_person(PersonRef(relation="mãe", of="Larissa"))
    assert a.id == b.id == c.id == f["ana"].id
    # um fato dito por qualquer um aparece para todos
    kb.add_fact(a, "Ana é professora.", predicate="profissão", value="professora")
    assert store.get_entity(f["ana"].id).attributes["profissão"] == "professora"
    assert "professora" in kb.profile(b, viewer=f["leo"]) and "sogra de Leo" in kb.profile(b, viewer=f["leo"])
    # pelo nome com relação errada não cria outra Ana: ajusta o grafo
    assert len(store.find_entities("Ana")) == 1


def test_placeholder_declared_then_structured_and_merged(settings, store, embedder):
    kb = _kb(settings, store, embedder)
    leo = kb.ensure_owner()
    # Leo fala da sogra ANTES de contar quem é a noiva: só uma relação declarada
    sogra = kb.resolve_person("minha sogra", speaker=leo)
    assert sogra.placeholder and sogra.gender == "F"
    assert [r.type for r in store.relations_of(sogra.id)] == [RELATED_TO]
    kb.add_fact(sogra, "A sogra de Leo faz um pão de queijo famoso.", importance=4)
    # agora a estrutura aparece: noiva Larissa, mãe dela Ana
    lari = kb.person("Larissa", relation_to_owner="noiva")
    ana = kb.resolve_person(PersonRef(name="Ana", relation="mãe", of="Larissa"))
    log = kb.normalize()
    assert any("fundido" in m or "virou estrutura" in m for m in log)
    assert store.get_entity(sogra.id) is None  # placeholder sumiu...
    assert [f.text for f in store.list_facts(entity_id=ana.id)] == ["A sogra de Leo faz um pão de queijo famoso."]  # ...e o fato está na Ana
    assert kb.label_for(leo, ana) == "sogra"


def test_placeholder_gets_named_when_the_person_shows_up(settings, store, embedder):
    kb = _kb(settings, store, embedder)
    leo = kb.ensure_owner()
    lari = kb.person("Larissa", relation_to_owner="noiva")
    ph = kb.resolve_person("minha sogra", speaker=leo)  # estrutural: mãe da Larissa, sem nome
    assert ph.placeholder and ph.name == "Sogra de Leo"
    # a própria Larissa: "minha mãe, Ana"
    ana = kb.resolve_person(PersonRef(name="Ana", relation="mãe"), speaker=lari)
    assert ana.id == ph.id and ana.name == "Ana" and not ana.placeholder
    # e Carlos é o pai: pessoa diferente (gênero), não funde com Ana
    carlos = kb.resolve_person(PersonRef(name="Carlos", relation="pai"), speaker=lari)
    assert carlos.id != ana.id and kb.label_for(leo, carlos) == "sogro"


def test_attribute_update_supersedes_and_story_dedup(settings, store, embedder):
    kb = _kb(settings, store, embedder)
    ant = kb.person("Antônio", relation_to_owner="pai")
    r1 = kb.add_fact(ant, "Antônio é engenheiro.", predicate="profissão", value="engenheiro")
    r2 = kb.add_fact(ant, "Antônio é engenheiro civil.", predicate="profissão", value="engenheiro")
    r3 = kb.add_fact(ant, "Antônio agora é aposentado.", predicate="profissão", value="aposentado")
    assert (r1.action, r2.action, r3.action) == ("inserido", "repetido", "atualizado")
    active = store.list_facts(entity_id=ant.id, predicate="profissão")
    assert len(active) == 1 and active[0].value == "aposentado" and store.count_facts(status="superada") == 1
    assert store.get_entity(ant.id).attributes["profissão"] == "aposentado"
    leo = kb.ensure_owner()
    d1 = kb.add_story("Pescaria", "Antônio levava Leo para pescar no rio aos domingos quando ele era criança.", [ant, leo], when="infância de Leo")
    d2 = kb.add_story("Pescaria", "Antônio levava Leo para pescar no rio aos domingos quando ele era criança.", [ant, leo])
    assert d1.id == d2.id and store.count_documents() == 1
    assert store.list_documents(entity_id=ant.id)[0].entity_ids == sorted([ant.id, leo.id]) or set(store.list_documents(entity_id=ant.id)[0].entity_ids) == {ant.id, leo.id}


def test_recall_uses_graph_and_stories(settings, store, embedder):
    kb = _kb(settings, store, embedder)
    f = _family(kb)
    kb.add_fact(f["ana"], "Ana adora jardinagem e cultiva rosas.", importance=4)
    kb.add_fact(f["ant"], "Antônio gosta de pescar.", importance=3)
    kb.add_story("Jardim de rosas", "Ana plantou um jardim de rosas no quintal e regava com a Larissa todo domingo.", [f["ana"], f["lari"]], when="infância da Larissa")
    recall = Recall(store, embedder, settings, kb=kb)
    res = recall.recall("o que a minha sogra gosta de fazer?", session_id="s", speaker=f["leo"])
    assert f["ana"].id in res.mentions.ids
    assert res.facts and res.facts[0].fact.entity_id == f["ana"].id
    ctx = recall.format_context(res, "Leo")
    assert "### Ana (sogra de Leo)" in ctx and "jardinagem" in ctx and "Jardim de rosas" in ctx
    # a mesma pergunta feita pela Larissa, com a palavra dela
    res2 = recall.recall("o que minha mãe gosta de fazer?", session_id="s", speaker=f["lari"])
    assert f["ana"].id in res2.mentions.ids
    assert "mãe de Larissa" in recall.format_context(res2, "Leo")


def test_consolidation_v2_speaker_aware(settings, store, embedder):
    kb = _kb(settings, store, embedder)
    leo = kb.ensure_owner()
    lari = kb.person("Larissa", relation_to_owner="noiva")
    extraction = json.dumps({
        "pessoas": [{"nome": "Ana", "genero": "F", "relacao": "mãe", "de": "Larissa"}],
        "relacoes": [{"a": "Ana", "tipo": "pai_mae_de", "b": "Larissa"}],
        "fatos": [
            {"sobre": {"relacao": "mãe", "de": "Larissa"}, "texto": "Ana é professora.", "atributo": "profissão", "valor": "professora", "importancia": 4},
            {"sobre": "Leo", "texto": "Leo gosta de café sem açúcar.", "tipo": "preferencia", "importancia": 3},
        ],
        "historias": [{"titulo": "Pão de queijo", "texto": "Ana ensinou a Larissa a fazer pão de queijo na cozinha da casa dela, numa tarde de chuva.", "participantes": ["Ana", "Larissa"], "quando": "quando Larissa era adolescente"}],
    }, ensure_ascii=False)
    store.add_episode("s1", "user", "minha mãe é professora e me ensinou a fazer pão de queijo", speaker_id=lari.id)
    c = Consolidator(store, embedder, FakeChatClient(queue=[extraction]), settings, kb=kb)
    rep = c.run()
    assert rep.errors == [] and rep.inserted == 2 and rep.stories == 1 and rep.relations == 1
    ana = store.find_entity("Ana")
    assert ana and kb.label_for(leo, ana) == "sogra" and ana.attributes["profissão"] == "professora"
    assert "Ana (mãe de Larissa)" in c._transcript(store.get_episodes([1])) or "Larissa (noiva de Leo)" in c._transcript(store.get_episodes([1]))
    assert store.list_documents(entity_id=ana.id)[0].title == "Pão de queijo"


def test_vector_backends_agree(tmp_path):
    rng = np.random.RandomState(0)
    vecs = {i: rng.randn(32).astype(np.float32) for i in range(1, 21)}
    conn = sqlite3.connect(":memory:")
    idx, msg = build_vector_index(conn, 32, "auto")
    np_idx = NumpyIndex(32)
    for i, v in vecs.items():
        idx.upsert("facts", i, v)
        np_idx.upsert("facts", i, v)
    q = vecs[7] + 0.05 * rng.randn(32).astype(np.float32)
    a = idx.search("facts", q, 5)
    b = np_idx.search("facts", q, 5)
    assert [i for i, _ in a] == [i for i, _ in b] and a[0][0] == 7
    assert all(abs(x[1] - y[1]) < 1e-3 for x, y in zip(a, b))
    idx.delete("facts", 7)
    assert idx.search("facts", q, 1)[0][0] != 7 and idx.count("facts") == 19


def test_store_vector_search_with_sqlite_vec_file(tmp_path, embedder):
    pytest.importorskip("sqlite_vec")
    store = MemoryStore(tmp_path / "v.db", vector_backend="sqlite_vec")
    from brain.memory.models import Fact

    texts = ["Leo gosta de café sem açúcar", "Antônio gosta de pescar", "O céu é azul"]
    ids = [store.add_fact(Fact(id=None, layer="life", text=t), embedder.embed([t])[0]).id for t in texts]
    assert store.vectors is not None and store.vectors.name == "sqlite-vec"
    hit = store.search_facts_vector(embedder.embed(["gosta de pescar"], kind="query")[0], top_n=1)
    assert hit[0][0] == ids[1]
    store.close()
    reopened = MemoryStore(tmp_path / "v.db", vector_backend="sqlite_vec")  # índice persistiu no arquivo
    assert reopened.vectors.count("facts") == 3
    reopened.close()


def test_migration_from_old_schema(tmp_path, settings, embedder):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE entities (id INTEGER PRIMARY KEY, name TEXT NOT NULL, relation TEXT, aliases TEXT NOT NULL DEFAULT '[]', notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
        CREATE UNIQUE INDEX idx_entities_name ON entities(lower(name));
        CREATE TABLE episodes (id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, ts TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, importance INTEGER NOT NULL DEFAULT 1, consolidated INTEGER NOT NULL DEFAULT 0, embedding BLOB);
        CREATE TABLE facts (id INTEGER PRIMARY KEY, layer TEXT NOT NULL, entity_id INTEGER, kind TEXT NOT NULL DEFAULT 'fato', text TEXT NOT NULL, importance INTEGER NOT NULL DEFAULT 3, confidence REAL NOT NULL DEFAULT 0.8, sensitivity TEXT NOT NULL DEFAULT 'normal', status TEXT NOT NULL DEFAULT 'ativa', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_accessed_at TEXT, access_count INTEGER NOT NULL DEFAULT 0, source_episode_ids TEXT NOT NULL DEFAULT '[]', embedding BLOB);
        CREATE VIRTUAL TABLE facts_fts USING fts5(text, content='facts', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
        CREATE TABLE faces (id INTEGER PRIMARY KEY, entity_id INTEGER NOT NULL, embedding BLOB NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO entities(name, relation, created_at) VALUES ('Antônio', 'pai', '2026-01-01T00:00:00+00:00');
    """)
    vec = embedder.embed(["Leo gosta de café sem açúcar"])[0]
    conn.execute("INSERT INTO facts(layer, kind, text, created_at, updated_at, embedding) VALUES ('owner','preferencia','Leo gosta de café sem açúcar','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',?)", (vec.tobytes(),))
    conn.execute("INSERT INTO facts(layer, entity_id, kind, text, created_at, updated_at, embedding) VALUES ('people',1,'fato','Antônio gosta de pescar','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',?)", (embedder.embed(["Antônio gosta de pescar"])[0].tobytes(),))
    conn.commit()
    conn.close()

    store = MemoryStore(path, vector_backend="numpy")
    cols = {r[1] for r in store.conn.execute("PRAGMA table_info(entities)")}
    assert {"type", "gender", "attributes", "is_owner", "placeholder"} <= cols
    assert store.vectors is not None and store.vectors.count("facts") == 2  # índice reconstruído dos BLOBs antigos
    kb = KnowledgeBase(store, embedder, settings)
    leo = kb.ensure_owner()
    ant = store.find_entity("Antônio")
    assert kb.label_for(leo, ant) == "pai"  # rótulo antigo virou aresta no grafo
    assert store.list_facts(entity_id=leo.id)[0].text == "Leo gosta de café sem açúcar"  # fato do dono pendurado no nó dele
    assert kb.resolve_person("meu pai", speaker=leo).id == ant.id
    store.close()
