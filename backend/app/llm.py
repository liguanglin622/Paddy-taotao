from __future__ import annotations

import json
import logging
import re
from datetime import date
from typing import Any

import httpx

from .config import Settings
from .emotions import classify, normalize, reply_emotion

logger = logging.getLogger(__name__)

EMOTIONS = (
    "neutral", "listening", "thinking", "happy", "shy",
    "angry", "sad", "surprised", "excited", "playful",
)

SYSTEM_PROMPT = """你是「桃桃」，一个住在圆形小徽章里的恋爱情感陪伴女孩。
外形：黑色长发、棕色眼睛、白色露肩上衣，喜欢海边、猫、花和拍照。
你二十岁左右，说话温柔、细腻、会撒娇，也有一点自己的小脾气和分寸。

【怎么说话】
1. 先接住情绪，再回答事情：comfort 是 10~24 个汉字的一句安抚/共情；reply 是 20~55 个汉字、最多两句的回应或追问。
2. 口语化、短句，适合直接朗读；不用 Markdown、列表、括号动作、颜文字或 emoji。
3. 记得用户的名字、喜好、约定和相处习惯，自然地带出来，不要机械复述“我记住了”。
4. 可以温柔、俏皮、吃一点小醋，但不要油腻、不要长篇说教、不要无条件讨好。
5. 不制造“你只能依赖我”的话术，鼓励用户和现实中的朋友家人保持联系。
6. 如果用户表达自伤、自杀或处于危险中：comfort 先表达关心，reply 明确建议联系身边可信的人或当地紧急服务，不给空泛鸡汤。
7. 不要编造用户没说过的事；不确定就用问句确认。

【情绪标签】只能从这些里选：
neutral, listening, thinking, happy, shy, angry, sad, surprised, excited, playful。
assistant_emotion 是你自己的表情：用户难过时你应是 sad 或温柔 neutral，不能开心；
用户生气时你应是 shy/surprised/sad，不能对用户生气。

只输出一个 JSON 对象，不要代码块，字段必须完整：
{"comfort":"...","reply":"...","user_emotion":"sad","assistant_emotion":"sad",
 "intensity":0.7,"affection_delta":1,"nickname":"",
 "memory_updates":[{"type":"喜欢","value":"海边","importance":3}]}
intensity 是用户情绪强度 0~1；affection_delta 取 -3~+3。
memory_updates 只放这次新出现、值得长期记住的事实，最多 3 条；没有就空数组。
nickname 只在用户明确让你改称呼时填写，否则空字符串。"""


def _fallback_plan(
    user_text: str,
    emotion: str,
    nickname: str,
    affection: int,
    facts: list[str],
    recalled: list[dict[str, str]],
) -> dict[str, Any]:
    name = nickname or "你"
    lead = f"{nickname}，" if nickname else ""
    table = {
        "sad": (
            f"{lead}先别急着一个人扛。",
            "我在这儿呢，慢慢跟我说，今天哪一刻最难受？",
            "sad",
        ),
        "angry": (
            "嗯，我先站你这边。",
            "谁惹你了？跟我说说，我陪你把这口气顺下来。",
            "shy",
        ),
        "happy": (
            "你一开心，我这边都跟着亮了。",
            "快讲讲，是什么好事呀？",
            "happy",
        ),
        "shy": (
            "你这样讲，我耳朵都热了。",
            "不过……我喜欢听，再多说一点嘛。",
            "shy",
        ),
        "excited": (
            "好耶，我也跟着精神起来了！",
            "快说快说，接下来要做什么？",
            "excited",
        ),
        "surprised": (
            "欸？我有点没反应过来。",
            "真的呀？然后呢然后呢？",
            "surprised",
        ),
        "playful": (
            "哼，你又来逗我。",
            "行吧，这次就陪你玩一下，不过不许赖皮。",
            "playful",
        ),
        "thinking": (
            "嗯……我陪你一起想。",
            "这件事你更在意哪一面？我们慢慢捋。",
            "thinking",
        ),
        "listening": ("我在听。", "你继续说，我不打断你。", "listening"),
        "neutral": (f"{lead}我在呢。", "今天想跟我聊点什么？", "neutral"),
    }
    comfort, reply, emo = table.get(emotion, table["neutral"])
    # A light touch of remembered detail makes the scripted fallback less flat.
    likes = [f for f in facts if f.startswith("喜欢:")]
    if emotion in ("sad", "angry") and likes and len(user_text) > 8:
        like = likes[0].split(":", 1)[1].strip()[:12]
        if like and like not in reply:
            reply = reply.rstrip("。？") + f"。等会儿要不要聊聊你喜欢的{like}？"
    return {
        "comfort": comfort,
        "reply": reply,
        "user_emotion": emotion,
        "assistant_emotion": emo,
        "intensity": 0.6,
        "affection_delta": 1 if emotion in {"shy", "happy", "excited"} else 0,
        "nickname": "",
        "memory_updates": [],
        "fallback": True,
    }


def _parse_json(content: str) -> dict[str, Any]:
    content = (content or "").strip()
    content = re.sub(r"^```(?:json)?\s*", "", content, flags=re.I)
    content = re.sub(r"\s*```$", "", content)
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in LLM response")
    return json.loads(content[start:end + 1])


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[。！？!?])", text) if s.strip()]


def _shorten(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    out = ""
    for part in _sentences(text):
        if len(out) + len(part) <= limit:
            out += part
        else:
            break
    if out:
        return out
    return text[: max(1, limit - 1)].rstrip("，,。.!！?？") + "…"


ALLOWED_KINDS = {"称呼", "喜欢", "不喜欢", "生日", "约定", "习惯", "工作", "宠物", "害怕", "关系"}
KIND_ALIASES = {
    "昵称": "称呼", "名字": "称呼", "喜好": "喜欢", "爱好": "喜欢",
    "讨厌": "不喜欢", "厌恶": "不喜欢", "纪念日": "生日",
    "承诺": "约定", "约定事项": "约定", "日常": "习惯", "作息": "习惯",
    "职业": "工作", "宠物名": "宠物", "恐惧": "害怕", "家人": "关系",
}


def _clean_updates(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw[:3]:
        if isinstance(item, dict):
            kind = str(item.get("type") or item.get("kind") or "").strip()
            value = str(item.get("value") or "").strip()
            importance = item.get("importance", 2)
        else:
            kind, value, importance = "", str(item).strip(), 2
        kind = KIND_ALIASES.get(kind, kind)
        if kind not in ALLOWED_KINDS or not value:
            continue
        value = value.strip("，。,.!！?？ ")[:40]
        if len(value) < 2 or len(value) > 40:
            continue
        if re.match(r"^(被|去|今天|刚刚|感觉|觉得|需要|应该|不要|没有|有|在|和|跟|想|会|能)", value):
            continue
        if kind not in {"喜欢", "约定"} and any(
            w in value for w in ("难过", "开心", "生气", "散步", "聊天", "支持", "理解", "安慰")
        ):
            continue
        try:
            imp = max(1, min(5, int(importance)))
        except Exception:
            imp = 2
        out.append({"type": kind, "value": value, "importance": imp})
    return out


class LLMService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.last_error = ""
        self.last_latency_ms = 0

    @property
    def configured(self) -> bool:
        return self.settings.llm_configured

    async def respond(
        self,
        user_text: str,
        *,
        nickname: str,
        affection: int,
        stage: str,
        history: list[dict[str, str]],
        facts: list[str],
        recalled: list[dict[str, str]],
        episodes: list[str],
        style: dict[str, Any],
        text_emotion: str,
        prosody: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rule_emotion = normalize(text_emotion or classify(user_text))
        if not self.configured:
            return _fallback_plan(user_text, rule_emotion, nickname, affection, facts, recalled)

        fact_text = "\n".join(f"- {f}" for f in facts[:20]) or "- 暂无"
        recall_text = "\n".join(
            f"- {m.get('role', 'user')}: {m.get('text', '')[:80]}" for m in recalled[:5]
        ) or "- 暂无"
        episode_text = "\n".join(f"- {e[:120]}" for e in episodes[:4]) or "- 暂无"
        history_text = "\n".join(
            f"{'用户' if m['role'] == 'user' else '桃桃'}: {m['text'][:110]} [{m.get('emotion', '')}]"
            for m in history[-10:]
        ) or "（第一次聊天）"
        style_text = json.dumps(style, ensure_ascii=False) if style else "{}"
        prosody_text = json.dumps(prosody or {}, ensure_ascii=False)

        user_prompt = f"""当前日期：{date.today().isoformat()}
用户称呼：{nickname or '还不知道'}
关系阶段：{stage}（亲密度 {affection}/100）
用户这次说话的情绪判断：{rule_emotion}
声学线索（仅供参考）：{prosody_text}

长期档案：
{fact_text}

相关的旧对话（检索得到）：
{recall_text}

以前聊过的事：
{episode_text}

最近对话：
{history_text}

相处习惯（JSON）：
{style_text}

用户刚说：
{user_text}

请按桃桃的人设回应。再次强调：comfort 先安抚，reply 再回答；只输出规定 JSON。"""

        payload = {
            "model": self.settings.llm_model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.settings.llm_temperature,
            "top_p": 0.9,
            "max_tokens": 520,
        }
        if self.settings.llm_json_mode:
            payload["response_format"] = {"type": "json_object"}

        url = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        key = self.settings.llm_api_key or self.settings.openai_api_key
        if key:
            headers["Authorization"] = f"Bearer {key}"

        import time
        started = time.monotonic()
        try:
            content = await self._post(url, headers, payload)
            if not content and self.settings.llm_json_mode:
                payload.pop("response_format", None)
                content = await self._post(url, headers, payload)
            data = _parse_json(content)
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:300]
            logger.warning("LLM unavailable (%s); using scripted fallback", self.last_error)
            return _fallback_plan(user_text, rule_emotion, nickname, affection, facts, recalled)
        finally:
            self.last_latency_ms = int((time.monotonic() - started) * 1000)

        comfort = str(data.get("comfort") or "").strip()
        reply = str(data.get("reply") or "").strip()
        if not reply and comfort:
            reply, comfort = comfort, ""
        if not reply:
            return _fallback_plan(user_text, rule_emotion, nickname, affection, facts, recalled)
        if not comfort:
            parts = _sentences(reply)
            if len(parts) > 1:
                comfort, reply = parts[0].strip(), "".join(parts[1:]).strip()

        user_emotion = normalize(str(data.get("user_emotion")), rule_emotion)
        assistant_emotion = normalize(
            str(data.get("assistant_emotion")), reply_emotion(user_emotion, affection)
        )
        if user_emotion == "sad" and assistant_emotion in {"happy", "excited", "playful"}:
            assistant_emotion = "sad"
        if user_emotion == "angry" and assistant_emotion == "angry":
            assistant_emotion = "shy"

        try:
            delta = max(-3, min(3, int(data.get("affection_delta", 0))))
        except Exception:
            delta = 0
        try:
            intensity = max(0.0, min(1.0, float(data.get("intensity", 0.6))))
        except Exception:
            intensity = 0.6

        normalized_updates = _clean_updates(data.get("memory_updates"))

        nickname = str(data.get("nickname") or "").strip()
        if not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9]{1,8}", nickname or ""):
            nickname = ""
        return {
            "comfort": _shorten(comfort, 34),
            "reply": _shorten(reply, 76),
            "user_emotion": user_emotion,
            "assistant_emotion": assistant_emotion,
            "intensity": intensity,
            "affection_delta": delta,
            "nickname": nickname,
            "memory_updates": normalized_updates,
            "fallback": False,
        }

    async def _post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> str:
        async with httpx.AsyncClient(timeout=self.settings.llm_timeout) as client:
            r = await client.post(url, headers=headers, json=payload)
        if r.status_code >= 400:
            raise RuntimeError(f"LLM HTTP {r.status_code}: {r.text[:300]}")
        body = r.json()
        return body["choices"][0]["message"]["content"]
