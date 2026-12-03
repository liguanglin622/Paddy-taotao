# 桃桃 · TAOTAOAI

面向 **谷仓 SDG02（ESP32-S3 / 360×360 圆屏 / 触摸 / 麦克风 / 扬声器）** 的恋爱情感交互固件。
不是聊天框：圆屏上始终是一张会听、会共情、会回答、会脸红的角色脸，旁边挂着随情绪变化的颜文字。

![桃桃真机状态](screenshot/taotao-hero.png)

> 角色直接使用你提供的九宫格原图裁切，不重绘五官；10 张表情卡 + 10 张颜文字贴纸。
> 上图四张全部是 **SDG02 真机串口截屏**，不是渲染稿。

---

## 1. 真机验证

| 项目 | 结果 |
|---|---|
| 设备 | 谷仓 SDG02（ESP32-S3 QFN56 v0.2 / 8 MB PSRAM / 32 MB Flash） |
| MAC | `ec:da:3b:67:0c:ac` |
| 固件 | `TAOTAOAI.bin` 1.0.0，约 3.9 MB，烧录地址 `0x10000` |
| 网络 | 设备自动连回 `efls2`，IP `192.168.9.140`；后端 `192.168.9.126:8000` |
| 端到端 | 真机点按 → 录音 5 s → 后端 ASR → 情绪 → 回复 → TTS → 设备播放 |
| 记忆 | 真机说出“叫我阿林/阿琳，我喜欢海边和猫”后，下一轮回复已主动使用称呼与喜好 |

真机实测日志（节选）：

```text
I (1113322) taotao: tap -> talk
I (1136942) taotao_svc: emotion user=sad assistant=sad comfort=4776ms reply='老板有时候会不讲理...'
I (2204202) taotao_svc: emotion user=happy assistant=happy comfort=3163ms reply='阿琳，你最喜欢海边和猫...'
```

后端识别到的设备语音：

```text
ASR 6.0s: 你变老板骂了,好难过,我是不是很没有。
ASR 6.9s: 今天升职了,太开心了,晚上想和你一起庆祝。
ASR 6.2s: 后叫我阿琳,我最喜欢海边和猫。
```

> 5 秒固定录音 + whisper.cpp base 会出现同音字错误（林/琳、升职/终止）。
> 语义和情绪判断仍然正确；追求更高准确率可换 `ggml-small.bin` 或接云端 ASR。

| 平静 | 思考 | 开心说话 | 共情 |
|---|---|---|---|
| ![](screenshot/taotao-real-02.jpg) | ![](screenshot/taotao-thinking.jpg) | ![](screenshot/taotao-happy-speaking.jpg) | ![](screenshot/taotao-sad-feeling.jpg) |

---

## 2. 五个需求怎么落

| 你的要求 | 实现 |
|---|---|
| 1. 对着设备说话，女生能听懂并智能回答 | 轻触圆屏录音 5 s → Wi-Fi 上传 → 本地 whisper.cpp 中文识别 → 本地 Qwen2.5-7B（或任意 OpenAI 兼容 API）回复 |
| 2. 指定女性音色回答 | edge-tts `zh-CN-XiaoyiNeural`（年轻女声），按情绪调语速/音高；已接 GPT-SoVITS 零样本/微调声线，可换成授权音源 |
| 3. 判断用户情绪 | 文本规则 + LLM 情绪标签 + 语音声学线索（能量/音高/过零率/音高波动）三路融合 |
| 4. 先安抚再智能回答 | LLM 输出 `comfort`（安抚）+ `reply`（回答）；TTS 一次性合成；设备在安抚段显示“我懂你”的脸，到回答段自动切表情 |
| 5. 长期记住聊天、称呼、恋爱互动习惯 | SQLite 长期档案：称呼、喜好、约定、生日、习惯、亲密度、关系阶段、互动风格（口头禅/作息/话题），并按相关度检索旧对话 |
| 附加：圆屏颜文字 | 10 种情绪 × 2 层：九宫格原图表情卡 + 预渲染颜文字 PNG；淡入淡出、呼吸、倾听波纹、思考点、说话律动 |

---

## 3. 系统结构

```text
┌────────────────────────── SDG02 ──────────────────────────┐
│ 触摸 → 录音 5s → WAV ──Wi-Fi──► 笔记本后端                 │
│ 圆屏：表情卡 + 颜文字 + 情绪动作 ◄── JSON + 16k WAV ──────┤
└───────────────────────────────────────────────────────────┘
                                │
        ┌───────────────────────▼────────────────────────┐
        │ FastAPI                                        │
        │  whisper.cpp  ASR                              │
        │  文本/声学情绪融合                              │
        │  Qwen2.5-7B (llama.cpp) / DeepSeek / 任意兼容 API│
        │  SQLite 长期记忆（facts / messages / episodes） │
        │  edge-tts / GPT-SoVITS / say / OpenAI TTS       │
        └────────────────────────────────────────────────┘
```

设备只做“耳朵、脸、嘴”；大脑在笔记本上，所以 7B 模型和声音克隆都能跑，不占设备内存。
后端不可达时，设备显示 `WI-FI - OPEN MENU` / `TAP TO RETRY`，不会死机。

---

## 4. 快速启动

### 4.1 后端

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
./scripts/setup_whisper_cpp.sh       # 下载 whisper.cpp base 模型（~141 MB）
```

`.env` 默认已经指向本机大脑：

```env
LLM_BASE_URL=http://127.0.0.1:8080/v1
LLM_MODEL=qwen2.5-7b-instruct
TTS_PROVIDER=edge
EDGE_VOICE=zh-CN-XiaoyiNeural
```

启动本地大脑（首次会下载约 4.7 GB 模型）：

```bash
../tools/setup_brain.sh
../tools/run_brain.sh          # 终端 1：llama.cpp，127.0.0.1:8080
./run.sh                       # 终端 2：FastAPI，0.0.0.0:8000
```

检查：

```bash
curl http://127.0.0.1:8000/api/v1/health
# {"ok":true,"llm_configured":true,"tts_provider":"edge","tts_voice":"zh-CN-XiaoyiNeural",...}
```

浏览器打开 `http://127.0.0.1:8000/` 可以直接文字聊天并听到声音（预览页会同步换脸和颜文字）。

### 4.2 设备

```bash
cd ..
ipconfig getifaddr en0          # 例如 192.168.9.126
```

如果和默认值不同，改后端地址：

```bash
source ../.tools/esp-idf/export.sh
idf.py -B build_taotao menuconfig
# Taotao companion → Companion backend base URL → http://<你的IP>:8000
```

编译、烧录：

```bash
tools/build_taotao.sh build
tools/build_taotao.sh flash -p /dev/cu.usbmodem1101
```

> 首次烧录会把平台单应用分区表 + 固件写到 `0x0/0x8000/0x10000`，会覆盖设备上的启动器/游戏槽位；
> 应用数据分区 `appdata` 不动。想恢复官方启动器需另刷官方固件。
> 本工程 app_id 是 `TAOTAOAI`，与已有的 TAOTAO 游戏（`TAOTAO`）分开，数据目录不会互相覆盖。

使用：

1. 设备自动连上一次保存的 Wi-Fi；没有就顶部下滑进控制中心联网。
2. 轻触圆屏任意位置 → `LISTENING 5s`，对着设备说话。
3. 屏幕依次出现 `THINKING` → `I FEEL YOU`（用户情绪）→ `SPEAKING`（桃桃情绪）。
4. 说话中再点一下会立刻停止播放，重新开始听。

---

## 5. 声音：关于“程野音源”

我认真查了 GitHub / HuggingFace / ModelScope / Gitee / B站 / 抖音：

- **没有**任何可核验、可下载、带授权的“程野”GPT-SoVITS / RVC / CosyVoice 女声权重；
- Fish Audio 上的“程野”是**男性、中年、对话式**音色，和桃桃不匹配；
- 唯一“女声程野”线索是猫耳 FM 业余社团配音，没有干净参考音和授权；
- “阿雾与程野”这个账号本身也无法核验到公开主页。

所以本工程**不冒充**任何真人声线：默认用 edge-tts 晓伊（年轻女声），并把 GPT-SoVITS 的替换位留好。
拿到 **10 秒授权参考音频 + 逐字文本** 后，三步即可换成“程野”声线：

```env
TTS_PROVIDER=gpt_sovits
GPT_SOVITS_URL=http://127.0.0.1:9880
GPT_SOVITS_REF_AUDIO=/absolute/path/to/authorized_chengye.wav
GPT_SOVITS_PROMPT_TEXT=参考音频里说的那句话
GPT_SOVITS_PROMPT_LANGUAGE=zh
```

重启后端即可，设备端不用改。详细说明见 [`docs/VOICE.md`](docs/VOICE.md)。
如果你有程野的抖音/B站原视频链接，或 GitHub 仓库地址，发我，我可以按链接复核并接上。

---

## 6. 长期记忆

数据库：`backend/data/taotao.db`（SQLite WAL），按 `device_id` 隔离。

- `profiles`：称呼、亲密度、关系阶段（初识/熟悉/心动/恋人/深爱）、互动风格 JSON
- `facts`：称呼、喜欢、不喜欢、生日、约定、习惯、工作、宠物、害怕、关系
- `messages`：每轮用户/桃桃的话、情绪、强度
- `episodes`：每 12 轮自动压缩一段旧对话，防止上下文无限增长

回复前会做四件事：

1. 取最近 10 轮对话；
2. 用中文 bigram 重叠 + 主题词检索相关旧对话；
3. 取高权重长期事实和最近 episode；
4. 把“称呼 / 亲密度 / 相处习惯”一起塞进系统提示。

查看某台设备的记忆：

```bash
curl http://127.0.0.1:8000/api/v1/device/SDG02-670CAC/memory \
  -H 'Authorization: Bearer dev-local-token'
```

清空：

```bash
curl -X DELETE http://127.0.0.1:8000/api/v1/device/SDG02-670CAC/memory \
  -H 'Authorization: Bearer dev-local-token'
```

真机实测的档案（8 轮后）：

```json
{"nickname":"阿琳","affection":61,"stage":"心动",
 "facts":["称呼: 阿琳","喜欢: 海边和猫"],
 "style":{"topics":{"老板":2,"猫":1,"海边":1},"address":"阿琳"}}
```

---

## 7. 目录

```text
TAOTAO_AI/
├── main/apps/
│   ├── ui_taotao.c          # 圆屏主界面、点按说话、生命周期
│   ├── taotao_face.c        # 表情卡/颜文字淡入、呼吸、波纹、思考点、说话律动
│   └── taotao_service.c     # Wi-Fi、录音上传、HTTP、TTS 播放、安抚→回答表情切换
├── assets/
│   ├── faces/               # 10 张 360×360 圆形表情卡（九宫格原图）
│   ├── kaomoji/             # 10 张 240×62 颜文字贴纸
│   └── reference/           # 你提供的九宫格参考图
├── art/gen_taotao_art.py    # 从九宫格生成表情卡+颜文字，可复现
├── backend/                 # FastAPI + Whisper + Qwen + edge-tts + SQLite
├── screenshot/              # 真机截屏与 hero 图
├── tools/
│   ├── build_taotao.sh      # 编译/烧录
│   ├── setup_brain.sh       # 下载 llama.cpp + Qwen2.5-7B
│   └── run_brain.sh         # 启动本地 7B 大脑
└── docs/VOICE.md            # 声线替换说明
```

---

## 8. 已知边界

- **5 秒固定录音**：BSP 的 `AUDIO_RECPLAY_SEC` 是编译期常量，当前不是流式 VAD；说长句会被截断。下一版可在 BSP 加流式录音 + VAD。
- **需要笔记本后端**：设备本身不跑 7B / TTS；离线时只能看脸，不能对话。
- **ASR 同音字**：base 模型对“林/琳、升职/终止”会错；可换 small 模型或云端 ASR，接口已留。
- **没有唤醒词**：点按触发，隐私和功耗更可控；说话中再点一下可打断。
- **表情卡来自原图**：九宫格只有 9 张，`thinking/surprised` 与 `angry/sad` 复用同一张原图，用色温和颜文字区分；没有重绘五官。
- **声音不是程野**：原因见第 5 节；默认晓伊，GPT-SoVITS 位已留好。

---

## 9. 许可与素材

- 平台 BSP / 基础工程：Apache-2.0，文件头与 NOTICE 保留。
- 角色图：来自你提供的九宫格参考图；公开发布/商用前请确认美术与人物授权。
- 参考实现：[SDGOODS/SDGOODS-ESP32S3](https://github.com/SDGOODS/SDGOODS-ESP32S3)、[ggml-org/whisper.cpp](https://github.com/ggml-org/whisper.cpp)、[RVC-Boss/GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS)、[ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp)。
- 博主氛围参考：阿雾与程野的情感陪伴内容节奏；工程未复制其代码或未经授权的音源。
