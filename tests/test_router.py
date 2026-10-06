import numpy as np

from brain.router.classifier import ROUTES, Router
from brain.router.features import SCALAR_NAMES, scalar_features
from brain.router.train import load_jsonl, seed_path, train


def test_scalar_features_shape_and_ranges():
    f = scalar_features("Qual a cotação do dólar hoje?", mem_top=0.3, mem_hits=2, entities=0)
    assert f.shape == (len(SCALAR_NAMES),)
    assert float(f.min()) >= 0.0 and float(f.max()) <= 1.0
    assert f[SCALAR_NAMES.index("world_kw")] > 0 and f[SCALAR_NAMES.index("question")] == 1.0


def test_heuristic_router_without_model(settings, embedder):
    r = Router(settings)
    assert r.load() is False
    emb = embedder.embed(["x"])[0]
    world = r.decide("Qual a cotação do dólar hoje?", emb, cloud_available=True)
    personal = r.decide("Lembra o nome da minha noiva?", emb, mem_top=0.8, mem_hits=3, entities=1)
    math = r.decide("Quanto é 15% de 240?", emb)
    assert world.route == "cloud" and world.source == "heuristica"
    assert personal.route == "local"
    assert math.route == "local_think"
    offline = r.decide("Qual a cotação do dólar hoje?", emb, cloud_available=False)
    assert offline.route == "local_think" and offline.source == "forcado"


def test_train_and_predict_with_fake_embedder(settings, embedder):
    rows = load_jsonl(seed_path())
    assert len(rows) > 100 and {r["rota"] for r in rows} == set(ROUTES)
    metrics = train(rows, embedder, settings, out=settings.router_model_path, verbose=False)
    assert metrics["n"] == len(rows)
    assert metrics["accuracy"] > 0.6  # embedder de hashing não entende semântica; o real vai bem mais alto
    r = Router(settings)
    assert r.load() is True
    emb = embedder.embed(["Explique em detalhes como funciona o mecanismo de atenção dos transformers"], kind="query")[0]
    d = r.decide("Explique em detalhes como funciona o mecanismo de atenção dos transformers", emb)
    assert d.source == "modelo" and set(d.probs) == set(ROUTES) and abs(sum(d.probs.values()) - 1) < 1e-4
    assert d.route == "cloud"
    emb2 = embedder.embed(["Oi Bip, bom dia!"], kind="query")[0]
    assert r.decide("Oi Bip, bom dia!", emb2, mem_top=0.3).route == "local"


def test_model_falls_back_when_dimension_mismatch(settings, embedder):
    rows = load_jsonl(seed_path())
    train(rows, embedder, settings, out=settings.router_model_path, verbose=False)
    r = Router(settings)
    r.load()
    d = r.decide("Qual a cotação do dólar hoje?", np.zeros(64, dtype=np.float32))
    assert d.source == "heuristica"


def test_model_ignored_when_trained_with_other_embedder(settings, embedder):
    rows = load_jsonl(seed_path())
    train(rows, embedder, settings, out=settings.router_model_path, verbose=False)
    r = Router(settings, embed_name="embeddinggemma")
    assert r.load() is False and r.warning and "hash-256" in r.warning
    assert Router(settings, embed_name=embedder.name).load() is True
