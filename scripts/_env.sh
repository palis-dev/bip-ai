# Funções compartilhadas pelos scripts (source scripts/_env.sh). Não execute diretamente.
#
# O projeto pode morar numa pasta sincronizada pelo iCloud (~/Documents, ~/Desktop). O iCloud
# cria cópias "arquivo 2" em conflitos, pode "evictar" arquivos (ficam só na nuvem) e corrompe
# bancos SQLite com WAL. Por isso:
#   - o venv vira .venv.nosync (o iCloud ignora *.nosync) com um link .venv -> .venv.nosync
#   - o banco de memória e o roteador vão para ~/.robo/
#   - os .pyc vão para ~/.cache/robo-pyc (PYTHONPYCACHEPREFIX)

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-$HOME/.cache/robo-pyc}"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"   # `python -m brain...` funciona mesmo sem o pip install -e

is_icloud() {
  local real; real="$(cd "$ROOT" && pwd -P)"
  case "$real" in *"Mobile Documents"*) return 0;; esac
  local cloud="$HOME/Library/Mobile Documents/com~apple~CloudDocs"
  [ -e "$cloud/Documents/$(basename "$ROOT")" ] && [ "$ROOT" -ef "$cloud/Documents/$(basename "$ROOT")" ] && return 0
  [ -e "$cloud/Desktop/$(basename "$ROOT")" ] && [ "$ROOT" -ef "$cloud/Desktop/$(basename "$ROOT")" ] && return 0
  # cópias " 2" dentro do venv são a assinatura de conflitos do iCloud
  [ -d "$ROOT/.venv/bin" ] && [ -n "$(find "$ROOT/.venv/bin" -maxdepth 1 -name '* 2' -print -quit 2>/dev/null)" ] && return 0
  return 1
}

find_python() {
  local c
  for c in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' 2>/dev/null; then
      echo "$c"; return 0
    fi
  done
  return 1
}

# ensure_venv [--recreate]: garante .venv saudável e define PY (python do venv)
ensure_venv() {
  local recreate="${1:-}"
  local target="$ROOT/.venv"
  if is_icloud; then
    target="$ROOT/.venv.nosync"
    if [ -d "$ROOT/.venv" ] && [ ! -L "$ROOT/.venv" ]; then
      echo ">> pasta sincronizada pelo iCloud: movendo o venv para .venv.nosync (o iCloud ignora *.nosync)"
      rm -rf "$ROOT/.venv.nosync"
      mv "$ROOT/.venv" "$ROOT/.venv.nosync"
      recreate="--recreate"   # o venv antigo pode ter cópias ' 2' corrompidas
    fi
    [ -L "$ROOT/.venv" ] || ln -s ".venv.nosync" "$ROOT/.venv"
  fi
  if [ "$recreate" = "--recreate" ] || [ ! -x "$target/bin/python" ]; then
    local base; base="$(find_python)" || { echo "!! nenhum Python 3.10+ encontrado. Rode: brew install python@3.12"; return 1; }
    echo ">> criando o ambiente Python em $(basename "$target") com $($base --version)"
    rm -rf "$target"
    "$base" -m venv "$target"
  fi
  PY="$target/bin/python"
  "$PY" -m pip install -q --upgrade pip
  export PY
}

# set_env CHAVE VALOR: define a chave no .env sem duplicar (cria o .env a partir do exemplo se preciso)
set_env() {
  local key="$1" value="$2" env="$ROOT/.env"
  [ -f "$env" ] || cp "$ROOT/.env.example" "$env"
  if grep -q "^${key}=" "$env"; then
    # mantém só a primeira ocorrência e atualiza o valor; remove duplicatas
    awk -v k="$key" -v v="$value" 'BEGIN{done=0} $0 ~ "^"k"=" { if (!done) { print k"="v; done=1 } ; next } { print }' "$env" > "$env.tmp" && mv "$env.tmp" "$env"
  else
    printf '%s=%s\n' "$key" "$value" >> "$env"
  fi
}

# dedupe_env: para cada chave repetida, mantém a última (é a que o python-dotenv usaria)
dedupe_env() {
  local env="$ROOT/.env"
  [ -f "$env" ] || return 0
  awk -F= '!/^#/ && NF>1 { last[$1]=NR } { line[NR]=$0; key[NR]=$1; iskv[NR]=(!/^#/ && NF>1) }
       END { for (i=1;i<=NR;i++) if (!iskv[i] || last[key[i]]==i) print line[i] }' "$env" > "$env.tmp" && mv "$env.tmp" "$env"
}

# move_data_out_of_icloud: banco e roteador para ~/.robo (SQLite + iCloud não combinam)
move_data_out_of_icloud() {
  is_icloud || return 0
  local dest="$HOME/.robo"
  mkdir -p "$dest"
  if [ -f "$ROOT/data/memoria.db" ] && [ ! -f "$dest/memoria.db" ]; then
    echo ">> movendo a memória (SQLite) para fora do iCloud: $dest/memoria.db"
    mv "$ROOT/data/memoria.db" "$dest/" ; mv "$ROOT/data/memoria.db-wal" "$ROOT/data/memoria.db-shm" "$dest/" 2>/dev/null || true
  fi
  [ -f "$ROOT/data/router.joblib" ] && [ ! -f "$dest/router.joblib" ] && mv "$ROOT/data/router.joblib" "$dest/"
  set_env ROBO_DB_PATH "$dest/memoria.db"
  set_env ROBO_ROUTER_MODEL_PATH "$dest/router.joblib"
}
