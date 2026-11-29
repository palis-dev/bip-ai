# Aula: vLLM a fundo

Dois notebooks com o mesmo conteúdo prático, para usos diferentes:

| Notebook | Para quê |
|---|---|
| [`aula_vllm_estudo.ipynb`](aula_vllm_estudo.ipynb) | estudar antes de gravar: teoria detalhada (prefill/decode, KV cache, PagedAttention, agendamento, motor V1, CUDA graphs, FP8, speculative decoding, paralelismo, amostragem, ferramentas), contas e simulações, os laboratórios com as saídas de uma execução real na H100, o boot real no Modal (incluindo o erro), quiz, glossário e roteiro da gravação |
| [`aula_vllm_tela.ipynb`](aula_vllm_tela.ipynb) | compartilhar a tela: só o código, sem comentários e sem saídas, na ordem do roteiro |

O servidor usado é o deste projeto: o Qwen3.8-27B no vLLM de uma H100 do Modal ([`deploy/modal_qwen.py`](../deploy/modal_qwen.py)).

```bash
.venv/bin/pip install -e ".[aula]"
```
```bash
.venv/bin/jupyter lab aula-vllm/
```

A primeira célula lê `ROBO_REMOTE_BASE_URL` e `ROBO_REMOTE_API_KEY` do `.env` (ou `VLLM_URL` e `VLLM_TOKEN` do ambiente). Se a GPU estiver dormindo, a célula do `/health` espera ela acordar, de 1 a 8 minutos.
