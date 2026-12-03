from pathlib import Path

from app.emotions import classify, fuse, normalize, reply_emotion
from app.llm import _clean_updates, _shorten
from app.memory import MemoryStore


def test_emotion_rules_cover_main_states():
    assert classify("今天真的气死我了") == "angry"
    assert classify("我突然有点难过") == "sad"
    assert classify("我好想你呀") == "shy"
    assert classify("哈哈哈哈太好笑了") in {"happy", "excited"}
    assert classify("我升职了，太开心了") == "excited"
    assert normalize("not-an-emotion", "neutral") == "neutral"
    assert reply_emotion("sad", 60) == "sad"


def test_prosody_fusion_catches_masked_sadness():
    prosody = {"hint": "sad", "confidence": 0.7}
    assert fuse("neutral", "happy", prosody) == "sad"
    assert fuse("neutral", "neutral", {"hint": "sad", "confidence": 0.6}) == "sad"
    assert fuse("happy", "happy", {"hint": "happy", "confidence": 0.4}) == "happy"


def test_memory_extracts_name_and_preferences(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory.db")
    assert store.profile("SDG02-TEST").nickname == ""
    affection = store.remember_exchange(
        "SDG02-TEST",
        "以后叫我阿林，我喜欢海边和猫",
        "好呀，阿林。海边和猫我都记住了。",
        "happy",
        "shy",
        0.7,
        2,
    )
    assert affection == 52
    dump = store.dump("SDG02-TEST")
    assert dump["profile"]["nickname"] == "阿林"
    assert any("海边" in f for f in dump["facts"])
    assert any("猫" in f for f in dump["facts"])
    assert dump["recent_messages"][0]["text"].startswith("以后叫我")


def test_memory_keeps_habits_and_dedupes(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory.db")
    store.remember_exchange("D", "我们约定每天晚上都要说晚安", "好呀", "neutral", "happy", 0.4, 1)
    store.remember_exchange("D", "我每天下班都会去海边散步", "记得", "neutral", "happy", 0.4, 1)
    dump = store.dump("D")
    assert any("约定" in f for f in dump["facts"])
    assert any("习惯" in f for f in dump["facts"])
    assert dump["profile"]["style"]["rituals"] == ["晚安"]
    store.remember_exchange("D", "阿林最喜欢海边", "嗯", "neutral", "happy", 0.4, 0)
    facts = store.facts("D", 50)
    likes = [f["value"] for f in facts if f["kind"] == "喜欢"]
    assert len(likes) == len(set(likes))
    assert not any(a != b and (a in b or b in a) for a in likes for b in likes)


def test_affection_is_clamped(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory.db")
    for _ in range(30):
        store.remember_exchange("D", "喜欢你", "嗯", "shy", "shy", 0.6, 99)
    assert store.profile("D").affection == 100
    for _ in range(60):
        store.remember_exchange("D", "讨厌你", "哼", "angry", "shy", 0.6, -200)
    assert store.profile("D").affection == 0


def test_llm_update_filter_and_shorten():
    updates = _clean_updates([
        {"type": "记忆", "value": "被老板骂"},
        {"type": "喜欢", "value": "海边"},
        {"type": "称呼", "value": "阿林"},
        {"type": "事件", "value": "今天去散步"},
    ])
    assert updates == [
        {"type": "喜欢", "value": "海边", "importance": 2},
        {"type": "称呼", "value": "阿林", "importance": 2},
    ]
    assert _shorten("第一句。第二句也在这里。", 6) == "第一句。"
    assert _shorten("没有标点的长句子需要被截断", 6).endswith("…")
