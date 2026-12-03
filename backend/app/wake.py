"""Wake word / end phrase matching for 桃桃.

Kept deliberately small and dependency-free so the device can get a fast
ASR-only answer before paying for an LLM call.
"""
from __future__ import annotations

import re

# ASR often hears 桃桃 as 涛涛/淘淘/桃子.  Accept the common homophones.
WAKE_NAMES = ("桃桃", "涛涛", "淘淘", "桃子", "跑逃", "桃逃", "陶陶", "逃逃")
# ASR turns 桃桃 into many near-homophones; after a greeting, any of these
# characters is enough.  This is deliberately broader than the exact names.
WAKE_CHARS = set("桃涛淘逃陶萄套滔韬疼腾藤誊")
WAKE_GREETINGS = ("你好", "您好", "嗨", "嘿", "哈喽", "hello", "hi", "在吗",
                   "也好", "夜好", "耶好", "呀好", "喂")

END_EXACT = {
    "结束", "结束吧", "结束啦", "结束对话", "结束聊天", "对话结束",
    "結束", "結束吧", "結束啦", "结速", "杰束", "秦恕", "勤述", "亲述", "琴书",
    "不聊了", "先这样", "下次聊", "再见", "拜拜", "退出", "退下吧", "就到这", "到这里",
}
END_SUFFIX = ("结束", "結束", "再见", "拜拜")


NOISE_PATTERNS = (
    "普通话的句子", "谢谢观看", "请不吝", "字幕", "订阅", "(音)", "（音）",
    "你不想要我去找你", "(试试)", "（试试）",
)


def sanitize(text: str) -> str:
    """Drop whisper hallucinations that appear on silence / room noise."""
    raw = (text or "").strip()
    if not raw:
        return ""
    for bad in NOISE_PATTERNS:
        if bad in raw:
            return ""
    if raw.startswith("(") and raw.endswith(")") and len(raw) <= 12:
        return ""
    return raw


def compact(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?~～…—\-]+", "", (text or "").lower())


def is_wake(text: str) -> bool:
    """Require an explicit greeting + name.

    Accepting bare "桃桃" made whisper hallucinations on room noise wake the
    device, so "你好，桃桃" (or 嗨/嘿/哈喽 + 桃桃) is the contract.
    """
    t = compact(text)
    if not t:
        return False
    if not any(greeting in t for greeting in WAKE_GREETINGS):
        return False
    if any(name in t for name in WAKE_NAMES):
        return True
    return any(ch in t for ch in WAKE_CHARS)


def is_end(text: str) -> bool:
    t = compact(text)
    if not t:
        return False
    if t in END_EXACT:
        return True
    for word in END_SUFFIX:
        if t.endswith(word) and len(t) <= len(word) + 4:
            return True
    return False
