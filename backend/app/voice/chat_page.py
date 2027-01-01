"""The whole app in the browser, by voice, for testing without WhatsApp (DRY_RUN only).

    .venv/bin/python scripts/web_demo.py      starts everything and opens this page
    http://localhost:8000/dev/voice-chat      (the microphone needs localhost or https)

GET  /dev/voice-chat               the page (voice_chat.html)
POST /dev/voice-chat/send          one message (a recording, a photo, typed text or a tapped
                                   option) → the bot's replies, as WhatsApp payloads.
                                   speak=true: every reply is spoken; speak=false: none
                                   is. Left out: only after a voice note, like WhatsApp
GET  /dev/voice-chat/history       the end of her last conversation, to show it again
GET  /dev/voice-chat/media/{name}  a voice note, picture or PDF the bot sent

Messages go through the same `handle_inbound` as WhatsApp, so the bot behaves the same.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings
from app.log import get_logger
from app.pipeline import handle_inbound
from app.voice import tts
from app.whatsapp import media
from app.whatsapp.parser import InboundMessage

log = get_logger(__name__)
router = APIRouter(prefix="/dev/voice-chat")

PAGE = Path(__file__).with_name("voice_chat.html")
FAKE_WA_ID = re.compile(r"91000\d{7}")  # made-up numbers only (hard rule 6)
PHOTO_TYPES = ("image/jpeg", "image/png", "image/webp")
HISTORY_SHOWN = 30  # messages shown when she opens the page again
MEDIA_NAME = re.compile(r"[A-Za-z0-9_]{1,80}\.(ogg|png|jpg|pdf|txt)")


class Typed(BaseModel):
    text: str = ""
    option_id: str = ""  # a tapped button or list row


def _dry_run_settings() -> Settings:
    settings = get_settings()
    if not settings.dry_run:
        raise HTTPException(status_code=404)
    return settings


@router.get("", response_class=HTMLResponse)
async def page():
    _dry_run_settings()
    return PAGE.read_text(encoding="utf-8")


@router.post("/send")
async def send(request: Request, wa_id: str, speak: Optional[bool] = None):
    settings = _dry_run_settings()
    if not FAKE_WA_ID.fullmatch(wa_id):
        raise HTTPException(status_code=400, detail="wa_id must be a made-up 91000… number")
    body = await request.body()
    if len(body) > media.MAX_MEDIA_BYTES:
        raise HTTPException(status_code=413, detail="The file is too big")
    mime = request.headers.get("content-type", "")
    msg_id = f"web.{uuid.uuid4().hex}"
    base = {"wa_message_id": msg_id, "wa_id": wa_id, "profile_name": "Test User"}

    if mime.startswith("audio/"):
        media.dev_uploads[msg_id] = (body, mime)
        msg = InboundMessage(**base, type="audio", raw_type="audio", mime_type=mime,
                             media_id=media.UPLOAD_PREFIX + msg_id, is_voice=True,
                             voice_reply=speak is not False)
    elif mime in PHOTO_TYPES:
        media.dev_uploads[msg_id] = (body, mime)
        msg = InboundMessage(**base, type="image", raw_type="image", mime_type=mime,
                             media_id=media.UPLOAD_PREFIX + msg_id)
    else:
        try:
            typed = Typed.model_validate_json(body)
        except ValidationError:
            raise HTTPException(status_code=400, detail="send audio, a photo, or JSON with text")
        if typed.option_id:
            msg = InboundMessage(**base, type="interactive", raw_type="interactive",
                                 interactive_id=typed.option_id, text=typed.text)
        else:
            msg = InboundMessage(**base, type="text", raw_type="text", text=typed.text)

    state = request.app.state
    before = await state.store.list_outbox(wa_id=wa_id)
    last_id = before[-1]["id"] if before else 0
    try:
        await handle_inbound(msg, state.store, state.sender, settings, state.llm,
                             getattr(state, "embedder", None))
    finally:
        media.dev_uploads.pop(msg_id, None)  # never read, e.g. no language chosen yet
    rows = await state.store.list_outbox(wa_id=wa_id, after_id=last_id)
    replies = [_for_page(row["payload"]) for row in rows]
    if speak and not any(r["type"] == "audio" for r in replies):
        user = await state.store.get_or_create_user(wa_id)
        if user.language and (name := await _speak(replies, user.language, settings)):
            # Before the question, so its buttons stay at the bottom.
            at = next((i for i, r in enumerate(replies) if r["type"] == "interactive"),
                      len(replies))
            replies.insert(at, {"type": "audio", "audio": {},
                                "media_url": f"/dev/voice-chat/media/{name}"})
    return {"replies": replies}


@router.get("/history")
async def history(request: Request, wa_id: str):
    _dry_run_settings()
    if not FAKE_WA_ID.fullmatch(wa_id):
        raise HTTPException(status_code=400, detail="wa_id must be a made-up 91000… number")
    store = request.app.state.store
    user = await store.get_or_create_user(wa_id)
    shown = [_readable(m) for m in await store.recent_messages(user.id, HISTORY_SHOWN)]
    return {"messages": [m for m in shown if m["text"]]}


def _readable(message: dict) -> dict:
    """A saved message without the notes meant for the LLM, e.g. "[voice note] ..."."""
    text, options = message["content"], []
    if message["role"] == "user":
        text = re.sub(r"^\[voice note\] ", "🎤 ", text)
        text = re.sub(r"^\[user sent a photo\](?: Caption:)?", "📷", text)
        text = re.sub(r"\s*\[tapped option: [^\]]*\]$|^\[[^\]]*\]$", "", text)
    else:
        if found := re.search(r"\n\[options: ([^\]]*)\]\s*$", text):
            options = found.group(1).split(" | ")
        text = re.sub(r"\n\[options: [^\]]*\]", "", text)
        text = re.sub(r"\[sent \w+: ([^\]]*)\]", r"📎 \1", text)
    return {"role": message["role"], "text": text.strip(), "options": options}


async def _speak(replies: list[dict], language: str, settings: Settings) -> Optional[str]:
    """Save the replies as speech; returns the file name. The text is enough if it fails."""
    parts = []
    for r in replies:
        if r["type"] == "text" and not r["text"]["body"].startswith("🎤"):
            parts.append(r["text"]["body"])
        elif r["type"] == "interactive":
            c = r["interactive"]
            options = ([b["reply"] for b in c["action"]["buttons"]] if c["type"] == "button"
                       else [row for sec in c["action"]["sections"] for row in sec["rows"]])
            parts += [c["body"]["text"], ", ".join(o["title"] for o in options)]
    if not parts:
        return None
    text = "\n".join(parts)
    # Named after the words, so a fixed message (like the first one) is only made once.
    name = f"web_{hashlib.sha256(f'{language}:{text}'.encode()).hexdigest()[:32]}.ogg"
    path = settings.dry_run_media_path / name
    if path.is_file():
        return name
    try:
        ogg = await tts.synthesize(text, language, settings)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(ogg)
        return name
    except (tts.TTSError, OSError) as e:
        log.warning("Voice reply skipped: %s", e)
        return None


def _for_page(payload: dict) -> dict:
    """The WhatsApp payload, plus a `media_url` the page can open."""
    info = (payload.get(payload["type"]) or {}).get("_dry_run_media") or {}
    if saved := info.get("saved_to"):
        return {**payload, "media_url": f"/dev/voice-chat/media/{Path(saved).name}"}
    return payload


@router.get("/media/{name}")
async def saved_media(name: str):
    settings = _dry_run_settings()
    path = settings.dry_run_media_path / name
    if not MEDIA_NAME.fullmatch(name) or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path)
