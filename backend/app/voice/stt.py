"""Speech → text (plan §6.1 step 7). Gemini listens to the voice note; Groq Whisper is an
optional backup (GROQ_STT_MODEL). The LLM router handles retries and fallback.
"""

from __future__ import annotations

from typing import Optional

from app.agent.llm import LLMClient
from app.log import get_logger
from app.voice import audio

log = get_logger(__name__)

# Audio formats Gemini accepts directly. Anything else (e.g. M4A) is converted to OGG first.
GEMINI_AUDIO_MIMES = {"audio/ogg", "audio/wav", "audio/x-wav", "audio/mp3", "audio/mpeg",
                      "audio/aiff", "audio/aac", "audio/flac"}

LANGUAGE_HINTS = {
    "kn": "Kannada. Write Kannada in Kannada script",
    "hi": "Hindi. Write Hindi in Devanagari script",
    "en": "English (Indian accent)",
}

NO_SPEECH = "NO_SPEECH"

PROMPT = """\
Transcribe this WhatsApp voice note word for word.
The speaker is a woman in India talking about her small business. She most likely speaks
{hint}. She may mix in English words: write only those in English letters, never the
words of her own language.
Names she may say: FSSAI, Udyam, GST, MRP, PAN, Aadhaar, MUDRA, UPI, WhatsApp, Amazon.
Return ONLY the transcript: no translation, no notes, no quotes.
If there is no clear speech, return exactly {no_speech}."""


async def transcribe(audio_bytes: bytes, mime: str, language_hint: Optional[str],
                     llm: LLMClient, ffmpeg: str = "ffmpeg") -> str:
    """Return what she said, or "" if nothing could be heard."""
    mime = (mime or "").split(";")[0].strip().lower()
    if mime not in GEMINI_AUDIO_MIMES:
        log.info("Converting %s audio to OGG for speech-to-text", mime or "unknown")
        audio_bytes, mime = await audio.to_ogg_opus(audio_bytes, ffmpeg), "audio/ogg"
    hint = LANGUAGE_HINTS.get(language_hint or "", "Kannada, Hindi or English")
    prompt = PROMPT.format(hint=hint, no_speech=NO_SPEECH)
    text = (await llm.transcribe(audio_bytes, mime, prompt, language_hint)).strip()
    text = text.strip('"“”').strip()
    if not text or text.upper().rstrip(".") == NO_SPEECH:
        return ""
    return text
