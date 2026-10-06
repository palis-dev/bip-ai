"""Treina o roteador local/nuvem.

    python -m brain.router.train                       # usa brain/router/data/seed.jsonl + turnos rotulados no banco
    python -m brain.router.train --data meu.jsonl      # outro dataset
    python -m brain.router.train --fake                # embedder de teste (sem Ollama), só para validar o pipeline

Formato do JSONL: {"texto": "...", "rota": "local|local_think|cloud", "memoria": 0.0-1.0, "pessoas": 0|1}
("memoria" simula a similaridade máxima que a memória encontrou; "pessoas" se cita alguém conhecido.)
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from importlib import resources
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import StratifiedKFold, cross_val_predict

from brain.config import Settings, load_settings
from brain.llm.embedder import Embedder, HashEmbedder, build_embedder
from brain.memory.store import MemoryStore

from .classifier import ROUTES, Router
from .features import feature_vector, scalar_features

DEFAULT_MEM = {"local": 0.5, "local_think": 0.2, "cloud": 0.15}


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def seed_path() -> Path:
    return Path(str(resources.files("brain.router").joinpath("data/seed.jsonl")))


def rows_from_store(settings: Settings) -> list[dict]:
    if not settings.db_path.exists():
        return []
    store = MemoryStore(settings.db_path)
    try:
        return [{"texto": r["user_text"], "rota": r["label"]} for r in store.labeled_turns() if r["label"] in ROUTES]
    finally:
        store.close()


def build_dataset(rows: list[dict], embedder: Embedder, seed: int = 7) -> tuple[np.ndarray, np.ndarray]:
    rng = random.Random(seed)
    texts = [r["texto"] for r in rows]
    embs = embedder.embed(texts, kind="query")
    X, y = [], []
    for r, e in zip(rows, embs):
        route = r["rota"]
        mem = float(r.get("memoria", DEFAULT_MEM[route]))
        mem = min(1.0, max(0.0, mem + rng.uniform(-0.08, 0.08)))
        hits = int(round(mem * 6))
        sc = scalar_features(r["texto"], mem_top=mem, mem_hits=hits, entities=int(r.get("pessoas", 0)))
        X.append(feature_vector(e, sc))
        y.append(route)
    return np.stack(X), np.asarray(y)


def train(rows: list[dict], embedder: Embedder, settings: Settings, out: Path | None = None, verbose: bool = True) -> dict:
    X, y = build_dataset(rows, embedder)
    counts = Counter(map(str, y))
    if verbose:
        print(f"{len(y)} exemplos: {dict(counts)}  | dim={X.shape[1]}  | embedder={embedder.name}")
    clf = LogisticRegression(C=2.0, max_iter=3000, class_weight="balanced")
    n_splits = max(2, min(5, min(counts.values())))
    cv = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=7)
    pred = cross_val_predict(clf, X, y, cv=cv)
    report = classification_report(y, pred, labels=list(ROUTES), output_dict=True, zero_division=0)
    cm = confusion_matrix(y, pred, labels=list(ROUTES))
    if verbose:
        print(classification_report(y, pred, labels=list(ROUTES), zero_division=0))
        print("matriz de confusão (linhas = real, colunas = previsto) na ordem", ROUTES)
        print(cm)
    clf.fit(X, y)
    metrics = {"accuracy": float(report["accuracy"]), "f1_macro": float(report["macro avg"]["f1-score"]), "n": int(len(y))}
    router = Router(settings, model_path=out)
    router.save(clf, embed_name=embedder.name, dim=X.shape[1] - len(scalar_features("x")), metrics=metrics)
    if verbose:
        print(f"modelo salvo em {router.model_path} (acc={metrics['accuracy']:.2f}, f1={metrics['f1_macro']:.2f})")
    return metrics


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Treina o roteador local/nuvem")
    ap.add_argument("--data", type=Path, default=None, help="JSONL extra (além do seed)")
    ap.add_argument("--no-seed", action="store_true", help="não usa o seed.jsonl embutido")
    ap.add_argument("--no-log", action="store_true", help="não usa turnos rotulados do banco")
    ap.add_argument("--out", type=Path, default=None, help="caminho do .joblib (padrão: ROBO_ROUTER_MODEL_PATH)")
    ap.add_argument("--fake", action="store_true", help="usa HashEmbedder (sem servidor de embeddings)")
    args = ap.parse_args(argv)

    settings = load_settings()
    rows: list[dict] = []
    if not args.no_seed:
        rows += load_jsonl(seed_path())
    if args.data:
        rows += load_jsonl(args.data)
    if not args.no_log:
        rows += rows_from_store(settings)
    rows = [r for r in rows if r.get("rota") in ROUTES and r.get("texto")]
    if len(rows) < 10:
        raise SystemExit("poucos exemplos para treinar")

    embedder: Embedder = HashEmbedder(settings.embed_dimensions or 256) if args.fake else build_embedder(settings)
    train(rows, embedder, settings, out=args.out)


if __name__ == "__main__":
    main()
