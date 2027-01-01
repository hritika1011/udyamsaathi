"""Pretend to be WhatsApp: send a fake message to the local bot and print its replies.

Needs the server running with DRY_RUN=true:
    cd backend && uvicorn app.main:app --reload --port 8000

Examples (run from the repo root or backend/):
    python backend/scripts/simulate.py --text "hi"
    python backend/scripts/simulate.py --button-id lang_kn
    python backend/scripts/simulate.py --text "hello"
    python backend/scripts/simulate.py --audio backend/tests/fixtures/media/sample_hi.ogg
    python backend/scripts/simulate.py --image backend/tests/fixtures/media/tiny.png
    python backend/scripts/simulate.py --text language        # change language
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import mimetypes
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # make `app` importable

from app.config import get_settings  # noqa: E402

FAKE_NUMBER = "910000000001"  # obviously fake test number


def build_payload(wa_id: str, message: dict, name: str = "Test User") -> dict:
    """Wrap one message the same way the WhatsApp Cloud API does."""
    message = {"from": wa_id, "id": f"wamid.SIM{uuid.uuid4().hex}",
               "timestamp": str(int(time.time())), **message}
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "0",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": "15550000000",
                                 "phone_number_id": "000000000000000"},
                    "contacts": [{"profile": {"name": name}, "wa_id": wa_id}],
                    "messages": [message],
                },
            }],
        }],
    }


def local_media_id(path_str: str) -> tuple[str, str]:
    base = get_settings().local_media_path
    path = Path(path_str).resolve()
    if not path.is_file():
        sys.exit(f"File not found: {path_str}")
    if not path.is_relative_to(base):
        sys.exit(f"Media files must be inside LOCAL_MEDIA_DIR ({base}). Copy the file there.")
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return f"local:{path.relative_to(base)}", mime


class SimulateError(Exception):
    pass


def post_and_wait(url: str, wa_id: str, msg: dict, wait: float,
                  quiet_seconds: float | None = None) -> list[dict]:
    """Send one fake message to the bot and return the outbox rows it produced.

    Stops once no new reply has arrived for `quiet_seconds`. A voice note gets a quick
    "🎤 transcript" first, then the AI reply and the voice reply take a few seconds more,
    so it waits longer before deciding the bot is done.
    """
    if quiet_seconds is None:
        quiet_seconds = 12.0 if msg.get("type") in ("audio", "image") else 1.5
    body = json.dumps(build_payload(wa_id, msg)).encode()
    headers = {"Content-Type": "application/json"}
    secret = get_settings().wa_app_secret
    if secret:
        sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        headers["X-Hub-Signature-256"] = f"sha256={sig}"

    with httpx.Client(base_url=url, timeout=30) as client:
        try:
            before = client.get("/dev/outbox", params={"wa_id": wa_id})
        except httpx.ConnectError:
            raise SimulateError(f"Can't reach {url}. Is the server running?")
        if before.status_code == 404:
            raise SimulateError("The server isn't in DRY_RUN mode, so there's no outbox to read.")
        last_id = max((r["id"] for r in before.json()), default=0)

        resp = client.post("/webhook", content=body, headers=headers)
        if resp.status_code != 200:
            raise SimulateError(f"webhook returned {resp.status_code}: {resp.text}")

        # Replies are produced in the background; poll until they stop arriving.
        deadline = time.time() + wait
        seen: list[dict] = []
        quiet_since = None
        while time.time() < deadline:
            rows = client.get("/dev/outbox",
                              params={"wa_id": wa_id, "after_id": last_id}).json()
            if rows:
                seen.extend(rows)
                last_id = rows[-1]["id"]
                quiet_since = time.time()
            elif quiet_since and time.time() - quiet_since > quiet_seconds:
                break
            time.sleep(0.3)
    return seen


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--text")
    g.add_argument("--button-id", help="simulate tapping a reply button, e.g. lang_kn")
    g.add_argument("--list-id", help="simulate choosing a row in a list message")
    g.add_argument("--audio", help="path to an audio file inside LOCAL_MEDIA_DIR")
    g.add_argument("--image", help="path to an image file inside LOCAL_MEDIA_DIR")
    p.add_argument("--title", default="", help="button/list title to send with --button-id/--list-id")
    p.add_argument("--caption", help="caption for --image")
    p.add_argument("--from", dest="wa_id", default=FAKE_NUMBER)
    p.add_argument("--url", default="http://localhost:8000")
    p.add_argument("--wait", type=float, default=30.0, help="seconds to wait for replies")
    args = p.parse_args()

    if args.text is not None:
        msg = {"type": "text", "text": {"body": args.text}}
    elif args.button_id:
        msg = {"type": "interactive", "interactive": {
            "type": "button_reply", "button_reply": {"id": args.button_id, "title": args.title}}}
    elif args.list_id:
        msg = {"type": "interactive", "interactive": {
            "type": "list_reply", "list_reply": {"id": args.list_id, "title": args.title}}}
    elif args.audio:
        media_id, mime = local_media_id(args.audio)
        msg = {"type": "audio", "audio": {"id": media_id, "mime_type": mime, "voice": True}}
    else:
        media_id, mime = local_media_id(args.image)
        image = {"id": media_id, "mime_type": mime}
        if args.caption:
            image["caption"] = args.caption
        msg = {"type": "image", "image": image}

    try:
        seen = post_and_wait(args.url, args.wa_id, msg, args.wait)
    except SimulateError as e:
        sys.exit(str(e))

    if not seen:
        print("← (no reply yet; check the server log)")
    for row in seen:
        print(f"← outbox #{row['id']}:")
        print(json.dumps(row["payload"], ensure_ascii=False, indent=2))
        saved = saved_media_path(row["payload"])
        if saved:
            print(f"   (file saved to {saved}; open it in a browser or VLC to listen/view)")


def saved_media_path(payload: dict) -> str | None:
    """DRY_RUN copy of an outbound voice note/image/document, if the server saved one."""
    content = payload.get(payload.get("type", ""), {})
    if isinstance(content, dict):
        return content.get("_dry_run_media", {}).get("saved_to")
    return None


if __name__ == "__main__":
    main()
