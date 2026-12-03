# 桃桃后端

FastAPI：本地 ASR → 文本/声学情绪 → 先安抚后回答 → 女声 TTS → 长期记忆。

## 运行

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
./scripts/setup_whisper_cpp.sh
./scripts/run_asr.sh        # 终端 1：常驻 whisper-server，127.0.0.1:8081
../tools/setup_brain.sh     # 首次：llama.cpp + Qwen2.5-7B
../tools/run_brain.sh       # 终端 2：Qwen2.5-7B，127.0.0.1:8080
./run.sh                    # 终端 3，0.0.0.0:8000
```

健康检查：

```bash
curl http://127.0.0.1:8000/api/v1/health
```

- 没有配置 LLM 时会进入规则回复，链路仍可用（`llm_fallback=true`）。
- 没有网络/edge-tts 失败时会回退 macOS `say`。
- 所有 TTS 输出统一为 16 kHz / mono / PCM16 WAV。

## API

设备上传原始 WAV：

```bash
curl -X POST http://127.0.0.1:8000/api/v1/device/chat \
  -H 'Content-Type: audio/wav' \
  -H 'Authorization: Bearer dev-local-token' \
  -H 'X-Device-Id: SDG02-TEST' \
  --data-binary @voice.wav
```

文本测试：

```bash
curl -X POST http://127.0.0.1:8000/api/v1/text \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer dev-local-token' \
  -d '{"text":"以后叫我阿林，我喜欢海边和猫","device_id":"SDG02-TEST"}'
```

返回：

```json
{
  "request_id": "…",
  "asr_text": "…",
  "comfort": "先接住情绪的一句",
  "reply": "真正的回答",
  "user_emotion": "sad",
  "assistant_emotion": "sad",
  "intensity": 0.7,
  "affection": 52,
  "stage": "心动",
  "audio_url": "/api/v1/audio/….wav",
  "audio_bytes": 216832,
  "comfort_ms": 2469,
  "memory_note": "",
  "llm_fallback": false
}
```

`comfort_ms` 是安抚段的时长，固件据此在播放中切换表情。

记忆：

```bash
curl http://127.0.0.1:8000/api/v1/device/SDG02-TEST/memory \
  -H 'Authorization: Bearer dev-local-token'

curl -X DELETE http://127.0.0.1:8000/api/v1/device/SDG02-TEST/memory \
  -H 'Authorization: Bearer dev-local-token'
```

浏览器打开 `http://127.0.0.1:8000/` 有可换脸、可播声音的文字预览页。

## 测试

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q
```

## 声线

见 [`../docs/VOICE.md`](../docs/VOICE.md)。默认 edge 晓伊；GPT-SoVITS 位已留好。
