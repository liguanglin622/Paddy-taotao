from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- identity -----------------------------------------------------------
    persona_name: str = "桃桃"
    device_token: str = "dev-local-token"

    # --- ASR ----------------------------------------------------------------
    asr_provider: str = "whisper_cpp"          # whisper_cpp | openai | local | none
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    asr_model: str = "whisper-1"
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_cpp_bin: str = "whisper-cli"
    whisper_cpp_model: str = "./models/ggml-base.bin"
    whisper_server_url: str = "http://127.0.0.1:8081/inference"

    # --- LLM (any OpenAI-compatible /chat/completions endpoint) -------------
    # Local llama.cpp: http://127.0.0.1:8080/v1
    # DeepSeek:       https://api.deepseek.com/v1
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_temperature: float = 0.75
    llm_timeout: float = 90.0
    llm_json_mode: bool = True

    # --- TTS ----------------------------------------------------------------
    # edge (works out of the box, natural Mandarin) | gpt_sovits | say | openai
    tts_provider: str = "edge"
    edge_voice: str = "zh-CN-XiaoyiNeural"
    edge_rate: str = "+4%"
    edge_pitch: str = "+2Hz"
    say_voice: str = "Tingting"
    say_rate: int = 185
    gpt_sovits_url: str = "http://127.0.0.1:9880"
    gpt_sovits_ref_audio: str = ""
    gpt_sovits_prompt_text: str = ""
    gpt_sovits_prompt_language: str = "zh"
    gpt_sovits_text_language: str = "zh"
    gpt_sovits_timeout: float = 180.0
    openai_tts_model: str = "gpt-4o-mini-tts"
    openai_tts_voice: str = "nova"

    comfort_pause_ms: int = 220
    public_base_url: str = ""
    data_dir: Path = Path("./data")

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "taotao.db"

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_model)

    def ensure_dirs(self) -> None:
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
