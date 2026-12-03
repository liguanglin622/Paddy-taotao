from app.wake import is_end, is_wake, sanitize


def test_wake_needs_greeting_and_name():
    assert is_wake("你好，桃桃")
    assert is_wake("你好,逃逃")      # whisper homophone
    assert is_wake("嗨涛涛")
    assert not is_wake("桃桃")        # bare name must not wake
    assert not is_wake("今天好累")
    assert not is_wake("你好，今天好累")


def test_end_phrases_and_asr_homophones():
    assert is_end("结束")
    assert is_end("结束。")
    assert is_end("結束!")
    assert is_end("秦恕")             # whisper mishears 结束
    assert is_end("再见")
    assert not is_end("工作结束了")
    assert not is_end("今天好累")


def test_noise_hallucinations_are_dropped():
    assert sanitize("普通话的句子。") == ""
    assert sanitize("(音)") == ""
    assert sanitize("谢谢观看") == ""
    assert sanitize("你好，桃桃") == "你好，桃桃"
