"""POST /cron/reminders: run the daily reminders (called by .github/workflows/reminders.yml).

Needs the header `X-Cron-Secret: <CRON_SECRET>`. Wrong or missing secret → 401; if
CRON_SECRET isn't set on the server (or is a placeholder like "change-me"), every call
is refused.
"""

from __future__ import annotations

import secrets
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request

from app.config import get_settings
from app.log import get_logger
from app.reminders import service

log = get_logger(__name__)

router = APIRouter()

# Placeholders that must never work as a real secret.
PLACEHOLDERS = {"", "change-me", "changeme"}


@router.post("/cron/reminders")
async def cron_reminders(request: Request,
                         x_cron_secret: Optional[str] = Header(default=None)):
    s = get_settings()
    if s.cron_secret.strip().lower() in PLACEHOLDERS:
        log.warning("POST /cron/reminders refused: CRON_SECRET is not set (or a placeholder)")
        raise HTTPException(status_code=401, detail="unauthorized")
    if not (x_cron_secret
            and secrets.compare_digest(x_cron_secret.encode(), s.cron_secret.encode())):
        raise HTTPException(status_code=401, detail="unauthorized")
    return await service.run(request.app.state.store, request.app.state.sender, s)
