"""O cérebro grande do Bip: Qwen3.8-27B servido pelo vLLM numa GPU do Modal (API compatível com OpenAI).

O Mac M1 de 16 GB roda no máximo o qwen3.5:9b. Aqui roda o Qwen3.8-27B (FP8, ~31 GB) numa H100: muito mais esperto,
bom em ferramentas, e responde mais rápido que o 9B no Mac. O Bip usa esse servidor para a conversa quando ele está
de pé e cai no Ollama local quando não está (brain/llm/remote.py) — visão, sono e evolução continuam no Mac.

Subir (uma vez):
    pip install modal && modal setup                       # login no Modal
    modal deploy deploy/modal_qwen.py                      # mostra a URL do servidor
    modal workspace proxy-tokens create                    # token wk-… / ws-… (o endpoint não é público)

No .env do Bip:
    ROBO_REMOTE_ENABLED=true
    ROBO_REMOTE_BASE_URL=https://<workspace>--bip-qwen-server.us-east.modal.direct/v1
    ROBO_REMOTE_API_KEY=wk-….ws-…                          # token e segredo unidos por um ponto

Testar sem o Bip:  MODAL_PROXY_TOKEN=wk-….ws-… python deploy/modal_qwen.py "uma pergunta"

Custo: a GPU só é cobrada enquanto o contêiner está de pé. Ele acorda na primeira fala (1-3 min; a 1ª vez baixa o modelo,
~5 min) e dorme depois de SCALEDOWN_MIN minutos sem uso. MAX_CONTAINERS=1 impede que uma rajada suba várias GPUs.
"""

from __future__ import annotations

import json
import subprocess

import modal

MODEL_NAME = "Qwen/Qwen3.8-27B-FP8"
MODEL_REVISION = "c3a462cc3d38cf351f3b26cbd763469eeb74ef81"  # fixa os pesos: um push no Hugging Face não muda o Bip sozinho
SERVED_NAME = "qwen3.8-27b"  # o ROBO_REMOTE_MODEL do Bip
GPU = "H100"  # 80 GB: pesos (31 GB) + KV cache folgado. "L40S" (48 GB) custa menos, mas é mais lento e pede MAX_MODEL_LEN menor
MAX_MODEL_LEN = 32_768  # o prompt do Bip fica em ~8k; 32k sobra para ferramentas encadeadas
# Conversas no mesmo lote. O padrão do vLLM (1024) não sobe: o Qwen3.8 é híbrido e cada conversa em decode ocupa um bloco
# de estado das camadas lineares (Mamba/DeltaNet) — numa H100 cabem ~724. Uma casa não chega nem perto de 256.
MAX_NUM_SEQS = 256
MTP = True  # decodificação especulativa com a cabeça MTP do próprio modelo (~2× mais tokens/s numa conversa só)
FAST_BOOT = False  # True = sem torch.compile/CUDA graphs: acorda mais rápido, gera mais devagar
SCALEDOWN_MIN = 10  # minutos sem fala até a GPU dormir
MAX_CONTAINERS = 1
VLLM_PORT = 8000
MINUTES = 60

vllm_image = (
    modal.Image.from_registry("nvidia/cuda:12.9.0-devel-ubuntu22.04", add_python="3.12")
    .entrypoint([])
    .uv_pip_install("vllm==0.32.0")
    .env({"HF_XET_HIGH_PERFORMANCE": "1"})
)

# os pesos e o cache de compilação ficam em volumes: do 2º boot em diante nada é baixado nem recompilado
hf_cache = modal.Volume.from_name("bip-huggingface-cache", create_if_missing=True)
vllm_cache = modal.Volume.from_name("bip-vllm-cache", create_if_missing=True)

app = modal.App("bip-qwen")


@app.server(
    image=vllm_image,
    gpu=GPU,
    port=VLLM_PORT,
    volumes={"/root/.cache/huggingface": hf_cache, "/root/.cache/vllm": vllm_cache},
    startup_timeout=20 * MINUTES,  # a 1ª vez baixa ~31 GB
    scaledown_window=SCALEDOWN_MIN * MINUTES,
    target_concurrency=8,
    max_containers=MAX_CONTAINERS,
    routing_region="us-east",  # o mais perto do Brasil
    # unauthenticated=False (padrão): sem o token de proxy o Modal responde 401 e nem acorda a GPU
)
class Server:
    @modal.enter()
    def start(self) -> None:
        cmd = [
            "vllm", "serve", MODEL_NAME,
            "--revision", MODEL_REVISION,
            "--served-model-name", SERVED_NAME,
            "--host", "0.0.0.0",
            "--port", str(VLLM_PORT),
            "--max-model-len", str(MAX_MODEL_LEN),
            "--max-num-seqs", str(MAX_NUM_SEQS),
            "--reasoning-parser", "qwen3",  # o pensamento sai em `reasoning`, não no texto falado
            "--enable-auto-tool-choice",
            "--tool-call-parser", "qwen3_coder",
            "--limit-mm-per-prompt", json.dumps({"image": 2, "video": 0}),
            "--async-scheduling",
            "--enforce-eager" if FAST_BOOT else "--no-enforce-eager",
        ]
        if MTP:
            cmd += ["--speculative-config", json.dumps({"method": "mtp", "num_speculative_tokens": 3})]
        self.process = subprocess.Popen(cmd)

    @modal.exit()
    def stop(self) -> None:
        self.process.terminate()


def test(prompt: str = "Oi! Em uma frase: quem é você?") -> None:
    """`python deploy/modal_qwen.py`: acorda o servidor publicado, espera ficar pronto e faz uma pergunta.
    Precisa de MODAL_PROXY_TOKEN=wk-….ws-… no ambiente (o mesmo valor do ROBO_REMOTE_API_KEY)."""
    import os
    import sys
    import time
    import urllib.error
    import urllib.request

    if len(sys.argv) > 1:
        prompt = " ".join(sys.argv[1:])
    token = os.environ.get("MODAL_PROXY_TOKEN") or os.environ.get("ROBO_REMOTE_API_KEY")
    if not token:
        raise SystemExit("defina MODAL_PROXY_TOKEN=wk-….ws-… (modal workspace proxy-tokens create)")
    url = modal.Server.from_name(app.name, "Server").get_url()
    print(f"servidor: {url}\nROBO_REMOTE_BASE_URL={url}/v1")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    t0 = time.time()
    while True:  # contêiner frio responde 503 até o vLLM abrir a porta
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{url}/health", headers=headers), timeout=10) as r:
                if r.status == 200:
                    break
        except (urllib.error.URLError, TimeoutError):
            pass
        if time.time() - t0 > 20 * MINUTES:
            raise SystemExit("o servidor não ficou pronto em 20 min — veja os logs: modal app logs bip-qwen")
        print(f"  acordando… {time.time() - t0:.0f} s")
        time.sleep(10)
    print(f"pronto em {time.time() - t0:.0f} s")

    body = {"model": SERVED_NAME, "messages": [{"role": "user", "content": prompt}], "max_tokens": 200, "temperature": 0.7,
            "chat_template_kwargs": {"enable_thinking": False}}
    t1 = time.time()
    req = urllib.request.Request(f"{url}/v1/chat/completions", data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.load(r)
    print(f"\n{data['choices'][0]['message']['content']}\n\n({time.time() - t1:.1f} s, {data['usage']['completion_tokens']} tokens)")


if __name__ == "__main__":
    test()
