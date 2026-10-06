#!/usr/bin/env bash
# Prepara o Mac: Ollama + modelos, ambiente Python (fora do iCloud se preciso), roteador treinado.
set -euo pipefail
source "$(dirname "$0")/_env.sh"
cd "$ROOT"

if ! command -v ollama >/dev/null 2>&1; then
  echo ">> instalando Ollama (brew)"; brew install ollama
fi
# Ajustes do servidor para um Mac de 16 GB: atenção "flash" e KV cache em 8 bits (menos memória por contexto),
# e uma requisição por vez (o Bip já dá prioridade à conversa sobre as tarefas de fundo). Não limitamos os modelos
# carregados: o cérebro e o embedder precisam ficar na memória juntos, senão um expulsa o outro a cada fala.
OLLAMA_TUNING="OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_NUM_PARALLEL=1 OLLAMA_KEEP_ALIVE=-1"
if ! curl -s http://localhost:11434/api/tags >/dev/null; then
  echo ">> subindo o Ollama em segundo plano (com os ajustes para 16 GB)"
  (env $OLLAMA_TUNING ollama serve >/tmp/ollama.log 2>&1 &) ; sleep 3
else
  # já está rodando (app do Ollama ou brew services): grava os ajustes para a PRÓXIMA vez que ele abrir
  for kv in $OLLAMA_TUNING; do launchctl setenv "${kv%%=*}" "${kv#*=}" 2>/dev/null || true; done
  echo "   (o Ollama já estava rodando: gravei os ajustes de memória; feche e abra o Ollama uma vez para valerem)"
fi

echo ">> baixando modelos"
ollama pull qwen3.5:9b         # cérebro: o maior Qwen3.5 denso que cabe no M1 de 16 GB (~6,6 GB)
ollama pull qwen3.5:4b         # reserva: mais rápido (~3,4 GB) se o 9B ficar pesado com a câmera e a voz ligadas
ollama pull embeddinggemma     # memória semântica (308M, 100+ idiomas)

echo ">> ambiente Python"
if is_icloud; then echo "   (pasta no iCloud Drive: venv em .venv.nosync e banco em ~/.robo)"; fi
ensure_venv
"$PY" -m pip install -q -e ".[dev]"
[ -f .env ] || cp .env.example .env
move_data_out_of_icloud
dedupe_env

echo ">> treinando o roteador local/nuvem com o dataset inicial"
"$PY" -m brain.router.train

echo
echo "pronto."
echo "  chat de texto:  ./scripts/robo"
echo "  simulador:      ./scripts/setup_sim.sh && ./scripts/robo-sim    (câmera do Mac como visão, janela como rosto, voz)"
echo "  demo:           ./scripts/demo.sh"
echo "  diagnóstico:    ./scripts/doctor.py     (inclui o orçamento de memória do Mac)"
echo "  velocidade:     .venv/bin/python scripts/bench.py     (mede o 9B e o 4B no seu Mac e recomenda um)"
