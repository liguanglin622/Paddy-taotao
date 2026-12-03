#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p models

if ! command -v whisper-cli >/dev/null 2>&1 && ! command -v whisper-cpp >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    brew install whisper.cpp
  else
    echo "Install whisper.cpp first: https://github.com/ggml-org/whisper.cpp" >&2
    exit 1
  fi
fi

MODEL="models/ggml-base.bin"
if [ ! -f "$MODEL" ]; then
  echo "Downloading Chinese-capable whisper.cpp base model (~148 MB)..."
  curl -L --fail --progress-bar \
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin" \
    -o "$MODEL.tmp"
  mv "$MODEL.tmp" "$MODEL"
fi
echo "ASR ready: $(command -v whisper-cli || command -v whisper-cpp) $MODEL"
