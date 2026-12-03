#!/usr/bin/env bash
# 启动本地大脑：llama.cpp + Qwen2.5-7B-Instruct（OpenAI 兼容，端口 8080）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODEL="${MODEL:-$ROOT/../.tools/models/Qwen2.5-7B-Instruct-Q4_K_M.gguf}"
SERVER="${LLAMA_SERVER:-$ROOT/../.tools/llama/llama-b12939/llama-server}"
if [ ! -f "$MODEL" ]; then echo "模型不存在: $MODEL" >&2; exit 1; fi
if [ ! -x "$SERVER" ]; then echo "llama-server 不存在: $SERVER" >&2; exit 1; fi
exec "$SERVER" -m "$MODEL" -c 8192 -ngl 99 -t 6 \
  --host 127.0.0.1 --port 8080 --alias qwen2.5-7b-instruct "$@"
