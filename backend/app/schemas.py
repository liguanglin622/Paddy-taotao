from __future__ import annotations

from pydantic import BaseModel, Field


class ChatResponse(BaseModel):
    request_id: str
    asr_text: str
    reply: str
    comfort: str = ""
    user_emotion: str
    assistant_emotion: str
    intensity: float = 0.5
    affection: int = Field(ge=0, le=100)
    stage: str = ""
    audio_url: str
    audio_bytes: int
    comfort_ms: int = 0
    memory_note: str = ""
    llm_fallback: bool = False


class HealthResponse(BaseModel):
    ok: bool
    asr_provider: str
    llm_configured: bool
    llm_model: str = ""
    tts_provider: str
    tts_voice: str = ""
    ffmpeg_available: bool


class WakeCheckResponse(BaseModel):
    text: str = ""
    wake: bool = False
    end: bool = False
