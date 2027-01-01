"""Team alerts on Telegram (free): a bot posts into the team's chat.

Set TEAM_ALERT_TELEGRAM_BOT_TOKEN (from @BotFather) and TEAM_ALERT_CHAT_ID. Without them
the alert is only logged, so the watcher still works.
"""

from __future__ import annotations

from typing import Optional

import httpx

from app.config import Settings
from app.log import get_logger

log = get_logger(__name__)

TELEGRAM_API = "https://api.telegram.org"
MAX_CHARS = 4000  # Telegram's limit is 4096


def configured(settings: Settings) -> bool:
    return bool(settings.team_alert_telegram_bot_token and settings.team_alert_chat_id)


async def send_team_alert(text: str, settings: Settings,
                          client: Optional[httpx.AsyncClient] = None) -> bool:
    """Send the alert. Returns True if Telegram accepted it. Never raises."""
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS - 20] + "\n…(cut)"
    if not configured(settings):
        log.warning("Team alert (Telegram not set up, so only logged):\n%s", text)
        return False
    url = f"{TELEGRAM_API}/bot{settings.team_alert_telegram_bot_token}/sendMessage"
    payload = {"chat_id": settings.team_alert_chat_id, "text": text,
               "disable_web_page_preview": True}
    try:
        if client is not None:
            resp = await client.post(url, json=payload)
        else:
            async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as c:
                resp = await c.post(url, json=payload)
    except httpx.HTTPError as e:
        log.error("Team alert failed: %r", e)  # never log the URL: it has the bot token
        return False
    if resp.status_code != 200:
        log.error("Team alert failed: Telegram HTTP %s %s", resp.status_code, resp.text[:200])
        return False
    return True
