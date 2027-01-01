"""Turn a raw WhatsApp Cloud API webhook payload into simple `InboundMessage` objects.

Status updates (sent / delivered / read) are ignored.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

from app.log import get_logger

log = get_logger(__name__)

MessageType = Literal["text", "audio", "image", "interactive", "other"]


class InboundMessage(BaseModel):
    wa_message_id: str
    wa_id: str                      # sender's WhatsApp number
    profile_name: Optional[str] = None
    type: MessageType
    raw_type: str                   # the original WhatsApp type, e.g. "button", "sticker"
    text: Optional[str] = None      # text body, image caption, or button/list title
    media_id: Optional[str] = None
    mime_type: Optional[str] = None
    is_voice: bool = False          # audio recorded as a voice note (vs. a shared file)
    voice_reply: bool = True        # False = answer a voice note with text only (voice chat page)
    interactive_id: Optional[str] = None
    timestamp: Optional[int] = None


def _parse_one(msg: dict, names: dict[str, str]) -> Optional[InboundMessage]:
    wa_id = msg.get("from")
    msg_id = msg.get("id")
    if not wa_id or not msg_id:
        return None

    raw_type = msg.get("type", "unknown")
    base = {
        "wa_message_id": msg_id,
        "wa_id": wa_id,
        "profile_name": names.get(wa_id),
        "raw_type": raw_type,
        "timestamp": int(msg["timestamp"]) if str(msg.get("timestamp", "")).isdigit() else None,
    }

    if raw_type == "text":
        return InboundMessage(**base, type="text", text=msg.get("text", {}).get("body", ""))

    if raw_type == "audio":
        audio = msg.get("audio", {})
        return InboundMessage(**base, type="audio", media_id=audio.get("id"),
                              mime_type=audio.get("mime_type"),
                              is_voice=bool(audio.get("voice", False)))

    if raw_type == "image":
        image = msg.get("image", {})
        return InboundMessage(**base, type="image", media_id=image.get("id"),
                              mime_type=image.get("mime_type"), text=image.get("caption"))

    if raw_type == "interactive":
        inter = msg.get("interactive", {})
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        return InboundMessage(**base, type="interactive", interactive_id=reply.get("id"),
                              text=reply.get("title"))

    if raw_type == "button":  # quick-reply button on a template message
        button = msg.get("button", {})
        return InboundMessage(**base, type="interactive", interactive_id=button.get("payload"),
                              text=button.get("text"))

    return InboundMessage(**base, type="other")


def parse_webhook(payload: dict) -> list[InboundMessage]:
    """Return all user messages in a webhook payload (usually just one)."""
    out: list[InboundMessage] = []
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return out
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            if change.get("field") != "messages":
                continue
            value = change.get("value") or {}
            names = {
                c.get("wa_id"): (c.get("profile") or {}).get("name")
                for c in value.get("contacts") or []
            }
            for msg in value.get("messages") or []:
                try:
                    parsed = _parse_one(msg, names)
                except Exception:  # never let one odd message break the rest
                    log.exception("Could not parse a WhatsApp message")
                    continue
                if parsed:
                    out.append(parsed)
    return out
