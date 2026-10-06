#!/usr/bin/env bash
# Demo para investidores: sobe o Ollama se preciso, aquece os modelos (a primeira resposta não
# pode demorar na frente de gente) e abre o robô em tela cheia, sem painel de depuração.
#
#   ./scripts/demo.sh            # tela cheia, voz, cumprimenta quem conhece
#   ./scripts/demo.sh --janela   # mesma coisa em janela (para ensaiar)
set -euo pipefail
source "$(dirname "$0")/_env.sh"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || { echo "ambiente não encontrado; rode ./scripts/fix_env.sh"; exit 1; }
"$PY" -c "import brain" 2>/dev/null || { echo "pacote não importa neste venv; rode ./scripts/fix_env.sh"; exit 1; }
set -a; [ -f .env ] && source .env; set +a

MODEL="${ROBO_LOCAL_MODEL:-qwen3.5:9b}"
EMBED="${ROBO_EMBED_MODEL:-embeddinggemma}"
BASE="${ROBO_LOCAL_BASE_URL:-http://localhost:11434/v1}"

if ! curl -sf "${BASE%/v1}/api/tags" >/dev/null; then
  echo ">> subindo o Ollama"; (env OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_NUM_PARALLEL=1 OLLAMA_KEEP_ALIVE=-1 ollama serve >/tmp/ollama.log 2>&1 &); sleep 3
fi
echo ">> aquecendo $MODEL e $EMBED (cria o modelo com contexto de 8k, carrega e prende na memória)"
ROBO_LOCAL_KEEP_LOADED=false "$PY" - <<'PYEOF' || echo "!! não consegui preparar o cérebro (ollama pull $MODEL?)"
from brain.config import load_settings
from brain.llm import ollama_tune as o

s = load_settings()
name = o.prepare(s)
o.keep_loaded(o.native_base(s.local_base_url), name, s.embed_model)
print("   cérebro:", name, "· na memória:", ", ".join(f"{m['name']} ({m.get('size', 0) / 1e9:.1f} GB)" for m in o.loaded_models(o.native_base(s.local_base_url))))
PYEOF

# roteador treinado com o embedder real (o treinado em --fake não serve)
"$PY" -m brain.router.train >/dev/null 2>&1 || true

if [ -n "${OPENAI_API_KEY:-}" ]; then
  echo ">> voz: OpenAI Realtime (${ROBO_REALTIME_MODEL:-gpt-realtime-2.1}, voz ${ROBO_REALTIME_VOICE:-marin}) — fale normalmente; espaço = mudo"
else
  echo ">> voz: local (Whisper + say). Para a voz natural e interrompível, coloque OPENAI_API_KEY no .env"
fi

if [ "${1:-}" = "--janela" ]; then
  exec "$PY" -m brain.sim.run --proativo
fi
exec "$PY" -m brain.sim.run --demo
