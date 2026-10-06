#!/usr/bin/env bash
# Raspberry Pi 5 (8 ou 16 GB) com Raspberry Pi OS 64-bit. Rode como usuário normal com sudo disponível.
set -euo pipefail

MODEL="${ROBO_LOCAL_MODEL:-qwen3.5:4b}"   # use qwen3.5:2b no Pi de 8 GB
TOTAL_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$TOTAL_MB" -lt 12000 ] && [ "$MODEL" = "qwen3.5:4b" ]; then
  echo "!! Pi com ${TOTAL_MB} MB: usando qwen3.5:2b em vez de 4b"; MODEL="qwen3.5:2b"
fi

if ! command -v ollama >/dev/null 2>&1; then
  echo ">> instalando Ollama"; curl -fsSL https://ollama.com/install.sh | sh
fi

echo ">> ajustando o serviço do Ollama (um modelo por vez, sem descarregar)"
sudo mkdir -p /etc/systemd/system/ollama.service.d
sudo tee /etc/systemd/system/ollama.service.d/override.conf >/dev/null <<EOF
[Service]
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_MAX_LOADED_MODELS=2"
Environment="OLLAMA_KEEP_ALIVE=-1"
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_CONTEXT_LENGTH=4096"
EOF
sudo systemctl daemon-reload && sudo systemctl restart ollama && sleep 3

echo ">> baixando modelos ($MODEL + embeddinggemma)"
ollama pull "$MODEL"
ollama pull embeddinggemma

echo ">> Python"
sudo apt-get install -y -q python3-venv python3-dev >/dev/null
python3 -m venv .venv
source .venv/bin/activate
pip install -q -e ".[dev]"
[ -f .env ] || cp .env.example .env
sed -i "s/^ROBO_LOCAL_MODEL=.*/ROBO_LOCAL_MODEL=${MODEL}/" .env

echo ">> treinando o roteador"
python -m brain.router.train

echo
echo "pronto. rode:  source .venv/bin/activate && robo"
echo "benchmark:     python scripts/bench.py"
echo "dica: um cron noturno pode rodar 'python -c \"from brain.core.agent import build_agent; print(build_agent().sleep().summary())\"'"
