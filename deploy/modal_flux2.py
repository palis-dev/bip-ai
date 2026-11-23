"""FLUX.2 [dev] (Black Forest Labs) servido pelo diffusers numa H200 do Modal: texto → imagem, e edição com imagens de referência.

O modelo inteiro em BF16 ocupa ~110 GB (transformer de 32B ≈ 64 GB + codificador de texto Mistral Small 3.1 24B ≈ 48 GB + VAE),
por isso a H200 (141 GB): cabe tudo na GPU, sem descarregar camadas para a CPU, e cada imagem 1024² sai em ~20-30 s.

Antes de subir (uma vez):
    1. aceite a licença em https://huggingface.co/black-forest-labs/FLUX.2-dev (modelo restrito, licença NÃO comercial)
    2. crie um token de leitura em https://huggingface.co/settings/tokens e guarde no Modal:
         modal secret create huggingface-secret-2 HF_TOKEN=hf_…
    3. baixe os pesos para o volume (~110 GB, só CPU, ~10-20 min):
         modal run deploy/modal_flux2.py::download
    4. publique:
         modal deploy deploy/modal_flux2.py

Gerar uma imagem da linha de comando (acorda a GPU, salva em flux2.png):
    modal run deploy/modal_flux2.py --prompt "um robô simpático regando plantas, luz de fim de tarde"

API HTTP (POST /generate, JSON → PNG), protegida pelo token de proxy do Modal (o mesmo wk-….ws-… do cérebro grande):
    curl -X POST https://<workspace>--bip-flux2-flux2-web.modal.run/generate \
      -H "Modal-Key: wk-…" -H "Modal-Secret: ws-…" -H "Content-Type: application/json" \
      -d '{"prompt": "um gato astronauta", "width": 1024, "height": 1024}' -o gato.png
    Campos: prompt, width, height (múltiplos de 16), steps (50), guidance (4.0), seed, images (lista de PNG/JPEG em base64,
    até ~6, para editar ou combinar referências).

Custo: H200 ≈ US$ 4,50/h (B200, a reserva, ≈ US$ 6,25/h), cobrada só com o contêiner de pé. Acorda em ~2-4 min (carregar 110 GB do volume para a GPU) e dorme
depois de SCALEDOWN_MIN minutos sem pedidos. MAX_CONTAINERS=1 impede que uma rajada suba várias GPUs.
"""

from __future__ import annotations

import io

import modal

MODEL_NAME = "black-forest-labs/FLUX.2-dev"
MODEL_REVISION = "e8af80c9dd820ab07ee4171d024f03e5c4b3024b"  # fixa os pesos: um push no Hugging Face não muda nada sozinho
# 141 GB (H200) ou 180 GB (B200): o pipeline inteiro em BF16. A lista é ordem de preferência — o Modal usa a primeira livre
# (H200 anda disputada; sem a B200 de reserva o pedido pode ficar minutos na fila). Numa H100 (80 GB) precisaria de
# enable_model_cpu_offload() (bem mais lento)
GPU = ["H200", "B200"]
SCALEDOWN_MIN = 5  # minutos sem pedidos até a GPU dormir
MAX_CONTAINERS = 1
MINUTES = 60

image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_pip_install(
        "torch==2.15.0",
        "torchvision",  # o PixtralProcessor (codificador de texto Mistral) precisa dele; sem ele vira um Placeholder
        "diffusers==0.43.0",
        "transformers==5.23.0",
        "accelerate==1.16.0",
        "huggingface_hub[hf_xet]",
        "sentencepiece",
        "protobuf",
        "pillow",
        "fastapi[standard]",
    )
    .env({"HF_XET_HIGH_PERFORMANCE": "1", "HF_HOME": "/root/.cache/huggingface"})
)

hf_cache = modal.Volume.from_name("bip-huggingface-cache", create_if_missing=True)  # o mesmo volume dos cérebros do Bip
hf_secret = modal.Secret.from_name("huggingface-secret-2")

app = modal.App("bip-flux2")

# a raiz do repositório também traz os pesos no formato "arquivo único" (flux2-dev.safetensors, ae.safetensors, ~64 GB a mais);
# o diffusers só usa as subpastas
ALLOW = ["model_index.json", "scheduler/*", "text_encoder/*", "tokenizer/*", "transformer/*", "vae/*"]


@app.function(image=image, volumes={"/root/.cache/huggingface": hf_cache}, secrets=[hf_secret], timeout=60 * MINUTES, cpu=4)
def download() -> None:
    """`modal run deploy/modal_flux2.py::download`: baixa os pesos para o volume sem pagar GPU."""
    from huggingface_hub import snapshot_download

    path = snapshot_download(MODEL_NAME, revision=MODEL_REVISION, allow_patterns=ALLOW)
    hf_cache.commit()
    print(f"pesos em {path}")


@app.cls(
    image=image,
    gpu=GPU,
    volumes={"/root/.cache/huggingface": hf_cache},
    secrets=[hf_secret],
    timeout=10 * MINUTES,
    startup_timeout=20 * MINUTES,
    scaledown_window=SCALEDOWN_MIN * MINUTES,
    max_containers=MAX_CONTAINERS,
)
class Flux2:
    @modal.enter()
    def load(self) -> None:
        import torch
        from diffusers import Flux2Pipeline

        self.torch = torch
        self.pipe = Flux2Pipeline.from_pretrained(MODEL_NAME, revision=MODEL_REVISION, torch_dtype=torch.bfloat16).to("cuda")

    def _generate(self, prompt: str, width: int = 1024, height: int = 1024, steps: int = 50, guidance: float = 4.0,
                  seed: int | None = None, images: list[bytes] | None = None) -> bytes:
        from PIL import Image

        kwargs = {}
        if images:
            kwargs["image"] = [Image.open(io.BytesIO(b)).convert("RGB") for b in images]
        generator = self.torch.Generator("cuda").manual_seed(seed) if seed is not None else None
        out = self.pipe(prompt=prompt, width=width, height=height, num_inference_steps=steps, guidance_scale=guidance,
                        generator=generator, **kwargs).images[0]
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        return buf.getvalue()

    @modal.method()
    def generate(self, prompt: str, width: int = 1024, height: int = 1024, steps: int = 50, guidance: float = 4.0,
                 seed: int | None = None, images: list[bytes] | None = None) -> bytes:
        return self._generate(prompt, width, height, steps, guidance, seed, images)

    @modal.asgi_app(requires_proxy_auth=True)
    def web(self):
        import base64

        from fastapi import FastAPI, HTTPException, Response
        from pydantic import BaseModel, Field

        class Req(BaseModel):
            prompt: str
            width: int = Field(1024, ge=256, le=2048, multiple_of=16)
            height: int = Field(1024, ge=256, le=2048, multiple_of=16)
            steps: int = Field(50, ge=1, le=100)
            guidance: float = 4.0
            seed: int | None = None
            images: list[str] = Field(default_factory=list, max_length=10)  # base64

        api = FastAPI(title="FLUX.2 dev")

        @api.get("/health")
        def health():
            return {"ok": True}

        @api.post("/generate")
        def generate(req: Req):
            try:
                refs = [base64.b64decode(s) for s in req.images]
            except ValueError as e:
                raise HTTPException(400, f"imagem base64 inválida: {e}") from e
            png = self._generate(req.prompt, req.width, req.height, req.steps, req.guidance, req.seed, refs or None)
            return Response(content=png, media_type="image/png")

        return api


@app.local_entrypoint()
def main(prompt: str = "um robô simpático de corpo redondo regando plantas numa varanda, luz de fim de tarde, foto",
         width: int = 1024, height: int = 1024, steps: int = 50, guidance: float = 4.0, seed: int = 42,
         out: str = "flux2.png") -> None:
    import time

    t0 = time.time()
    png = Flux2().generate.remote(prompt, width, height, steps, guidance, seed)
    with open(out, "wb") as f:
        f.write(png)
    print(f"{out} ({len(png) // 1024} KB) em {time.time() - t0:.0f} s")
