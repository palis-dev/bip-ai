"""Professor do roteador: usa a LLM da nuvem para rotular falas registradas no turn_log.

    python -m brain.router.teacher            # rotula turnos sem label e grava no banco
    python -m brain.router.teacher --export data/rotulados.jsonl

Fluxo de melhoria contínua:
  conversas reais -> turn_log -> teacher rotula (ou você corrige com /feedback) -> train -> roteador melhor.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from brain.config import load_settings
from brain.llm.client import ChatClient, build_cloud_client
from brain.memory.consolidation import extract_json
from brain.memory.store import MemoryStore

from .classifier import ROUTES

TEACHER_SYSTEM = """Você rotula perguntas feitas a um mini robô doméstico que roda um modelo de linguagem pequeno (4B) localmente.
Para cada pergunta decida a melhor rota:
- "local": conversa, afeto, memória pessoal, fatos simples, pedidos curtos. O modelo pequeno dá conta.
- "local_think": precisa de um raciocínio curto (contas, lógica, planejamento simples) que o modelo pequeno resolve pensando mais.
- "cloud": precisa de conhecimento amplo/atualizado, textos longos, código, assuntos técnicos, médicos ou jurídicos. Vale consultar um modelo grande.
Responda SOMENTE com JSON: {"rotulos": [{"id": <id>, "rota": "local|local_think|cloud"}]}"""


def label_batch(llm: ChatClient, items: list[tuple[int, str]]) -> dict[int, str]:
    payload = "\n".join(f'{i}: "{t}"' for i, t in items)
    res = llm.chat(
        [{"role": "system", "content": TEACHER_SYSTEM}, {"role": "user", "content": payload}],
        json_mode=True, max_tokens=800,
    )
    data = extract_json(res.text) or {}
    out: dict[int, str] = {}
    for r in (data.get("rotulos") if isinstance(data, dict) else []) or []:
        try:
            i, route = int(r["id"]), str(r["rota"])
        except (KeyError, TypeError, ValueError):
            continue
        if route in ROUTES:
            out[i] = route
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--export", type=Path, default=None, help="também exporta tudo que está rotulado para um JSONL")
    args = ap.parse_args(argv)

    s = load_settings()
    llm = build_cloud_client(s)
    if llm is None:
        raise SystemExit("defina OPENAI_API_KEY para usar o professor")
    store = MemoryStore(s.db_path)
    rows = store.unlabeled_turns(limit=args.limit)
    items = [(int(r["id"]), r["user_text"]) for r in rows]
    n = 0
    for i in range(0, len(items), 25):
        labels = label_batch(llm, items[i : i + 25])
        for tid, route in labels.items():
            store.set_label(tid, route)
            n += 1
    print(f"{n} turnos rotulados")
    if args.export:
        with args.export.open("w", encoding="utf-8") as f:
            for r in store.labeled_turns():
                f.write(json.dumps({"texto": r["user_text"], "rota": r["label"]}, ensure_ascii=False) + "\n")
        print(f"exportado para {args.export}")
    store.close()


if __name__ == "__main__":
    main()
