from __future__ import annotations

import asyncio
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx

from .config import Settings


class ASRUnavailable(RuntimeError):
    pass


class ASRService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._local_model = None

    async def transcribe(self, audio: bytes, content_type: str = "audio/wav", hint: str = "") -> str:
        provider = self.settings.asr_provider.lower().strip()
        if not audio:
            raise ValueError("empty audio")
        if provider == "openai":
            return await self._openai(audio, content_type)
        if provider == "local":
            return await asyncio.to_thread(self._local, audio, content_type)
        if provider == "whisper_cpp":
            return await asyncio.to_thread(self._whisper_cpp, audio, content_type, hint)
        if provider == "whisper_server":
            return await self._whisper_server(audio, content_type)
        raise ASRUnavailable(
            "ASR is disabled. Set ASR_PROVIDER=whisper_cpp, openai, or local."
        )

    async def _openai(self, audio: bytes, content_type: str) -> str:
        if not self.settings.openai_api_key:
            raise ASRUnavailable("OPENAI_API_KEY is not set")
        suffix = ".wav" if "wav" in content_type else ".webm"
        url = self.settings.openai_base_url.rstrip("/") + "/audio/transcriptions"
        headers = {"Authorization": f"Bearer {self.settings.openai_api_key}"}
        files = {"file": (f"utterance{suffix}", audio, content_type or "audio/wav")}
        data = {"model": self.settings.asr_model, "language": "zh", "response_format": "json"}
        async with httpx.AsyncClient(timeout=90) as client:
            r = await client.post(url, headers=headers, files=files, data=data)
        if r.status_code >= 400:
            raise RuntimeError(f"ASR HTTP {r.status_code}: {r.text[:300]}")
        payload = r.json()
        text = (payload.get("text") or "").strip()
        if not text:
            raise RuntimeError("ASR returned empty text")
        return text

    def _local(self, audio: bytes, content_type: str) -> str:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise ASRUnavailable(
                "faster-whisper is missing; pip install -r requirements-local.txt"
            ) from exc
        if self._local_model is None:
            self._local_model = WhisperModel(
                self.settings.whisper_model,
                device=self.settings.whisper_device,
                compute_type=self.settings.whisper_compute_type,
            )
        suffix = ".wav" if "wav" in content_type else ".webm"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(audio)
            path = Path(f.name)
        try:
            segments, _ = self._local_model.transcribe(
                str(path), language="zh", vad_filter=True, beam_size=5
            )
            text = "".join(seg.text for seg in segments).strip()
        finally:
            path.unlink(missing_ok=True)
        if not text:
            raise RuntimeError("ASR returned empty text")
        return text


    async def _whisper_server(self, audio: bytes, content_type: str) -> str:
        url = self.settings.whisper_server_url
        files = {"file": ("utterance.wav", audio, content_type or "audio/wav")}
        data = {"response_format": "json", "language": "zh"}
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(url, files=files, data=data)
        if r.status_code >= 400:
            raise RuntimeError(f"whisper-server HTTP {r.status_code}: {r.text[:300]}")
        payload = r.json()
        text = (payload.get("text") or "").strip()
        if not text:
            raise RuntimeError("ASR returned empty text")
        return text

    def _whisper_cpp(self, audio: bytes, content_type: str, hint: str = "") -> str:
        binary = shutil.which(self.settings.whisper_cpp_bin)
        if not binary:
            raise ASRUnavailable(
                f"whisper.cpp binary not found: {self.settings.whisper_cpp_bin}. "
                "Run backend/scripts/setup_whisper_cpp.sh."
            )
        model = Path(self.settings.whisper_cpp_model)
        if not model.is_file():
            raise ASRUnavailable(
                f"whisper.cpp model not found: {model}. "
                "Run backend/scripts/setup_whisper_cpp.sh."
            )
        suffix = ".wav" if "wav" in content_type else ".webm"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(audio)
            in_path = Path(f.name)
        out_path = in_path.with_suffix(".16k.wav")
        try:
            if suffix != ".wav":
                if not shutil.which("ffmpeg"):
                    raise ASRUnavailable("ffmpeg is required to transcode non-WAV audio")
                subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(in_path),
                     "-ac", "1", "-ar", "16000", str(out_path)],
                    check=True, capture_output=True,
                )
            else:
                out_path = in_path
            proc = subprocess.run(
                [binary, "-m", str(model), "-f", str(out_path), "-l", "zh", "-t", "6",
                 "-nt", "-np"],
                capture_output=True, text=True, timeout=120, check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError((proc.stderr or proc.stdout or "whisper.cpp failed")[:400])
            text = " ".join(proc.stdout.split()).strip()
        finally:
            in_path.unlink(missing_ok=True)
            if out_path != in_path:
                out_path.unlink(missing_ok=True)
        if not text:
            raise RuntimeError("ASR returned empty text")
        return text
