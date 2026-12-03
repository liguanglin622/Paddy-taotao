#!/usr/bin/env bash
# 下载本机大脑：llama.cpp (macOS arm64) + Qwen2.5-7B-Instruct Q4_K_M
# 目标目录与 tools/run_brain.sh 一致：<repo>/../.tools
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TOOLS="$ROOT/../.tools"
mkdir -p "$TOOLS/llama" "$TOOLS/models"

if [ ! -x "$TOOLS/llama/llama-b12939/llama-server" ]; then
  echo "[1/2] 下载 llama.cpp b12939 (macOS arm64)..."
  curl -fL --retry 3 -o "$TOOLS/llama/llama.tar.gz" \
    "https://github.com/ggml-org/llama.cpp/releases/download/b12939/llama-b12939-bin-macos-arm64.tar.gz"
  tar xzf "$TOOLS/llama/llama.tar.gz" -C "$TOOLS/llama"
fi

MODEL="$TOOLS/models/Qwen2.5-7B-Instruct-Q4_K_M.gguf"
if [ ! -f "$MODEL" ]; then
  echo "[2/2] 下载 Qwen2.5-7B-Instruct Q4_K_M (~4.7 GB)..."
  curl -fL --retry 5 -C - -o "$MODEL" \
    "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf"
fi
echo "大脑就绪：$MODEL"
