from __future__ import annotations

import asyncio
import io
import logging
import shutil
import subprocess
import sys
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import Settings

logger = logging.getLogger(__name__)

# How the same voice leans into each emotion.  This is what makes 桃桃 sound
# like she is reacting, not reading a paragraph.
EMOTION_PROSODY: dict[str, tuple[int, int, int]] = {
    # emotion: (rate delta %, pitch delta Hz, volume delta %)
    "neutral": (0, 0, 0),
    "listening": (-2, -1, 0),
    "thinking": (-7, -2, -2),
    "happy": (6, 5, 2),
    "shy": (-4, 3, -3),
    "excited": (12, 9, 4),
    "playful": (8, 6, 2),
    "sad": (-10, -7, -5),
    "angry": (3, -3, 3),
    "surprised": (5, 10, 3),
}


def _shift(value: str, delta: int, unit: str) -> str:
    """'+4%' + (-10) -> '-6%'."""
    raw = value.strip().replace(unit, "").replace("+", "") or "0"
    try:
        base = int(float(raw))
    except ValueError:
        base = 0
    total = max(-50, min(50, base + delta))
    return f"{total:+d}{unit}"


@dataclass
class SynthResult:
    path: Path
    comfort_ms: int
    total_ms: int

    @property
    def audio_bytes(self) -> int:
        return self.path.stat().st_size


def _read_pcm(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise RuntimeError("TTS WAV must be mono 16-bit")
        return w.readframes(w.getnframes()), w.getframerate()


def _write_concat(out: Path, parts: list[tuple[Path, int]], gap_ms: int) -> tuple[int, int]:
    """Concatenate 16 kHz mono PCM WAVs with a short natural pause."""
    rate = 16000
    chunks: list[bytes] = []
    durations: list[int] = []
    for _, path in parts:
        pcm, r = _read_pcm(path)
        if r != rate:
            raise RuntimeError(f"unexpected TTS sample rate {r}")
        chunks.append(pcm)
        durations.append(int(len(pcm) / 2 / rate * 1000))
    silence = b"\x00\x00" * int(rate * gap_ms / 1000)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        for i, chunk in enumerate(chunks):
            w.writeframes(chunk)
            if i != len(chunks) - 1:
                w.writeframes(silence)
    total = sum(durations) + gap_ms * (len(chunks) - 1)
    return (durations[0] if len(parts) > 1 else 0), total


class TTSService:
    def __init__(self, settings: Settings):
        self.settings = settings

    @staticmethod
    def has_afconvert() -> bool:
        return sys.platform == "darwin" and shutil.which("afconvert") is not None

    @property
    def provider(self) -> str:
        return (self.settings.tts_provider or "edge").lower().strip()

    @property
    def voice_label(self) -> str:
        if self.provider == "edge":
            return self.settings.edge_voice
        if self.provider == "gpt_sovits":
            return "gpt-sovits:" + (Path(self.settings.gpt_sovits_ref_audio).name or "zero-shot")
        if self.provider == "say":
            return "say:" + self.settings.say_voice
        return self.settings.openai_tts_voice

    async def synthesize_pair(self, comfort: str, reply: str, emotion: str) -> SynthResult:
        """One TTS call for the whole turn.

        The old implementation made two network calls and concatenated them;
        that added a second round-trip and a hard gap.  Speaking comfort and
        answer in one breath sounds more natural; the firmware switches her
        expression at an estimated ratio.
        """
        comfort = (comfort or "").strip()
        reply = (reply or "").strip()
        if not reply and not comfort:
            raise RuntimeError("empty TTS text")
        text = (comfort + " " + reply).strip() if comfort else reply
        tmp = await self._one(text, emotion, "turn")
        wav = self.settings.audio_dir / f"{uuid.uuid4().hex}.wav"
        tmp.replace(wav)
        pcm, rate = await asyncio.to_thread(_read_pcm, wav)
        total_ms = int(len(pcm) / 2 / rate * 1000)
        ratio = len(comfort) / max(1, len(comfort) + len(reply) + 1) if comfort else 0.0
        comfort_ms = int(total_ms * ratio) if comfort else 0
        return SynthResult(path=wav, comfort_ms=comfort_ms, total_ms=total_ms)

    async def _one(self, text: str, emotion: str, tag: str) -> Path:
        tmp = self.settings.tmp_dir / f"{tag}_{uuid.uuid4().hex}"
        try:
            provider = self.provider
            if provider == "edge":
                await self._edge(text, tmp.with_suffix(".mp3"), tmp.with_suffix(".wav"), emotion)
            elif provider == "gpt_sovits":
                await self._gpt_sovits(text, tmp.with_suffix(".raw.wav"), tmp.with_suffix(".wav"), emotion)
            elif provider == "openai":
                await self._openai(text, tmp.with_suffix(".raw.wav"), tmp.with_suffix(".wav"), emotion)
            elif provider == "say":
                await self._say(text, tmp.with_suffix(".aiff"), tmp.with_suffix(".wav"), emotion)
            else:
                raise RuntimeError(f"unknown TTS_PROVIDER={provider}")
            wav = tmp.with_suffix(".wav")
            if not wav.exists() or wav.stat().st_size < 200:
                raise RuntimeError("TTS produced no audio")
            return wav
        except Exception as exc:
            if self.provider != "say" and self.has_afconvert() and shutil.which("say"):
                logger.warning("TTS provider %s failed (%s); falling back to system voice", self.provider, exc)
                await self._say(text, tmp.with_suffix(".aiff"), tmp.with_suffix(".wav"), emotion)
                wav = tmp.with_suffix(".wav")
                if wav.exists() and wav.stat().st_size >= 200:
                    return wav
            raise

    async def _edge(self, text: str, mp3: Path, wav: Path, emotion: str) -> None:
        import edge_tts

        rate_d, pitch_d, volume_d = EMOTION_PROSODY.get(emotion, (0, 0, 0))
        communicate = edge_tts.Communicate(
            text,
            voice=self.settings.edge_voice,
            rate=_shift(self.settings.edge_rate, rate_d, "%"),
            pitch=_shift(self.settings.edge_pitch, pitch_d, "Hz"),
            volume=_shift("+0%", volume_d, "%"),
        )
        await communicate.save(str(mp3))
        try:
            await self._convert(mp3, wav)
        finally:
            mp3.unlink(missing_ok=True)

    async def _say(self, text: str, aiff: Path, wav: Path, emotion: str) -> None:
        if not shutil.which("say") or not self.has_afconvert():
            raise RuntimeError("system `say`/`afconvert` TTS requires macOS")
        rate_d = EMOTION_PROSODY.get(emotion, (0, 0, 0))[0]
        rate = max(120, min(260, self.settings.say_rate + int(rate_d * 0.8)))
        try:
            proc = await asyncio.create_subprocess_exec(
                "say", "-v", self.settings.say_voice, "-r", str(rate), "-o", str(aiff), text,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            _, err = await proc.communicate()
            if proc.returncode != 0:
                raise RuntimeError(f"say failed: {err.decode(errors='ignore')[:200]}")
            await self._convert(aiff, wav)
        finally:
            aiff.unlink(missing_ok=True)

    async def _gpt_sovits(self, text: str, raw: Path, wav: Path, emotion: str) -> None:
        if not self.settings.gpt_sovits_ref_audio:
            raise RuntimeError("GPT_SOVITS_REF_AUDIO is not set")
        speed = {"sad": 0.92, "excited": 1.08, "happy": 1.04, "shy": 0.97, "angry": 1.02}.get(emotion, 1.0)
        payload = {
            "text": text,
            "text_language": self.settings.gpt_sovits_text_language,
            "refer_wav_path": self.settings.gpt_sovits_ref_audio,
            "prompt_text": self.settings.gpt_sovits_prompt_text,
            "prompt_language": self.settings.gpt_sovits_prompt_language,
            "speed_factor": speed,
            "top_k": 15,
            "temperature": 0.8,
        }
        url = self.settings.gpt_sovits_url.rstrip("/") + "/"
        async with httpx.AsyncClient(timeout=self.settings.gpt_sovits_timeout) as client:
            r = await client.post(url, json=payload)
        if r.status_code >= 400:
            raise RuntimeError(f"GPT-SoVITS HTTP {r.status_code}: {r.text[:300]}")
        try:
            raw.write_bytes(r.content)
            await self._convert(raw, wav)
        finally:
            raw.unlink(missing_ok=True)

    async def _openai(self, text: str, raw: Path, wav: Path, emotion: str) -> None:
        if not self.settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is required for OpenAI TTS")
        url = self.settings.openai_base_url.rstrip("/") + "/audio/speech"
        headers = {"Authorization": f"Bearer {self.settings.openai_api_key}"}
        payload = {
            "model": self.settings.openai_tts_model,
            "voice": self.settings.openai_tts_voice,
            "input": text,
            "response_format": "wav",
        }
        async with httpx.AsyncClient(timeout=120) as client:
            r = await client.post(url, headers=headers, json=payload)
        if r.status_code >= 400:
            raise RuntimeError(f"OpenAI TTS HTTP {r.status_code}: {r.text[:300]}")
        try:
            raw.write_bytes(r.content)
            await self._convert(raw, wav)
        finally:
            raw.unlink(missing_ok=True)

    async def _convert(self, source: Path, out: Path) -> None:
        def run() -> None:
            if shutil.which("ffmpeg"):
                cmd = [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
                    "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", str(out),
                ]
            elif self.has_afconvert():
                cmd = [
                    "afconvert", str(source), str(out),
                    "-f", "WAVE", "-d", "LEI16@16000", "-c", "1",
                ]
            else:
                raise RuntimeError("need ffmpeg (or macOS afconvert) to make 16 kHz mono WAV")
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError((proc.stderr or proc.stdout or "audio conversion failed")[:400])

        await asyncio.to_thread(run)
