"""Mede o cérebro local no SEU Mac (M1 16 GB) e recomenda o modelo.

    .venv/bin/python scripts/bench.py                       # compara 9B e 4B (precisa dos dois baixados) + embeddings
    .venv/bin/python scripts/bench.py --modelos qwen3.5:9b qwen3.5:9b-nvfp4
    .venv/bin/python scripts/bench.py --rapido              # só o modelo do .env

Feche o Bip antes de rodar (o benchmark descarrega os modelos da memória para medir justo).
Usa a API nativa do Ollama (que devolve os tempos exatos de leitura do prompt e de geração) com o MESMO contexto
(`ROBO_LOCAL_NUM_CTX`) que o Bip usa de verdade. Mede: tempo de carregar, memória ocupada, velocidade de leitura do
prompt (prefill) e de geração (decode), e estima quanto uma fala típica leva — prompt de ~1.200 tokens (persona +
memórias + histórico) e resposta de ~60 tokens. No fim recomenda o modelo mais inteligente que passa nos seus limites.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rich.console import Console  # noqa: E402
from rich.table import Table  # noqa: E402

from brain.config import load_settings  # noqa: E402
from brain.llm import ollama_tune as ot  # noqa: E402
from brain.llm.embedder import build_embedder  # noqa: E402

# Do mais inteligente para o menos: a recomendação é o PRIMEIRO que passa nos limites.
CANDIDATOS = ["qwen3.5:9b", "qwen3.5:4b"]
MIN_TPS = 8.0  # abaixo disso a resposta de 60 tokens passa de ~8 s só na geração
TURNO_PROMPT, TURNO_RESPOSTA = 1200, 60

PERSONA = (
    "Você é o Bip, um mini robô de estimação fofo, curioso e carinhoso. Fala em português do Brasil, em frases curtas, "
    "com a emoção entre colchetes no começo. Você lembra da família e conversa de forma natural.\n\n## Memórias\n"
)
FATOS = [
    "Leo gosta de café sem açúcar e acorda cedo", "Larissa adora chocolate meio amargo e filmes de suspense",
    "O pai de Leo se chama Antônio e adora pescar nos fins de semana", "A casa tem um quintal com uma mangueira grande",
    "O gato da família dorme no sofá da sala todas as tardes", "Leo trabalha com inteligência artificial e faz vídeos educativos",
    "A mãe da Larissa faz aniversário em março e gosta de bolo de laranja", "No sábado passado eles foram à feira e compraram pastel",
]


def memoria_total_gb() -> float:
    try:
        if sys.platform == "darwin":
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5).stdout) / 1e9
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    except Exception:  # noqa: BLE001
        return 16.0


def prompt_tipico(variacao: str) -> list[dict]:
    linhas = [f"- {FATOS[i % len(FATOS)]} (anotação {i + 1})" for i in range(64)]
    return [{"role": "system", "content": PERSONA + "\n".join(linhas)},
            {"role": "user", "content": variacao}]


@dataclass
class Medida:
    modelo: str
    efetivo: str = ""
    carregar_s: float = 0.0
    memoria_gb: float = 0.0
    contexto: int = 0
    prefill_tps: float = 0.0
    decode_tps: float = 0.0
    prompt_tokens: int = 0
    turno_s: float = 0.0  # estimativa: ler ~1.200 tokens + gerar ~60
    erro: str = ""


def descarregar_tudo(base: str) -> None:
    try:
        carregados = ot.loaded_models(base)
    except Exception:  # noqa: BLE001
        return
    for m in carregados:
        for path, body in (("/api/generate", {"model": m["name"], "prompt": "", "keep_alive": 0, "stream": False}),
                           ("/api/embed", {"model": m["name"], "input": "x", "keep_alive": 0})):
            try:
                ot._call(base, path, body, timeout=30)  # noqa: SLF001
                break
            except Exception:  # noqa: BLE001
                continue


def medir(base: str, modelo: str, num_ctx: int | None) -> Medida:
    r = Medida(modelo)
    try:
        instalados = ot.installed_models(base)
    except Exception as exc:  # noqa: BLE001
        r.erro = f"Ollama não responde em {base} ({str(exc)[:50]})"
        return r
    if not ot.has_model(instalados, modelo):
        r.erro = f"ausente — ollama pull {modelo}"
        return r
    r.efetivo, _ = ot._resolve(base, modelo, num_ctx)  # noqa: SLF001 - o mesmo modelo derivado que o Bip usa
    descarregar_tudo(base)  # medição justa: carregamento "a frio", sem outro modelo disputando memória
    try:
        t0 = time.perf_counter()
        ot._call(base, "/api/generate", {"model": r.efetivo, "prompt": "", "keep_alive": "10m", "stream": False}, timeout=300)  # noqa: SLF001
        r.carregar_s = time.perf_counter() - t0
        for m in ot.loaded_models(base):
            if m["name"].split(":")[0] == r.efetivo.split(":")[0]:
                r.memoria_gb = int(m.get("size") or 0) / 1e9
                r.contexto = int(m.get("context_length") or 0)
        tps, prefill = [], 0.0
        for i, pergunta in enumerate(("Me conta, em duas frases, o que o papai do Leo gosta de fazer?",
                                      "E a Larissa, o que ela costuma comer de sobremesa?")):
            d = ot._call(base, "/api/chat", {"model": r.efetivo, "messages": prompt_tipico(pergunta), "stream": False, "think": False,  # noqa: SLF001
                                             "keep_alive": "10m", "options": {"num_predict": 120, "temperature": 0.7}}, timeout=300)
            if i == 0:  # só a 1ª chamada lê o prompt inteiro (a 2ª reaproveita o cache do começo igual)
                r.prompt_tokens = int(d.get("prompt_eval_count") or 0)
                prefill = r.prompt_tokens / max((d.get("prompt_eval_duration") or 1) / 1e9, 1e-6)
            tps.append(int(d.get("eval_count") or 0) / max((d.get("eval_duration") or 1) / 1e9, 1e-6))
        r.prefill_tps, r.decode_tps = prefill, sum(tps) / len(tps)
        r.turno_s = TURNO_PROMPT / max(r.prefill_tps, 1e-6) + TURNO_RESPOSTA / max(r.decode_tps, 1e-6)
    except Exception as exc:  # noqa: BLE001
        r.erro = str(exc)[:80]
    return r


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modelos", nargs="+", help="modelos a comparar, do mais inteligente para o menos (padrão: 9B e 4B)")
    ap.add_argument("--rapido", action="store_true", help="só o modelo do .env")
    ap.add_argument("--min-tps", type=float, default=MIN_TPS, help="velocidade mínima de geração aceitável (tok/s)")
    ap.add_argument("--orcamento-gb", type=float, default=None, help="memória máxima do cérebro (padrão: ~55%% da RAM)")
    args = ap.parse_args()

    s = load_settings()
    console = Console()
    base = ot.native_base(s.local_base_url)
    ram = memoria_total_gb()
    orcamento = args.orcamento_gb or round(ram * 0.55, 1)
    modelos = [s.local_model] if args.rapido else (args.modelos or CANDIDATOS)
    console.print(f"[bold]bench[/bold] · {sys.platform} · {ram:.0f} GB de RAM · orçamento do cérebro {orcamento} GB · contexto {s.local_num_ctx} · {base}")

    medidas = [medir(base, m, s.local_num_ctx) for m in modelos]
    tabela = Table(title="cérebro local")
    for col in ("modelo", "carregar", "memória", "ler prompt", "gerar", f"fala típica ({TURNO_PROMPT}→{TURNO_RESPOSTA} tok)"):
        tabela.add_column(col)
    for r in medidas:
        if r.erro:
            tabela.add_row(r.modelo, "—", "—", "—", "—", f"[red]{r.erro}[/red]")
            continue
        tabela.add_row(r.modelo, f"{r.carregar_s:.1f} s", f"{r.memoria_gb:.1f} GB (ctx {r.contexto})", f"{r.prefill_tps:.0f} tok/s",
                       f"{r.decode_tps:.1f} tok/s", f"{r.turno_s:.1f} s")
    console.print(tabela)

    ok = [r for r in medidas if not r.erro]
    boas = [r for r in ok if r.decode_tps >= args.min_tps and r.memoria_gb <= orcamento]
    if boas:
        r = boas[0]
        console.print(f"\n[green]recomendado:[/green] ROBO_LOCAL_MODEL={r.modelo}   "
                      f"(o mais inteligente com ≥ {args.min_tps:.0f} tok/s e ≤ {orcamento} GB; fala típica ~{r.turno_s:.0f} s)")
    elif ok:
        r = max(ok, key=lambda x: x.decode_tps)
        console.print(f"\n[yellow]nenhum passou nos limites[/yellow] (≥ {args.min_tps:.0f} tok/s e ≤ {orcamento} GB); o mais rápido foi "
                      f"ROBO_LOCAL_MODEL={r.modelo} ({r.decode_tps:.1f} tok/s). Feche apps pesados, ou teste um modelo menor: --modelos qwen3.5:4b qwen3.5:2b")
    else:
        console.print("\n[red]nenhum modelo medido.[/red] Rode ./scripts/setup_mac.sh (ou `ollama serve`).")
    console.print("[dim]Lembrete: com a voz natural da OpenAI (Realtime) a conversa não passa por este modelo; ele cuida da memória, "
                  "da visão, do sono, da evolução e do modo texto/local.[/dim]")

    # embeddings (usados em todo turno: precisam ser baratos)
    try:
        emb = build_embedder(s)
        emb.embed(["aquecer"])
        frases = [f for f in FATOS]
        t0 = time.perf_counter()
        m = emb.embed(frases)
        dt = time.perf_counter() - t0
        t1 = time.perf_counter()
        emb.embed(["uma consulta curta"], kind="query")
        console.print(f"embeddings: {emb.name} dim={m.shape[1]} · {dt / len(frases) * 1000:.0f} ms/frase · consulta {(time.perf_counter() - t1) * 1000:.0f} ms")
    except Exception as exc:  # noqa: BLE001
        console.print(f"[yellow]embeddings não medidos ({str(exc)[:60]})[/yellow]")

    descarregar_tudo(base)  # deixa a memória livre; o Bip recarrega o modelo certo ao abrir


if __name__ == "__main__":
    main()
