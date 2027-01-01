"""What happens to each incoming WhatsApp message (plan §6.1).

Normal messages go to the AI agent, which gets to know her business.
Voice notes (Phase 3): speech → text (she sees "🎤 <what we heard>"), then the agent,
then the reply comes back as text AND as a voice note.
Photos (Phase 6): if her roadmap has the label step, a product photo starts the label
(`start_label` runs straight away and the agent gets its result).
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from typing import Any, Optional

from app.agent import tools
from app.agent.llm import LLMClient, LLMUnavailable
from app.agent.loop import HISTORY_MESSAGES, AgentResult, run_agent
from app.config import Settings
from app.db import Store, User
from app.i18n.strings import CHANGE_LANGUAGE_WORDS, LANGUAGE_BUTTONS, t
from app.log import get_logger
from app.voice import stt, tts
from app.whatsapp import media
from app.whatsapp.parser import InboundMessage
from app.whatsapp.sender import WhatsAppSender

log = get_logger(__name__)


async def handle_inbound(msg: InboundMessage, store: Store, sender: WhatsAppSender,
                         settings: Settings, llm: LLMClient, embedder: Any = None) -> None:
    """Process one message. Never raises: errors become a friendly reply.

    Messages from the same person are handled one at a time (she often sends two
    quick messages), so two agent runs can't overwrite each other's profile changes.
    A few may wait in line (USER_MAX_WAITING); more than that get a polite "I'm still
    working on your last message". Each message has a time limit
    (MESSAGE_TIMEOUT_SECONDS), so she always gets an answer.
    """
    try:
        if not await store.mark_processed(msg.wa_message_id):
            log.info("Duplicate message %s ignored", msg.wa_message_id)
            return
    except Exception:
        log.exception("Could not check message %s", msg.wa_message_id)
        await _safe_reply(store, sender, msg.wa_id, "try_again")
        return

    wa = msg.wa_id
    if _pending[wa] > settings.user_max_waiting:  # one running + the ones waiting
        log.info("Too many messages from %s at once: politely turned one away", wa)
        if wa not in _busy_told:  # say it once, not for every extra message
            _busy_told.add(wa)
            await _safe_reply(store, sender, wa, "still_working")
        return

    _pending[wa] += 1
    try:
        async with _user_locks.setdefault(wa, asyncio.Lock()):
            try:
                await asyncio.wait_for(_handle(msg, store, sender, settings, llm, embedder),
                                       settings.message_timeout_seconds)
            except TimeoutError:
                log.error("Message %s took longer than %ss", msg.wa_message_id,
                          settings.message_timeout_seconds)
                await _safe_reply(store, sender, wa, "took_too_long")
    finally:
        _pending[wa] -= 1
        if _pending[wa] <= 0:  # nothing running or waiting for her: forget her
            del _pending[wa]
            _user_locks.pop(wa, None)
            _busy_told.discard(wa)


# Per WhatsApp number: a lock, how many of her messages are running or waiting, and
# whether she was already told "still working". Fine for a single server process.
_user_locks: dict[str, asyncio.Lock] = {}
_pending: Counter[str] = Counter()
_busy_told: set[str] = set()


async def _safe_reply(store: Store, sender: WhatsAppSender, wa_id: str, key: str) -> None:
    """Send a fixed message in her language. Never raises."""
    try:
        user = await store.get_or_create_user(wa_id)
        await sender.send_text(wa_id, t(key, user.language))
    except Exception:
        log.exception("Could not send the %r message", key)


async def _handle(msg: InboundMessage, store: Store, sender: WhatsAppSender,
                  settings: Settings, llm: LLMClient, embedder: Any = None) -> None:
    user: Optional[User] = None
    try:
        user = await store.get_or_create_user(msg.wa_id, msg.profile_name)
        await store.touch_inbound(user.id)

        # 1. Language choice (button tap)
        if msg.type == "interactive" and msg.interactive_id in LANGUAGE_BUTTONS:
            await _set_language(msg, user, store, sender)
            return

        # 2. No language yet, or she asked to change it → show the buttons
        wants_change = (msg.type == "text"
                        and (msg.text or "").strip().lower() in CHANGE_LANGUAGE_WORDS)
        if user.language is None or wants_change:
            await sender.send_buttons(
                user.wa_id, t("choose_language"),
                [(bid, title) for bid, (title, _) in LANGUAGE_BUTTONS.items()],
            )
            return

        # 3. Message types the agent can't use
        if msg.type == "other":
            await store.save_message(user.id, "user", f"[unsupported: {msg.raw_type}]")
            await _send_text(store, sender, user, t("unsupported", user.language))
            return

        # 4. Normal message → agent
        history = await store.recent_messages(user.id, HISTORY_MESSAGES)
        voice = msg.type == "audio"
        try:
            user_text, meta, image = await _normalize(msg, user, settings, llm)
        except LLMUnavailable as e:  # speech-to-text is busy or not set up
            log.error("Speech-to-text unavailable: %s", e)
            await store.save_message(user.id, "user", "[voice note: could not transcribe]")
            await _send_text(store, sender, user, t("llm_busy", user.language))
            return
        await store.save_message(user.id, "user", user_text, meta)

        if voice:
            transcript = meta.get("transcript") or ""
            if not transcript:
                await _send_text(store, sender, user, t("voice_not_heard", user.language))
                return
            # Show her what we heard, so a mistake is easy to spot and correct.
            await sender.send_text(user.wa_id, f"🎤 _{transcript}_")

        ctx = tools.ToolContext(user=user, store=store, settings=settings,
                                profile=await store.get_profile(user.id),
                                llm=llm, embedder=embedder, image=image)
        if image is not None:
            user_text += await _photo_for_label(ctx, meta.get("url"))
        try:
            result = await run_agent(ctx, user_text, history, llm, image=image)
        except LLMUnavailable as e:
            log.error("LLM unavailable: %s", e)
            await _send_text(store, sender, user, t("llm_busy", user.language))
            return
        await _deliver(store, sender, user, result, settings, voice=voice and msg.voice_reply)

    except Exception:
        log.exception("Failed to handle message %s", msg.wa_message_id)
        try:
            await sender.send_text(msg.wa_id, t("try_again", user.language if user else None))
        except Exception:
            log.exception("Could not even send the error message")


async def _set_language(msg: InboundMessage, user: User, store: Store,
                        sender: WhatsAppSender) -> None:
    language = LANGUAGE_BUTTONS[msg.interactive_id][1]
    await store.set_language(user.id, language)
    user.language = language
    await store.save_message(user.id, "user", f"[chose language: {language}]")
    text = t("language_set", language)
    profile = await store.get_profile(user.id)
    if not profile.get("product"):  # new user: start discovery straight away
        text += "\n\n" + t("welcome_question", language)
    await _send_text(store, sender, user, text)


async def _normalize(msg: InboundMessage, user: User, settings: Settings, llm: LLMClient
                     ) -> tuple[str, dict, Optional[tuple[bytes, str]]]:
    """Turn any message into text for the agent. Returns (text, meta, image).

    For a voice note, meta["transcript"] is what she said ("" if nothing was heard).
    Raises LLMUnavailable if speech-to-text can't be reached.
    """
    if msg.type == "text":
        return msg.text or "", {}, None

    if msg.type == "interactive":
        meta = {"interactive_id": msg.interactive_id}
        value = tools.option_value(msg.interactive_id or "")
        title = msg.text or ""
        if value:
            return f"{title} [tapped option: {value}]".strip(), meta, None
        return title or msg.interactive_id or "", meta, None

    if msg.type in ("audio", "image") and msg.media_id:
        data, mime = await media.download_media(msg.media_id, settings)
        kind = "voice" if msg.type == "audio" else "photo"
        path = f"inbound/{user.id}/{msg.wa_message_id}{media.extension_for(mime)}"
        url = await media.upload_to_storage(path, data, mime, settings)
        meta = {"media_type": kind, "mime_type": mime, "bytes": len(data), "url": url}
        if msg.type == "image":
            caption = f" Caption: {msg.text}" if msg.text else ""
            return f"[user sent a photo]{caption}", meta, (data, mime)
        transcript = await stt.transcribe(data, mime, user.language, llm,
                                          settings.ffmpeg_binary)
        meta["transcript"] = transcript
        if not transcript:
            return "[voice note: nothing could be heard]", meta, None
        return f"[voice note] {transcript}", meta, None

    return f"[{msg.type} message without media]", {}, None


LABEL_OPEN = ("todo", "in_progress")


async def _photo_for_label(ctx: tools.ToolContext, url: Optional[str]) -> str:
    """If the label step is open in her roadmap, remember the photo and read it now.

    Returns text to add to her message (the start_label result), or "".
    """
    task = next((tk for tk in await ctx.store.list_tasks(ctx.user.id)
                 if tk["rule_id"] == tools.label_mod.LABEL_RULE_ID), None)
    if task is None or task["status"] not in LABEL_OPEN:
        return ""
    if url:  # so a later message can still make the label from this photo
        await ctx.store.update_task(ctx.user.id, task["rule_id"], None,
                                    {"label_photo_url": url})
    result = await tools.dispatch(ctx, "start_label", {})
    result.pop("attachments", None)
    return ("\n[start_label ran automatically on this photo: "
            f"{json.dumps(result, ensure_ascii=False, default=str)}]")


async def _deliver(store: Store, sender: WhatsAppSender, user: User,
                   result: AgentResult, settings: Settings, voice: bool = False) -> None:
    """Send the agent's reply and save what she saw (so the next turn has context).

    Order: text, then the voice note (if she spoke to us), then pictures, documents and
    long texts (label, listing), then buttons/lists, so the buttons stay at the bottom
    of the chat where she can tap them.
    """
    speech = asyncio.create_task(_voice_reply(result, user, settings)) if voice else None
    shown: list[str] = []
    if result.text:
        await sender.send_text(user.wa_id, result.text)
        shown.append(result.text)
    voice_sent = False
    if speech:
        ogg = await speech
        if ogg:
            try:
                await sender.send_audio(user.wa_id, ogg, "audio/ogg", "reply.ogg")
                voice_sent = True
            except Exception:
                log.exception("Could not send the voice reply (text was sent)")
    questions = [a for a in result.attachments if a["type"] in QUESTION_TYPES]
    for att in [a for a in result.attachments if a["type"] not in QUESTION_TYPES]:
        try:
            shown.append(await _send_content(sender, user, att))
        except Exception:
            log.exception("Could not send a %s attachment", att.get("type"))
    for att in questions:
        if att["type"] == "buttons":
            await sender.send_buttons(user.wa_id, att["body"], att["buttons"])
            titles = [title for _, title in att["buttons"]]
        else:
            await sender.send_list(user.wa_id, att["body"], att["button_text"], att["rows"])
            titles = [r["title"] for r in att["rows"]]
        shown.append(f"{att['body']}\n[options: {' | '.join(titles)}]")
    await store.save_message(user.id, "assistant", "\n\n".join(shown),
                             {"steps": result.steps, "tools": result.tools_used,
                              "voice_reply": voice_sent})


QUESTION_TYPES = ("buttons", "list")


async def _send_content(sender: WhatsAppSender, user: User, att: dict) -> str:
    """Send an image / document / text attachment. Returns what to save in the chat log."""
    kind = att["type"]
    if kind == "image":
        await sender.send_image(user.wa_id, att["data"], att["mime"],
                                att.get("caption", ""), att["filename"])
    elif kind == "document":
        await sender.send_document(user.wa_id, att["data"], att["filename"], att["mime"],
                                   att.get("caption", ""))
    elif kind == "text":
        await sender.send_text(user.wa_id, att["body"])
        return att["body"]
    else:
        raise ValueError(f"unknown attachment type {kind}")
    return f"[sent {kind}: {att['filename']}]"


def spoken_text(result: AgentResult) -> str:
    """What the voice note says: the reply, then any question with its options.
    (Pictures, documents and long texts like a listing aren't read out.)"""
    parts = [result.text] if result.text else []
    for att in result.attachments:
        if att["type"] == "buttons":
            titles = [title for _, title in att["buttons"]]
        elif att["type"] == "list":
            titles = [r["title"] for r in att["rows"]]
        else:
            continue
        parts.append(att["body"])
        parts.append(", ".join(titles))
    return "\n".join(parts)


async def _voice_reply(result: AgentResult, user: User, settings: Settings) -> Optional[bytes]:
    """Voice note bytes, or None. A voice failure never stops the text reply."""
    text = spoken_text(result)
    if not text.strip():
        return None
    try:
        return await tts.synthesize(text, user.language or "en", settings)
    except Exception as e:
        log.warning("Voice reply skipped: %s", e)
        return None


async def _send_text(store: Store, sender: WhatsAppSender, user: User, text: str) -> None:
    await sender.send_text(user.wa_id, text)
    await store.save_message(user.id, "assistant", text)
