"""All settings come from environment variables (or the `.env` file in the repo root)."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # App
    app_base_url: str = "http://localhost:8000"
    web_base_url: str = "http://localhost:3000"
    dry_run: bool = True
    cron_secret: str = ""
    source_stale_days: int = 30
    # Cached answers to common questions are reused for this many days (0 = no cache)
    answer_cache_days: int = 7
    # Without DATABASE_URL, the knowledge base built by `python -m app.rag.ingest` is kept
    # in this file (relative paths are from the repo root). Empty = don't keep it.
    knowledge_local_file: str = "backend/knowledge/local_index.json"
    local_media_dir: str = "backend/tests/fixtures"

    # Reminders (Phase 9, POST /cron/reminders)
    reminder_due_days: int = 3  # remind when a step is due within this many days
    reminder_inactive_days: int = 3  # nudge her when she hasn't written for this long
    reminder_repeat_days: int = 3  # the same step is reminded at most this often
    rule_notice_days: int = 14  # keep trying to tell users about a rule change this long
    # Approved WhatsApp template for messages outside the 24-hour window. Empty = those
    # reminders are skipped (Meta may charge for template messages).
    wa_reminder_template: str = ""

    # Team alerts
    team_alert_telegram_bot_token: str = ""
    team_alert_chat_id: str = ""

    # WhatsApp Cloud API
    wa_graph_version: str = "v26.0"
    wa_phone_number_id: str = ""
    wa_access_token: str = ""
    wa_app_secret: str = ""
    wa_verify_token: str = ""

    # LLMs
    gemini_api_key: str = ""
    gemini_model: str = ""
    gemini_embed_model: str = ""
    # Public Gemini API (Google AI Studio keys). Set explicitly so stray GOOGLE_* env vars
    # on a laptop can't send requests somewhere else.
    gemini_base_url: str = "https://generativelanguage.googleapis.com/"
    gemini_api_version: str = "v1beta"
    groq_api_key: str = ""
    groq_model: str = ""
    # Optional backup speech-to-text on Groq (a Whisper model name). Empty = Gemini only.
    groq_stt_model: str = ""

    # Voice
    sarvam_api_key: str = ""  # empty = use gTTS for voice replies
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_tts_model: str = ""  # empty = Sarvam's default model
    sarvam_speaker: str = ""  # empty = the model's default voice
    voice_reply_max_chars: int = 500  # only this much of a reply is spoken
    ffmpeg_binary: str = "ffmpeg"
    # DRY_RUN only: outbound media (voice replies, later PDFs) is saved here so you can
    # open it. Relative paths are from the repo root.
    dry_run_media_dir: str = "backend/.dryrun_media"

    # Database / storage
    database_url: str = ""
    supabase_url: str = ""
    supabase_service_key: str = ""
    supabase_bucket: str = "media"

    # HTTP
    http_timeout_seconds: float = 20.0
    llm_timeout_seconds: float = 60.0
    # One message (speech-to-text + AI + tools + reply) must finish in this time, or she
    # gets a "that took too long" message.
    message_timeout_seconds: float = 150.0
    # Her messages are handled one at a time; this many more may wait in line. Extra ones
    # get a polite "I'm still working on your last message".
    user_max_waiting: int = 1

    @property
    def graph_base(self) -> str:
        return f"https://graph.facebook.com/{self.wa_graph_version}"

    @property
    def local_media_path(self) -> Path:
        p = Path(self.local_media_dir)
        return (p if p.is_absolute() else REPO_ROOT / p).resolve()

    @property
    def dry_run_media_path(self) -> Path:
        p = Path(self.dry_run_media_dir)
        return p if p.is_absolute() else REPO_ROOT / p

    @property
    def knowledge_local_path(self) -> Optional[Path]:
        if not self.knowledge_local_file:
            return None
        p = Path(self.knowledge_local_file)
        return p if p.is_absolute() else REPO_ROOT / p

    @property
    def storage_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_key)


@lru_cache
def get_settings() -> Settings:
    # Tests set UDYAM_IGNORE_ENV_FILE=1 so a developer's real .env can't affect them.
    if os.environ.get("UDYAM_IGNORE_ENV_FILE") == "1":
        return Settings(_env_file=None)
    return Settings()
