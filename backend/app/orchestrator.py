from __future__ import annotations

import asyncio
import logging

from .config import Settings
from .emotions import classify, fuse, intensity_of, reply_emotion
from .llm import LLMService
from .memory import MemoryStore
from .prosody import analyze
from .schemas import ChatResponse
from .tts import TTSService

logger = logging.getLogger(__name__)


class CompanionOrchestrator:
    def __init__(self, settings: Settings, memory: MemoryStore):
        self.settings = settings
        self.memory = memory
        self.llm = LLMService(settings)
        self.tts = TTSService(settings)

    async def handle(self, device_id: str, user_text: str, wav_bytes: bytes | None = None) -> ChatResponse:
        user_text = (user_text or "").strip()
        if not user_text:
            raise ValueError("empty transcript")

        profile, history, fact_rows, episodes = await asyncio.gather(
            asyncio.to_thread(self.memory.profile, device_id),
            asyncio.to_thread(self.memory.history, device_id, 12),
            asyncio.to_thread(self.memory.facts, device_id, 24),
            asyncio.to_thread(self.memory.episodes, device_id, 4),
        )
        recalled = await asyncio.to_thread(self.memory.recall, device_id, user_text, 5)
        facts = [f"{f['kind']}: {f['value']}" for f in fact_rows]
        # If the user just said "叫我阿林", use it in this very reply.
        new_nickname, _ = self.memory.extract_facts(user_text)
        nickname_for_prompt = new_nickname or profile.nickname
        prosody = await asyncio.to_thread(analyze, wav_bytes) if wav_bytes else None

        text_emotion = classify(user_text)
        plan = await self.llm.respond(
            user_text,
            nickname=nickname_for_prompt,
            affection=profile.affection,
            stage=profile.stage,
            history=history,
            facts=facts,
            recalled=[{"role": r.role, "text": r.text, "emotion": r.emotion} for r in recalled],
            episodes=episodes,
            style=profile.style,
            text_emotion=text_emotion,
            prosody=prosody.as_dict() if prosody else None,
        )

        # If the model could not run, don't let its scripted guess override the
        # acoustic hint; fuse text + voice instead.
        llm_emotion = None if plan.get("fallback") else plan.get("user_emotion")
        user_emotion = fuse(text_emotion, llm_emotion, prosody.as_dict() if prosody else None)
        assistant_emotion = plan["assistant_emotion"]
        if user_emotion == "sad" and assistant_emotion in {"happy", "excited", "playful"}:
            assistant_emotion = "sad"
        if user_emotion == "angry" and assistant_emotion == "angry":
            assistant_emotion = "shy"
        if not llm_emotion:
            assistant_emotion = reply_emotion(user_emotion, profile.affection)
        intensity = max(float(plan.get("intensity") or 0.5), intensity_of(user_text, user_emotion, prosody.as_dict() if prosody else None))

        affection = await asyncio.to_thread(
            self.memory.remember_exchange,
            device_id,
            user_text,
            plan["reply"],
            user_emotion,
            assistant_emotion,
            intensity,
            plan.get("affection_delta", 0),
            plan.get("memory_updates", []),
            plan.get("nickname") or None,
            plan.get("comfort") or "",
        )

        synth = await self.tts.synthesize_pair(
            plan.get("comfort", ""), plan["reply"], assistant_emotion
        )
        audio_url = f"/api/v1/audio/{synth.path.name}"
        if self.settings.public_base_url:
            audio_url = self.settings.public_base_url.rstrip("/") + audio_url

        memory_note = ""
        if plan.get("memory_updates"):
            memory_note = "；".join(str(u.get("value", "")) for u in plan["memory_updates"] if isinstance(u, dict))[:120]

        return ChatResponse(
            request_id=synth.path.stem,
            asr_text=user_text,
            reply=plan["reply"],
            comfort=plan.get("comfort", ""),
            user_emotion=user_emotion,
            assistant_emotion=assistant_emotion,
            intensity=round(intensity, 2),
            affection=affection,
            stage=self.memory.profile(device_id).stage,
            audio_url=audio_url,
            audio_bytes=synth.audio_bytes,
            comfort_ms=synth.comfort_ms,
            memory_note=memory_note,
            llm_fallback=bool(plan.get("fallback")),
        )
