# 声音与“程野音源”核查

## 结论先说

公开网络上**没有**可直接下载、可核验、带授权的“程野”女声 GPT-SoVITS/RVC/CosyVoice 权重。
因此本工程默认使用 **edge-tts `zh-CN-XiaoyiNeural`（晓伊）**，并保留 GPT-SoVITS 的替换位；
拿到授权参考音频后可以换成任何指定声线，设备端不需要改。

## 核查记录（2026-12-03）

| 来源 | 检索 | 结果 |
|---|---|---|
| GitHub | `程野` / `chengye` / `cheng-ye` | 仓库命中全是书籍、Java、OA、ERP 等，无 TTS/声纹仓库 |
| HuggingFace | `程野` / `chengye` | 0 个 / 14 个，均与语音无关 |
| ModelScope / Gitee | `程野` | 无相关模型 |
| Fish Audio | `程野` | 社区音色，标注“男性 / 中年 / 对话式”，仅 10 次调用、0 收藏，无授权声明 |
| 猫耳 FM | `程野` | 业余社团 CV，女声，但无干净参考音/授权 |
| B站 / 抖音 | `阿雾与程野` | B站用户搜索 0 个匹配；抖音搜索页不含该字符串，无法核验账号 |

参考链接：

- Fish Audio 程野（男声）：https://fish.audio/zh-CN/m/f36ed7b53a6b400a8724fe3f51b4738e/
- 本山传媒演员程野（男）：https://baike.baidu.com/item/%E7%A8%8B%E9%87%8E/1262589
- 猫耳 FM 女声程野线索：https://www.missevan.com/mdrama/86236
- GPT-SoVITS：https://github.com/RVC-Boss/GPT-SoVITS
- CosyVoice2（备选）：https://github.com/QwenAudio/CosyVoice

> Fish Audio 免费版禁止商用；付费版也要求“声音必须为你本人所有”。
> 不要把社区“程野”音色直接接进产品。

## 默认音色

```env
TTS_PROVIDER=edge
EDGE_VOICE=zh-CN-XiaoyiNeural
EDGE_RATE=+4%
EDGE_PITCH=+2Hz
```

后端会按情绪微调语速/音高：

| 情绪 | 语速 | 音高 |
|---|---|---|
| 难过 | -10% | -7 Hz |
| 害羞 | -4% | +3 Hz |
| 开心 | +6% | +5 Hz |
| 兴奋 | +12% | +9 Hz |
| 生气 | +3% | -3 Hz |

这样同一个晓伊，在不同情绪下会明显“有反应”，而不是平铺直叙。

## 换成“程野”声线（拿到授权后）

你需要准备：

1. **10 秒左右**单人、无 BGM、无混响、无笑声的干净音频；
2. 音频的**逐字文本**；
3. 授权凭证：本人录音，或创作者书面授权（含使用范围）。

步骤：

```bash
# 1. 安装 GPT-SoVITS（MIT）
git clone https://github.com/RVC-Boss/GPT-SoVITS.git
cd GPT-SoVITS
./install.sh --device MPS        # Apple Silicon；训练建议 CPU，推理 MPS
python api.py                    # 默认 127.0.0.1:9880
```

```env
# 2. backend/.env
TTS_PROVIDER=gpt_sovits
GPT_SOVITS_URL=http://127.0.0.1:9880
GPT_SOVITS_REF_AUDIO=/absolute/path/to/authorized_chengye.wav
GPT_SOVITS_PROMPT_TEXT=参考音频里说的那句话
GPT_SOVITS_PROMPT_LANGUAGE=zh
GPT_SOVITS_TEXT_LANGUAGE=zh
```

```bash
# 3. 重启后端
cd backend && ./run.sh
```

设备端完全不用改：接口返回的仍是 16 kHz / mono / PCM16 WAV。

## 备选方案

| 方案 | 体积 | 中文 | M5/16G | 许可 |
|---|---|---|---|---|
| GPT-SoVITS | 1.5–2 GB | ★★★★★ | MPS 推理可用 | MIT |
| CosyVoice2-0.5B | ~2 GB | ★★★★★ | MPS 可跑 | Apache-2.0 |
| IndexTTS2 | 0.8B | ★★★★★ | 偏重 | B站自定义协议 |
| Kokoro-82M | 330 MB ONNX | ★★☆ | 极轻 | Apache-2.0 |
| edge-tts | 云端 | ★★★★ | 无 | 代码 LGPLv3 + 微软 ToS |
| Fish Audio API | 云端 | ★★★★★ | 无 | 免费版禁商用 |

如果只是想让桃桃“像女朋友”，默认晓伊已经够用；如果坚持要程野的音色，请先给我
**10 秒授权音频 + 文本**，或程野原视频/仓库链接。
