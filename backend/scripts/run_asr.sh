#!/usr/bin/env bash
# 常驻 whisper.cpp 服务：后端 ASR_PROVIDER=whisper_server 时使用。
# 比每个请求启动一次 whisper-cli 快一个数量级（模型只加载一次）。
set -euo pipefail
cd "$(dirname "$0")/.."
exec whisper-server -m models/ggml-base.bin -l zh -t 6 \
  --host 127.0.0.1 --port 8081 "$@"
