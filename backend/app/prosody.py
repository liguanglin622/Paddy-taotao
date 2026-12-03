"""Lightweight acoustic emotion cues from the device's 16 kHz WAV.

No numpy / no model download: the badge already sends a short mono clip, so a
few milliseconds of pure-Python DSP is enough to tell "低声难过" from
"高声兴奋".  Text emotion remains the primary signal; this only adds the
non-verbal layer the user asked for ("根据用户的说话判断情绪").
"""
from __future__ import annotations

import array
import io
import math
import statistics
import wave
from dataclasses import dataclass


@dataclass
class Prosody:
    energy: float = 0.0
    pitch: float = 0.0
    pitch_std: float = 0.0
    zcr: float = 0.0
    voiced: float = 0.0
    hint: str = "neutral"
    confidence: float = 0.0

    def as_dict(self) -> dict:
        return {
            "energy": round(self.energy, 4),
            "pitch": round(self.pitch, 1),
            "pitch_std": round(self.pitch_std, 1),
            "zcr": round(self.zcr, 4),
            "voiced": round(self.voiced, 3),
            "hint": self.hint,
            "confidence": round(self.confidence, 2),
        }


def _read_mono(wav_bytes: bytes) -> tuple[list[int], int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        channels = w.getnchannels()
        width = w.getsampwidth()
        rate = w.getframerate()
        frames = w.readframes(w.getnframes())
    if width != 2:
        return [], rate
    pcm = array.array("h")
    pcm.frombytes(frames)
    if channels == 2:
        pcm = array.array("h", ((pcm[i] + pcm[i + 1]) // 2 for i in range(0, len(pcm) - 1, 2)))
    return list(pcm), rate


def _rms(frame: list[int]) -> float:
    if not frame:
        return 0.0
    return math.sqrt(sum(x * x for x in frame) / len(frame)) / 32768.0


def _zcr(frame: list[int]) -> float:
    if len(frame) < 2:
        return 0.0
    cross = 0
    prev = frame[0]
    for x in frame[1:]:
        if (x >= 0) != (prev >= 0):
            cross += 1
        prev = x
    return cross / (len(frame) - 1)


def _pitch(frame: list[int], rate: int) -> float:
    """Autocorrelation pitch on an 8 kHz downsample (60–400 Hz)."""
    if rate > 9000:
        frame = frame[::2]
        rate //= 2
    if len(frame) < 160 or _rms(frame) < 0.008:
        return 0.0
    lo, hi = int(rate / 400), int(rate / 60)
    hi = min(hi, len(frame) - 2)
    best, best_lag = 0.0, 0
    for lag in range(lo, hi + 1):
        a = frame[:-lag]
        b = frame[lag:]
        # normalized correlation, sampled every other point for speed
        num = sum(x * y for x, y in zip(a[::2], b[::2]))
        den = math.sqrt(sum(x * x for x in a[::2]) * sum(y * y for y in b[::2])) or 1.0
        c = num / den
        if c > best:
            best, best_lag = c, lag
    if best < 0.28 or best_lag == 0:
        return 0.0
    return rate / best_lag


def analyze(wav_bytes: bytes) -> Prosody:
    try:
        pcm, rate = _read_mono(wav_bytes)
    except Exception:
        return Prosody()
    if not pcm or rate <= 0:
        return Prosody()

    win = max(1, int(rate * 0.03))
    hop = max(1, int(rate * 0.015))
    frames = [pcm[i:i + win] for i in range(0, max(1, len(pcm) - win), hop)][:160]
    energies = [_rms(f) for f in frames]
    zcrs = [_zcr(f) for f in frames]
    speech = [(f, e) for f, e in zip(frames, energies) if e >= 0.012]
    if not speech:
        return Prosody(energy=max(energies or [0.0]), hint="sad", confidence=0.35)

    loud = [e for _, e in speech]
    energy = statistics.fmean(loud)
    zcr = statistics.fmean([_zcr(f) for f, _ in speech])

    # pitch on at most 60 voiced frames, evenly spaced
    picks = speech[:: max(1, len(speech) // 60)][:60]
    pitches = [p for f, _ in picks if (p := _pitch(f, rate)) > 0]
    pitch = statistics.fmean(pitches) if pitches else 0.0
    pitch_std = statistics.pstdev(pitches) if len(pitches) > 1 else 0.0
    voiced = len(pitches) / max(1, len(picks))

    hint, conf = "neutral", 0.15
    # Sad: quiet, low, little pitch movement.
    if energy < 0.022 and (pitch == 0 or pitch < 190):
        hint, conf = "sad", 0.62
    # Excited: loud + high + lively.
    elif energy > 0.045 and pitch >= 235 and zcr < 0.16:
        hint, conf = "excited", 0.58
    # Angry: loud + tense/noisy + lower pitch than excitement.
    elif energy > 0.045 and zcr >= 0.14 and pitch < 235:
        hint, conf = "angry", 0.55
    # Surprised: big pitch swings.
    elif pitch_std > 52 and energy > 0.03:
        hint, conf = "surprised", 0.48
    elif energy > 0.035 and pitch >= 210:
        hint, conf = "happy", 0.35

    return Prosody(
        energy=energy,
        pitch=pitch,
        pitch_std=pitch_std,
        zcr=zcr,
        voiced=voiced,
        hint=hint,
        confidence=conf,
    )
