"""O cérebro pequeno do Bip, SEMPRE LIGADO: Qwen3.5-4B (texto + imagem) servido pelo vLLM numa GPU pequena do Modal.

Faz o papel que o Ollama fazia no Mac — a visão contínua, as descrições de câmera, o sono, a reflexão, a evolução e a conversa de
reserva —, para que nenhum modelo rode no computador de casa: o Mac só inicia o Bip. O cérebro grande (deploy/modal_qwen.py, o
Qwen3.8-27B numa H100 que dorme) continua sendo quem conversa; este é o "local" do Bip (`ROBO_LOCAL_*`), só que no seu servidor.

Subir (uma vez):
    pip install modal && modal setup                       # login no Modal (o mesmo do cérebro grande)
    modal deploy deploy/modal_mini.py                      # mostra a URL do servidor
    # o token de proxy é o mesmo do cérebro grande (modal workspace proxy-tokens create), se os dois estão no mesmo Environment

No .env do Bip:
    ROBO_LOCAL_BACKEND=vllm
    ROBO_LOCAL_BASE_URL=https://<workspace>--bip-mini-server.us-east.modal.direct/v1
    ROBO_LOCAL_API_KEY=wk-….ws-…                           # token e segredo unidos por um ponto
    ROBO_LOCAL_MODEL=qwen3.5-4b
    ROBO_LOCAL_CONCURRENCY=4                               # o vLLM atende em paralelo: a visão não segura a conversa

Testar sem o Bip:  MODAL_PROXY_TOKEN=wk-….ws-… python deploy/modal_mini.py "uma pergunta"

CUSTO — leia antes de publicar. Com ALWAYS_ON=True o contêiner fica de pé 24 horas e é cobrado mesmo parado. Preços de lista do
Modal em 19/11/2026 (GPU + ~1 núcleo e 8 GiB): L4 ≈ US$ 0,80/h ≈ US$ 655/mês; T4 ≈ US$ 0,59/h ≈ US$ 505/mês; A10 ≈ US$ 873/mês.
Para pagar menos sem mudar o Bip:
- ALWAYS_ON=False: a GPU dorme SCALEDOWN_MIN minutos depois do último pedido. Com o Bip ligado a visão contínua a mantém
  acordada; com o Mac desligado, custa zero. A primeira chamada depois de ligar leva 1-3 min (o Bip responde pela OpenAI até lá).
- deixar ligado só em parte do dia: `modal.Server.from_name("bip-mini", "Server").update_autoscaler(min_containers=0 ou 1)`.
GPU no Modal é preemptível: de vez em quando o contêiner cai e sobe outro. Nesses segundos o Bip cai para a OpenAI (conversa)
ou simplesmente pula a vez (visão, sono).
"""

from __future__ import annotations

import json
import subprocess

import modal

MODEL_NAME = "Qwen/Qwen3.5-4B"  # o mesmo modelo que o Mac rodava no Ollama: os prompts do Bip não mudam. Pesos oficiais, BF16, 9,3 GB
MODEL_REVISION = "851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a"  # fixa os pesos: um push no Hugging Face não muda o Bip sozinho
SERVED_NAME = "qwen3.5-4b"  # o ROBO_LOCAL_MODEL do Bip
GPU = "L4"  # 24 GB: os pesos + imagem + cache com folga. "T4" (16 GB) é ~US$ 150/mês mais barata e 2-4× mais lenta; "A10" é o degrau acima
MAX_MODEL_LEN = 16_384  # o dobro do contexto que o Ollama usava (8.192)
MAX_NUM_SEQS = 16  # pedidos no mesmo lote (conversa de reserva + visão + sono ao mesmo tempo)
MTP = False  # decodificação especulativa: desligada até ser medida neste modelo (um flag errado deixaria o contêiner caindo em laço)
ALWAYS_ON = True  # True = um contêiner sempre de pé (cobrado 24 h); False = dorme depois de SCALEDOWN_MIN sem pedidos
SCALEDOWN_MIN = 10
VLLM_PORT = 8000
MINUTES = 60

# a mesma imagem do cérebro grande (já fica em cache no Modal)
vllm_image = (
    modal.Image.from_registry("nvidia/cuda:12.9.0-devel-ubuntu22.04", add_python="3.12")
    .entrypoint([])
    .uv_pip_install("vllm==0.32.0")
    .env({"HF_XET_HIGH_PERFORMANCE": "1"})
)

# os mesmos volumes do cérebro grande: do 2º boot em diante nada é baixado nem recompilado
hf_cache = modal.Volume.from_name("bip-huggingface-cache", create_if_missing=True)
vllm_cache = modal.Volume.from_name("bip-vllm-cache", create_if_missing=True)

app = modal.App("bip-mini")  # app separado: publicar um cérebro não reinicia o outro


@app.server(
    image=vllm_image,
    gpu=GPU,
    port=VLLM_PORT,
    volumes={"/root/.cache/huggingface": hf_cache, "/root/.cache/vllm": vllm_cache},
    startup_timeout=15 * MINUTES,  # a 1ª vez baixa ~9 GB
    min_containers=1 if ALWAYS_ON else 0,
    scaledown_window=SCALEDOWN_MIN * MINUTES,
    max_containers=1,  # nunca duas GPUs (um redeploy dá um 503 curto; a OpenAI cobre)
    max_concurrency=32,  # acima disso o Modal responde 429 e o Bip cai para a reserva
    routing_region="us-east",  # o mais perto do Brasil
    # unauthenticated=False (padrão): sem o token de proxy o Modal responde 401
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
            "--gpu-memory-utilization", "0.90",
            "--reasoning-parser", "qwen3",  # o pensamento sai em `reasoning`, não no texto falado
            "--enable-auto-tool-choice",
            "--tool-call-parser", "qwen3_coder",
            "--limit-mm-per-prompt", json.dumps({"image": 2, "video": 0}),
            "--async-scheduling",
            "--no-enforce-eager",
        ]
        if MTP:
            cmd += ["--speculative-config", json.dumps({"method": "mtp", "num_speculative_tokens": 2})]
        self.process = subprocess.Popen(cmd)
        # espera o vLLM abrir; se ele morrer na partida (flag ou modelo errado), falha já — com o contêiner sempre ligado, um
        # servidor quebrado subindo de novo em laço seria cobrado sem ninguém ver
        import time
        import urllib.request

        t0 = time.time()
        while time.time() - t0 < 14 * MINUTES:
            rc = self.process.poll()
            if rc is not None:
                raise RuntimeError(f"o vLLM saiu na partida (código {rc}) — veja: modal app logs bip-mini")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{VLLM_PORT}/health", timeout=5) as r:
                    if r.status == 200:
                        return
            except Exception:  # noqa: BLE001 - ainda subindo
                pass
            time.sleep(3)

    @modal.exit()
    def stop(self) -> None:
        self.process.terminate()


def test(prompt: str = "Oi! Em uma frase: quem é você?") -> None:
    """`python deploy/modal_mini.py`: espera o servidor publicado ficar pronto, faz uma pergunta de texto e uma de imagem com
    resposta em JSON (o que a visão contínua do Bip pede), e mostra os tempos. Precisa de MODAL_PROXY_TOKEN=wk-….ws-…."""
    import os
    import sys
    import time
    import urllib.error
    import urllib.request

    if len(sys.argv) > 1:
        prompt = " ".join(sys.argv[1:])
    token = os.environ.get("MODAL_PROXY_TOKEN") or os.environ.get("ROBO_LOCAL_API_KEY") or os.environ.get("ROBO_REMOTE_API_KEY")
    if not token:
        raise SystemExit("defina MODAL_PROXY_TOKEN=wk-….ws-… (modal workspace proxy-tokens create)")
    url = modal.Server.from_name(app.name, "Server").get_url()
    print(f"servidor: {url}\nROBO_LOCAL_BASE_URL={url}/v1")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    t0 = time.time()
    while True:  # contêiner subindo responde 503 até o vLLM abrir a porta
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{url}/health", headers=headers), timeout=10) as r:
                if r.status == 200:
                    break
        except (urllib.error.URLError, TimeoutError):
            pass
        if time.time() - t0 > 15 * MINUTES:
            raise SystemExit("o servidor não ficou pronto em 15 min — veja os logs: modal app logs bip-mini")
        print(f"  subindo… {time.time() - t0:.0f} s")
        time.sleep(10)
    print(f"pronto em {time.time() - t0:.0f} s")

    def ask(body: dict) -> tuple[dict, float]:
        t1 = time.time()
        req = urllib.request.Request(f"{url}/v1/chat/completions", data=json.dumps({"model": SERVED_NAME, **body}).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r), time.time() - t1

    # os mesmos parâmetros que o Bip manda ao servidor (brain/llm/client.py, flavor "vllm", pensamento desligado)
    bip = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5, "chat_template_kwargs": {"enable_thinking": False}}
    data, dt = ask({"messages": [{"role": "user", "content": prompt}], "max_tokens": 200, **bip})
    print(f"\ntexto: {data['choices'][0]['message']['content']}\n({dt:.1f} s, {data['usage']['completion_tokens']} tokens)")

    # um PNG 32×32 azul-acinzentado: o bastante para conferir que o servidor aceita imagem e devolve JSON com o pensamento desligado
    png = "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAK0lEQVR42u3NQQEAQAQAMC61OOKIdSX4bQWW1ROXXhwTCAQCgUAgEAgEWz5JeAIgOfH9hQAAAABJRU5ErkJggg=="
    data, dt = ask({"messages": [{"role": "system", "content": "Você responde apenas JSON válido."},
                                 {"role": "user", "content": [{"type": "text", "text": 'Descreva a imagem. Responda só {"vejo": "..."}'},
                                                              {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}}]}],
                    "max_tokens": 180, "response_format": {"type": "json_object"}, **bip})
    text = data["choices"][0]["message"]["content"]
    try:
        json.loads(text)
        ok = "JSON válido"
    except ValueError:
        ok = "NÃO veio JSON válido — veja o texto acima"
    print(f"\nimagem + JSON: {text}\n({dt:.1f} s, {data['usage']['completion_tokens']} tokens; {ok})")


if __name__ == "__main__":
    test()
