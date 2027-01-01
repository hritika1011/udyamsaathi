"""Send messages through the WhatsApp Cloud API.

With DRY_RUN=true nothing is sent: each message is printed and saved to the outbox
(see `scripts/simulate.py`, which reads it back).

WhatsApp's size limits are enforced here so a long AI reply can never make a send fail.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path
from typing import Optional, Sequence

import httpx

from app.config import Settings
from app.db import Store
from app.log import get_logger

log = get_logger(__name__)

# WhatsApp Cloud API limits
TEXT_MAX = 4096
INTERACTIVE_BODY_MAX = 1024
HEADER_MAX = 60
FOOTER_MAX = 60
CAPTION_MAX = 1024
MAX_BUTTONS = 3
BUTTON_TITLE_MAX = 20
BUTTON_ID_MAX = 256
LIST_MAX_ROWS = 10
LIST_BUTTON_MAX = 20
LIST_SECTION_TITLE_MAX = 24
ROW_TITLE_MAX = 24
ROW_DESCRIPTION_MAX = 72
ROW_ID_MAX = 200


class WhatsAppError(RuntimeError):
    pass


def clip(text: Optional[str], limit: int) -> str:
    """Shorten text to `limit` characters, ending with '…' if it was cut."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _unique_ids(ids: Sequence[str], limit: int) -> list[str]:
    seen: set[str] = set()
    out = []
    for i, raw in enumerate(ids):
        base = clip(raw or f"opt_{i}", limit)
        candidate, n = base, 2
        while candidate in seen:
            suffix = f"_{n}"
            candidate = base[: limit - len(suffix)] + suffix
            n += 1
        seen.add(candidate)
        out.append(candidate)
    return out


def build_buttons_payload(
    to: str, body: str, buttons: Sequence[tuple[str, str]],
    header: Optional[str] = None, footer: Optional[str] = None,
) -> dict:
    """`buttons` is a list of (id, title). Extra buttons beyond 3 are dropped."""
    if not buttons:
        raise ValueError("send_buttons needs at least one button")
    if len(buttons) > MAX_BUTTONS:
        log.warning("Dropping %d extra buttons (WhatsApp allows %d)",
                    len(buttons) - MAX_BUTTONS, MAX_BUTTONS)
        buttons = buttons[:MAX_BUTTONS]
    ids = _unique_ids([b[0] for b in buttons], BUTTON_ID_MAX)
    interactive: dict = {
        "type": "button",
        "body": {"text": clip(body, INTERACTIVE_BODY_MAX) or "…"},
        "action": {"buttons": [
            {"type": "reply", "reply": {"id": bid, "title": clip(title, BUTTON_TITLE_MAX) or "…"}}
            for bid, (_, title) in zip(ids, buttons)
        ]},
    }
    if header:
        interactive["header"] = {"type": "text", "text": clip(header, HEADER_MAX)}
    if footer:
        interactive["footer"] = {"text": clip(footer, FOOTER_MAX)}
    return _envelope(to, "interactive", interactive)


def build_list_payload(
    to: str, body: str, button_text: str, rows: Sequence[dict],
    section_title: Optional[str] = None,
    header: Optional[str] = None, footer: Optional[str] = None,
) -> dict:
    """`rows` are dicts with `id`, `title` and optional `description`. Max 10 rows."""
    if not rows:
        raise ValueError("send_list needs at least one row")
    if len(rows) > LIST_MAX_ROWS:
        log.warning("Dropping %d extra list rows (WhatsApp allows %d)",
                    len(rows) - LIST_MAX_ROWS, LIST_MAX_ROWS)
        rows = rows[:LIST_MAX_ROWS]
    ids = _unique_ids([r.get("id", "") for r in rows], ROW_ID_MAX)
    built_rows = []
    for rid, row in zip(ids, rows):
        r = {"id": rid, "title": clip(row.get("title"), ROW_TITLE_MAX) or "…"}
        if row.get("description"):
            r["description"] = clip(row["description"], ROW_DESCRIPTION_MAX)
        built_rows.append(r)
    section: dict = {"rows": built_rows}
    if section_title:
        section["title"] = clip(section_title, LIST_SECTION_TITLE_MAX)
    interactive: dict = {
        "type": "list",
        "body": {"text": clip(body, INTERACTIVE_BODY_MAX) or "…"},
        "action": {"button": clip(button_text, LIST_BUTTON_MAX) or "…", "sections": [section]},
    }
    if header:
        interactive["header"] = {"type": "text", "text": clip(header, HEADER_MAX)}
    if footer:
        interactive["footer"] = {"text": clip(footer, FOOTER_MAX)}
    return _envelope(to, "interactive", interactive)


def build_text_payload(to: str, body: str) -> dict:
    return _envelope(to, "text", {"preview_url": False, "body": clip(body, TEXT_MAX) or "…"})


TEMPLATE_PARAM_MAX = 900  # keep well under WhatsApp's limit for the whole template body


def template_param(text: str) -> str:
    """WhatsApp rejects template parameters with new lines, tabs or 4+ spaces in a row."""
    return clip(re.sub(r"\s+", " ", text or ""), TEMPLATE_PARAM_MAX) or "…"


def build_template_payload(to: str, name: str, language: str, params: Sequence[str]) -> dict:
    """An approved message template (needed outside the 24-hour window). `params` fill
    the body's {{1}}, {{2}}, …"""
    template: dict = {"name": name, "language": {"code": language}}
    if params:
        template["components"] = [{"type": "body", "parameters": [
            {"type": "text", "text": template_param(p)} for p in params]}]
    return _envelope(to, "template", template)


def _envelope(to: str, msg_type: str, content: dict) -> dict:
    return {"messaging_product": "whatsapp", "recipient_type": "individual",
            "to": to, "type": msg_type, msg_type: content}


class WhatsAppSender:
    def __init__(self, settings: Settings, store: Store) -> None:
        self.s = settings
        self.store = store

    # ---------- public API ----------
    async def send_text(self, to: str, body: str) -> dict:
        return await self._send(build_text_payload(to, body))

    async def send_template(self, to: str, name: str, language: str,
                            params: Sequence[str] = ()) -> dict:
        return await self._send(build_template_payload(to, name, language, params))

    async def send_buttons(self, to: str, body: str, buttons: Sequence[tuple[str, str]],
                           header: Optional[str] = None, footer: Optional[str] = None) -> dict:
        return await self._send(build_buttons_payload(to, body, buttons, header, footer))

    async def send_list(self, to: str, body: str, button_text: str, rows: Sequence[dict],
                        section_title: Optional[str] = None, header: Optional[str] = None,
                        footer: Optional[str] = None) -> dict:
        return await self._send(
            build_list_payload(to, body, button_text, rows, section_title, header, footer))

    async def send_image(self, to: str, data: bytes, mime: str = "image/png",
                         caption: Optional[str] = None, filename: str = "image.png") -> dict:
        media = await self._media(data, mime, filename)
        content: dict = {**media}
        if caption:
            content["caption"] = clip(caption, CAPTION_MAX)
        return await self._send(_envelope(to, "image", content))

    async def send_document(self, to: str, data: bytes, filename: str,
                            mime: str = "application/pdf",
                            caption: Optional[str] = None) -> dict:
        media = await self._media(data, mime, filename)
        content: dict = {**media, "filename": filename}
        if caption:
            content["caption"] = clip(caption, CAPTION_MAX)
        return await self._send(_envelope(to, "document", content))

    async def send_audio(self, to: str, data: bytes, mime: str = "audio/ogg",
                         filename: str = "reply.ogg") -> dict:
        """For a voice note, `data` must be OGG with the Opus codec."""
        media = await self._media(data, mime, filename)
        return await self._send(_envelope(to, "audio", media))

    async def upload_media(self, data: bytes, mime: str, filename: str) -> str:
        """Upload bytes to WhatsApp and return the media id."""
        url = f"{self.s.graph_base}/{self.s.wa_phone_number_id}/media"
        async with httpx.AsyncClient(timeout=self.s.http_timeout_seconds) as client:
            resp = await client.post(
                url, headers=self._auth(),
                data={"messaging_product": "whatsapp", "type": mime},
                files={"file": (filename, data, mime)},
            )
        if resp.status_code >= 400:
            raise WhatsAppError(f"Media upload failed ({resp.status_code}): {resp.text[:300]}")
        return resp.json()["id"]

    # ---------- internals ----------
    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self.s.wa_access_token}"}

    async def _media(self, data: bytes, mime: str, filename: str) -> dict:
        if self.s.dry_run:
            # Save a copy so a developer can open what would have been sent.
            digest = hashlib.sha256(data).hexdigest()[:12]
            info: dict = {"bytes": len(data), "mime": mime, "filename": filename}
            try:
                folder = self.s.dry_run_media_path
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"{digest}{Path(filename).suffix}"
                path.write_bytes(data)
                info["saved_to"] = str(path)
            except OSError as e:
                log.warning("[DRY_RUN] could not save media copy: %s", e)
            return {"id": f"dryrun:{digest}", "_dry_run_media": info}
        return {"id": await self.upload_media(data, mime, filename)}

    async def _send(self, payload: dict) -> dict:
        to = payload["to"]
        if self.s.dry_run:
            outbox_id = await self.store.add_outbox(to, payload)
            log.info("[DRY_RUN] outbox #%s → %s: %s", outbox_id, to, _summary(payload))
            return {"dry_run": True, "outbox_id": outbox_id}

        url = f"{self.s.graph_base}/{self.s.wa_phone_number_id}/messages"
        for attempt in (1, 2):
            async with httpx.AsyncClient(timeout=self.s.http_timeout_seconds) as client:
                resp = await client.post(url, headers=self._auth(), json=payload)
            if resp.status_code < 400:
                return resp.json()
            if attempt == 1 and (resp.status_code == 429 or resp.status_code >= 500):
                log.warning("WhatsApp send got %s, retrying once", resp.status_code)
                await asyncio.sleep(1)
                continue
            break
        raise WhatsAppError(f"Send failed ({resp.status_code}): {resp.text[:300]}")


def _summary(payload: dict) -> str:
    t = payload["type"]
    c = payload[t]
    if t == "text":
        return f"text: {c['body'][:80]!r}"
    if t == "interactive":
        if c["type"] == "button":
            titles = [b["reply"]["title"] for b in c["action"]["buttons"]]
            return f"buttons {titles}: {c['body']['text'][:60]!r}"
        rows = [r["title"] for s in c["action"]["sections"] for r in s["rows"]]
        return f"list {rows}: {c['body']['text'][:60]!r}"
    if t == "template":
        params = [p["text"] for comp in c.get("components", []) for p in comp["parameters"]]
        return f"template {c['name']} ({c['language']['code']}): {params}"
    return f"{t} ({c.get('_dry_run_media', {}).get('bytes', '?')} bytes)"
