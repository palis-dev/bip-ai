"""Roteador local/nuvem: decide se a fala é respondida pelo cérebro local, pelo cérebro local em modo
thinking, ou se vale consultar a LLM da nuvem para enriquecer.

Dois estágios:
  1. Classificador treinado por você (regressão logística sobre embedding + features) —
     se não houver modelo treinado ainda, cai numa heurística por palavras-chave.
  2. Auto-escalação: o modelo local pode começar a resposta com [[AJUDA]] quando não
     se sente seguro; o agente então repete a pergunta na nuvem (se disponível).

Rotas:
  local        -> resposta rápida (thinking desligado)
  local_think  -> raciocínio local (mais lento, para lógica/planejamento curto)
  cloud        -> OpenAI via API (conhecimento amplo, atualidade, tarefas longas)
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

import joblib
import numpy as np

from brain.config import Settings

from .features import feature_vector, scalar_features

ROUTES: tuple[str, ...] = ("local", "local_think", "cloud")


@dataclass
class RouteDecision:
    route: str
    probs: dict[str, float]
    source: str  # "modelo" | "heuristica" | "forcado"
    reasons: list[str] = field(default_factory=list)

    def describe(self) -> str:
        p = ", ".join(f"{k}={v:.2f}" for k, v in self.probs.items())
        why = f" ({'; '.join(self.reasons)})" if self.reasons else ""
        return f"{self.route} via {self.source} [{p}]{why}"


class Router:
    def __init__(self, settings: Settings, model_path: str | Path | None = None, embed_name: str | None = None) -> None:
        self.s = settings
        self.model_path = Path(model_path or settings.router_model_path)
        self.embed_name = embed_name  # se informado, o modelo só é usado se foi treinado com este embedder
        self.bundle: dict | None = None
        self.warning: str | None = None

    # ----------------------------------------------------------- modelo
    def load(self) -> bool:
        """Carrega o .joblib. Retorna True se há um modelo utilizável."""
        self.bundle = None
        self.warning = None
        if not self.model_path.exists():
            return False
        bundle = joblib.load(self.model_path)
        trained_with = bundle.get("embed_model")
        if self.embed_name and trained_with and trained_with != self.embed_name:
            self.warning = (
                f"roteador em {self.model_path} foi treinado com '{trained_with}', mas o embedder atual é "
                f"'{self.embed_name}'; usando heurística. Retreine: python -m brain.router.train"
            )
            return False
        self.bundle = bundle
        return True

    @property
    def loaded(self) -> bool:
        return self.bundle is not None

    def save(self, clf, embed_name: str, dim: int, metrics: dict | None = None) -> None:
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        self.bundle = {
            "clf": clf,
            "embed_model": embed_name,
            "dim": int(dim),
            "classes": list(clf.classes_),
            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "metrics": metrics or {},
        }
        joblib.dump(self.bundle, self.model_path)

    # ---------------------------------------------------------- decisão
    def decide(
        self,
        text: str,
        embedding: np.ndarray,
        *,
        mem_top: float = 0.0,
        mem_hits: int = 0,
        entities: int = 0,
        cloud_available: bool = True,
        intelligence: int | None = None,
    ) -> RouteDecision:
        """`intelligence` (0..100, do perfil) desloca a decisão: alto = consulta a nuvem com mais frequência;
        baixo = fica no cérebro local; <= 10 = nuvem desligada."""
        bias = 0.0 if intelligence is None else max(-1.0, min(1.0, (intelligence - 50) / 50.0))
        scalars = scalar_features(text, mem_top=mem_top, mem_hits=mem_hits, entities=entities)
        if self.bundle is not None and self.bundle.get("dim") == len(embedding):
            decision = self._decide_model(embedding, scalars, bias)
        else:
            decision = self._decide_heuristic(scalars, bias)
        if intelligence is not None and intelligence <= 10 and decision.route == "cloud":
            decision = RouteDecision(route="local_think", probs=decision.probs, source="forcado",
                                     reasons=[*decision.reasons, "inteligência mínima: nuvem desligada no perfil"])
        if decision.route == "cloud" and not cloud_available:
            decision = RouteDecision(
                route="local_think", probs=decision.probs, source="forcado",
                reasons=[*decision.reasons, "nuvem indisponível -> raciocínio local"],
            )
        return decision

    @staticmethod
    def _bias_reason(bias: float) -> str | None:
        if bias >= 0.3:
            return "inteligência alta: favorece a nuvem"
        if bias <= -0.3:
            return "inteligência baixa: favorece o local"
        return None

    def _decide_model(self, embedding: np.ndarray, scalars: np.ndarray, bias: float = 0.0) -> RouteDecision:
        clf = self.bundle["clf"]  # type: ignore[index]
        x = feature_vector(embedding, scalars)[None, :]
        proba = clf.predict_proba(x)[0]
        probs = {str(c): float(p) for c, p in zip(clf.classes_, proba)}
        for r in ROUTES:
            probs.setdefault(r, 0.0)
        # inteligência 100 -> limiar ~0.2 (quase qualquer dúvida vai à nuvem); 0 -> ~0.9
        cloud_thr = self.s.router_cloud_threshold + (0.2 if self.s.frugal else 0.0) - 0.35 * bias
        cloud_thr = max(0.15, min(0.95, cloud_thr))
        reasons: list[str] = []
        if (r := self._bias_reason(bias)):
            reasons.append(r)
        if probs["cloud"] >= cloud_thr:
            route = "cloud"
        elif probs["local_think"] >= self.s.router_think_threshold and probs["local_think"] >= probs["local"]:
            route = "local_think"
        else:
            route = max(("local", "local_think"), key=lambda r: probs[r])
            if probs["cloud"] > probs[route]:
                reasons.append(f"nuvem abaixo do limiar {cloud_thr:.2f}")
        return RouteDecision(route=route, probs=probs, source="modelo", reasons=reasons)

    def _decide_heuristic(self, scalars: np.ndarray, bias: float = 0.0) -> RouteDecision:
        f = dict(zip(
            ["len", "question", "digits", "world_kw", "hard_kw", "personal_kw", "mem_top", "mem_hits",
             "entity", "code", "math", "sentences", "imperative"], scalars.tolist()))
        reasons: list[str] = []
        cloud, think, local = 0.05, 0.05, 0.5
        if f["world_kw"] > 0:
            cloud += 0.5 * f["world_kw"]
            local -= 0.2
            reasons.append("palavras de atualidade")
        complexity = max(f["hard_kw"], f["code"], f["imperative"])
        if complexity > 0:
            think += 0.35 * complexity
            cloud += 0.15 * f["hard_kw"] + (0.3 if f["hard_kw"] >= 1.0 else 0.0) + 0.2 * f["code"]
            local -= 0.15
            reasons.append("tarefa complexa")
        if f["math"]:
            think += 0.4
            reasons.append("conta")
        if f["len"] > 0.6:
            cloud += 0.15
            reasons.append("pergunta longa")
        personal = max(f["personal_kw"], f["entity"], f["mem_top"] if f["mem_top"] > 0.45 else 0.0)
        if personal > 0:
            local += 0.35 * personal
            reasons.append("contexto pessoal/memória")
        if self.s.frugal:
            cloud *= 0.8
        if bias:
            # inteligência alta: nuvem pesa até ~2x e perguntas abertas ganham um empurrão; baixa: nuvem quase some
            cloud *= 1.0 + 0.9 * bias
            if bias > 0 and f["question"] > 0 and personal == 0:
                cloud += 0.3 * bias
            if (r := self._bias_reason(bias)):
                reasons.append(r)
        raw = {"local": max(local, 0.01), "local_think": max(think, 0.01), "cloud": max(cloud, 0.01)}
        total = sum(raw.values())
        probs = {k: v / total for k, v in raw.items()}
        route = max(probs, key=lambda k: probs[k])
        return RouteDecision(route=route, probs=probs, source="heuristica", reasons=reasons)
