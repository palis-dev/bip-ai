#!/usr/bin/env bash
# Prepara o simulador: janela (OpenCV 4.x), rostos (YuNet + SFace), voz (microfone, Whisper, `say`, realtime).
# Rode depois do setup_mac.sh.
set -euo pipefail
source "$(dirname "$0")/_env.sh"
cd "$ROOT"
ensure_venv

echo ">> dependências do simulador (opencv-python 4.x com janela, pillow, sounddevice, faster-whisper, websockets)"
"$PY" -m pip uninstall -y -q opencv-python-headless 2>/dev/null || true   # headless e normal não podem coexistir
"$PY" -m pip install -q -e ".[sim,voice]"

mkdir -p data/models
ZOO="https://github.com/opencv/opencv_zoo/raw/main/models"
dl() {  # dl <url> <destino> <tamanho mínimo em bytes>
  if [ -f "$2" ] && [ "$(wc -c < "$2")" -gt "$3" ]; then echo "   ok: $2"; return; fi
  echo "   baixando $(basename "$2")"
  curl -fsSL "$1" -o "$2" || return 1
  if [ "$(wc -c < "$2")" -le "$3" ]; then echo "!! $2 veio pequeno demais (ponteiro LFS?)"; rm -f "$2"; return 1; fi
}
echo ">> modelos de rosto (YuNet ~230 KB, SFace ~37 MB)"
dl "$ZOO/face_detection_yunet/face_detection_yunet_2023mar.onnx" data/models/face_detection_yunet_2023mar.onnx 100000
dl "$ZOO/face_recognition_sface/face_recognition_sface_2021dec.onnx" data/models/face_recognition_sface_2021dec.onnx 10000000

echo ">> reconhecimento de quem fala pela voz (sherpa-onnx + WeSpeaker CAM++, ~29 MB)"
"$PY" -m pip install -q "sherpa-onnx>=1.10" || echo "!! sherpa-onnx não instalou; o robô usa a impressão espectral (plano B)"
dl "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_CAM%2B%2B.onnx" "data/models/wespeaker_en_voxceleb_CAM++.onnx" 20000000 || echo "!! modelo de voz não baixou; plano B espectral"

echo ">> modelo de voz local (faster-whisper small, ~480 MB, só na primeira vez; é o plano B sem OPENAI_API_KEY)"
"$PY" - <<'EOF'
import os
from faster_whisper import WhisperModel
model = os.environ.get("ROBO_STT_MODEL", "small")
WhisperModel(model, device="cpu", compute_type="int8")
print(f"   ok: whisper {model}")
EOF

echo ">> checagens"
"$PY" scripts/doctor.py --rapido || true

echo
echo "pronto."
echo "  câmeras que o OpenCV enxerga:  ./scripts/robo-sim --cameras"
echo "  simulador:                     ./scripts/robo-sim      (ou ./scripts/demo.sh para a demo em tela cheia)"
echo "  na primeira vez o macOS pede permissão de câmera e de microfone para o Terminal."
