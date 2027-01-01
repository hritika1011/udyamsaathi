"""Text → WhatsApp voice note.

    ogg = await synthesize("नमस्ते", "hi", settings)

Sarvam AI (if SARVAM_API_KEY is set) speaks Indian languages naturally. If there's no key
or Sarvam fails, the free gTTS is used. ffmpeg then converts the audio to OGG/Opus,
which WhatsApp plays as a voice note. Only the first VOICE_REPLY_MAX_CHARS characters
are spoken; she gets the full reply as text anyway.
"""

from __future__ import annotations

import asyncio
import base64
import io
import re

import httpx

from app.config import Settings
from app.log import get_logger
from app.voice import audio

log = get_logger(__name__)

SARVAM_LANGUAGES = {"kn": "kn-IN", "hi": "hi-IN", "en": "en-IN"}
GTTS_LANGUAGES = {"kn": "kn", "hi": "hi", "en": "en"}


class TTSError(RuntimeError):
    pass


# ---------------------------------------------------------------- text clean-up

_URL = re.compile(r"https?://\S+|www\.\S+")
_BRACKETS = re.compile(r"\[[^\]]*\]")  # system notes like "[options: …]"
_FORMATTING = re.compile(r"[*_~`#>|]")
# Emoji and pictographs (speech engines read them out oddly, or as their names).
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]")
_SENTENCE_END = re.compile(r"[.!?।॥](?=\s|$)")


def speakable(text: str, max_chars: int = 500) -> str:
    """Make a chat reply sound right when read aloud, and keep it short.

    Removes links, emoji, WhatsApp formatting and [system notes]. Cuts at the last full
    sentence that fits in `max_chars` (or the last whole word if there's no sentence end).
    """
    text = _URL.sub(" ", text or "")
    text = _BRACKETS.sub(" ", text)
    text = _FORMATTING.sub("", text)
    text = _EMOJI.sub("", text)
    text = re.sub(r"\s*\n\s*", ". ", text.strip())  # lines become pauses
    text = re.sub(r"([.!?।॥])(\s*\.)+", r"\1", text)  # no double stops
    text = re.sub(r"\s+", " ", text).strip(" .")
    if text and not _SENTENCE_END.search(text[-1]):
        text += "."
    if len(text) <= max_chars:
        return text if text.strip(".") else ""
    head = text[:max_chars]
    ends = [m.end() for m in _SENTENCE_END.finditer(head)]
    if ends and ends[-1] > max_chars // 3:
        return head[: ends[-1]].strip()
    return head.rsplit(" ", 1)[0].strip() + "…"


# ---------------------------------------------------------------- engines

async def sarvam_tts(text: str, language: str, settings: Settings) -> bytes:
    """Returns WAV bytes from Sarvam's text-to-speech REST API."""
    body: dict = {"text": text, "target_language_code": SARVAM_LANGUAGES.get(language, "en-IN")}
    if settings.sarvam_tts_model:
        body["model"] = settings.sarvam_tts_model
    if settings.sarvam_speaker:
        body["speaker"] = settings.sarvam_speaker
    url = settings.sarvam_base_url.rstrip("/") + "/text-to-speech"
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
        resp = await client.post(url, json=body,
                                 headers={"api-subscription-key": settings.sarvam_api_key})
    if resp.status_code >= 400:
        raise TTSError(f"Sarvam {resp.status_code}: {resp.text[:200]}")
    try:
        audios = resp.json()["audios"]
        return b"".join(base64.b64decode(a) for a in audios)
    except (KeyError, TypeError, ValueError) as e:
        raise TTSError(f"Sarvam reply not understood: {e!r}") from e


def _gtts_mp3(text: str, language: str, timeout: float) -> bytes:
    from gtts import gTTS

    buf = io.BytesIO()
    # tld "co.in" gives an Indian accent for English.
    gTTS(text=text, lang=GTTS_LANGUAGES.get(language, "en"), tld="co.in",
         timeout=timeout).write_to_fp(buf)
    return buf.getvalue()


async def gtts_tts(text: str, language: str, settings: Settings) -> bytes:
    """Returns MP3 bytes from gTTS (free, no key). gTTS is blocking, so it runs in a thread."""
    try:
        return await asyncio.to_thread(_gtts_mp3, text, language,
                                       settings.http_timeout_seconds)
    except Exception as e:  # gTTS raises its own errors, plus requests' errors
        raise TTSError(f"gTTS failed: {e!r}") from e


# ---------------------------------------------------------------- main entry

async def synthesize(text: str, language: str, settings: Settings) -> bytes:
    """Text → OGG/Opus voice note bytes. Raises TTSError if nothing worked."""
    spoken = speakable(text, settings.voice_reply_max_chars)
    if not spoken:
        raise TTSError("Nothing to say")

    raw: bytes = b""
    if settings.sarvam_api_key:
        try:
            raw = await sarvam_tts(spoken, language, settings)
        except (TTSError, httpx.HTTPError) as e:
            log.warning("Sarvam TTS failed, using gTTS instead: %s", e)
    if not raw:
        raw = await gtts_tts(spoken, language, settings)

    try:
        return await audio.to_ogg_opus(raw, settings.ffmpeg_binary)
    except audio.AudioError as e:
        raise TTSError(str(e)) from e
