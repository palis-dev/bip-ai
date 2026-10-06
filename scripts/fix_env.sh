#!/usr/bin/env bash
# Conserta o ambiente Python do projeto: recria o venv (fora do iCloud, se for o caso), reinstala
# o pacote e as dependências do simulador/voz, tira o banco do iCloud e limpa o .env.
#
#   ./scripts/fix_env.sh          # use quando aparecer "No module named 'brain'" ou cópias "arquivo 2"
set -euo pipefail
source "$(dirname "$0")/_env.sh"
cd "$ROOT"

if is_icloud; then
  echo ">> esta pasta está no iCloud Drive (Documentos/Mesa sincronizados). Aplicando as proteções."
fi
ensure_venv --recreate
echo ">> instalando o projeto + simulador + voz"
"$PY" -m pip uninstall -y -q opencv-python-headless 2>/dev/null || true
"$PY" -m pip install -q -e ".[sim,voice]"
move_data_out_of_icloud
dedupe_env

echo ">> checando"
"$PY" scripts/doctor.py --rapido || true
echo
echo "pronto. rode:  ./scripts/robo-sim      (ou ./scripts/demo.sh)"
