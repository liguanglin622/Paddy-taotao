from __future__ import annotations

import re

EMOTIONS = {
    "neutral", "listening", "thinking", "happy", "shy", "angry",
    "sad", "surprised", "excited", "playful",
}

_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("excited", ("太棒", "好耶", "太好了", "成功", "赢了", "过了", "出发", "冲", "终于", "考上", "拿到", "升职", "加薪", "录取", "通过", "offer")),
    ("sad", (
        "难过", "伤心", "想哭", "哭了", "失落", "委屈", "孤独", "寂寞", "不开心",
        "难受", "崩溃", "撑不住", "好累", "疲惫", "压力好大", "失眠", "焦虑",
        "害怕", "紧张", "担心", "被骂", "失败", "分手", "想他", "想她", "emo",
    )),
    ("angry", (
        "生气", "气死", "烦死", "好烦", "讨厌", "滚", "别烦", "愤怒", "火大",
        "无语", "离谱", "凭什么", "受够", "恶心", "吵架", "骂我",
    )),
    ("surprised", ("真的吗", "居然", "没想到", "天啊", "什么？", "什么?", "震惊", "不会吧", "竟然")),
    ("shy", ("喜欢你", "爱你", "想你", "宝贝", "亲亲", "抱抱", "可爱", "害羞", "心动", "想见你")),
    ("happy", ("哈哈", "笑死", "好玩", "不错", "好呀", "嘿嘿", "开心", "高兴", "舒服", "顺利")),
    ("playful", ("猜猜", "逗你", "哼", "才不", "略略", "坏蛋", "骗你的")),
    ("thinking", ("为什么", "怎么办", "想不通", "纠结", "考虑", "是不是", "要不要", "该不该")),
]


def classify(text: str) -> str:
    compact = re.sub(r"\s+", "", text or "")
    for emotion, words in _RULES:
        if any(word in compact for word in words):
            return emotion
    return "neutral"


def normalize(value: str | None, fallback: str = "neutral") -> str:
    value = (value or "").strip().lower()
    if value == "calm":
        value = "neutral"
    return value if value in EMOTIONS else fallback


def reply_emotion(user_emotion: str, affection: int) -> str:
    if user_emotion == "angry":
        return "shy" if affection >= 55 else "surprised"
    if user_emotion == "sad":
        return "sad"
    if user_emotion == "happy":
        return "happy" if affection >= 45 else "playful"
    if user_emotion == "excited":
        return "excited"
    if user_emotion == "shy":
        return "shy"
    if user_emotion == "surprised":
        return "surprised"
    if user_emotion == "playful":
        return "playful"
    if user_emotion == "thinking":
        return "thinking"
    return "neutral"


def fuse(text_emotion: str, llm_emotion: str | None, prosody: dict | None) -> str:
    """Text is primary, the LLM adds nuance, prosody catches masked feelings."""
    text_emotion = normalize(text_emotion)
    llm = normalize(llm_emotion, "") if llm_emotion else ""
    hint = normalize((prosody or {}).get("hint"), "neutral")
    conf = float((prosody or {}).get("confidence") or 0.0)

    if llm:
        # A quiet, low voice while saying "我没事" should still read as sad.
        if hint == "sad" and conf >= 0.6 and llm in {"neutral", "happy", "excited"}:
            return "sad"
        if llm == "neutral" and hint != "neutral" and conf >= 0.5:
            return hint
        return llm
    if text_emotion != "neutral":
        return text_emotion
    if hint != "neutral" and conf >= 0.45:
        return hint
    return text_emotion


def intensity_of(text: str, emotion: str, prosody: dict | None) -> float:
    text = text or ""
    score = 0.5
    score += min(0.2, 0.05 * (text.count("！") + text.count("!")))
    score += min(0.1, 0.02 * len(re.findall(r"(.)\1{2,}", text)))
    if any(w in text for w in ("特别", "非常", "超级", "真的", "好想", "受不了", "崩溃")):
        score += 0.08
    energy = float((prosody or {}).get("energy") or 0.0)
    if energy > 0.06:
        score += 0.08
    elif energy and energy < 0.015:
        score += 0.05
    if emotion in {"angry", "excited", "sad"}:
        score += 0.05
    return max(0.1, min(1.0, round(score, 2)))
