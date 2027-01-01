"""WhatsApp webhook endpoints.

GET  /webhook  — Meta calls this once to verify the URL.
POST /webhook  — Meta sends every incoming message here. We reply 200 straight away and
                 do the real work in the background, so Meta doesn't time out and resend.
"""

from __future__ import annotations

import hashlib
import hmac
import json

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from app.config import get_settings
from app.log import get_logger
from app.pipeline import handle_inbound
from app.whatsapp.parser import parse_webhook

log = get_logger(__name__)
router = APIRouter()


def verify_signature(body: bytes, header: str | None, app_secret: str) -> bool:
    """Check Meta's X-Hub-Signature-256 header (HMAC-SHA256 of the raw body)."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


@router.get("/webhook")
async def verify_webhook(
    hub_mode: str = Query("", alias="hub.mode"),
    hub_verify_token: str = Query("", alias="hub.verify_token"),
    hub_challenge: str = Query("", alias="hub.challenge"),
):
    s = get_settings()
    if hub_mode == "subscribe" and s.wa_verify_token and hmac.compare_digest(
        hub_verify_token, s.wa_verify_token
    ):
        log.info("Webhook verified by Meta")
        return PlainTextResponse(hub_challenge)
    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/webhook")
async def receive_webhook(request: Request, background: BackgroundTasks):
    s = get_settings()
    body = await request.body()

    if s.wa_app_secret:
        if not verify_signature(body, request.headers.get("X-Hub-Signature-256"),
                                s.wa_app_secret):
            log.warning("Rejected webhook with a bad signature")
            raise HTTPException(status_code=403, detail="Bad signature")
    elif not s.dry_run:
        # In real mode we must be able to prove messages come from Meta.
        log.error("WA_APP_SECRET is not set; refusing webhook (set it, or use DRY_RUN=true)")
        raise HTTPException(status_code=403, detail="Server not configured")

    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError:
        log.warning("Webhook body was not JSON")
        return {"ok": True}

    _log_failed_replies(payload)
    messages = parse_webhook(payload)
    state = request.app.state
    for msg in messages:
        background.add_task(handle_inbound, msg, state.store, state.sender, s, state.llm,
                            getattr(state, "embedder", None))
    return {"ok": True, "messages": len(messages)}


def _log_failed_replies(payload: dict) -> None:
    """Meta can accept a reply and still not deliver it; it only says so here."""
    try:
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                for status in (change.get("value") or {}).get("statuses") or []:
                    if status.get("status") == "failed":
                        for e in status.get("errors") or [{}]:
                            log.error("WhatsApp did not deliver a reply to %s: %s (code %s)",
                                      status.get("recipient_id"),
                                      (e.get("error_data") or {}).get("details") or e.get("title"),
                                      e.get("code"))
    except (AttributeError, TypeError):
        log.warning("Could not read a delivery report")
