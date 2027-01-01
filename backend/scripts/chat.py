"""Chat with the local bot in your terminal, as if you were on WhatsApp.

Needs the server running with DRY_RUN=true (in another terminal):
    cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000

Then:
    cd backend && .venv/bin/python scripts/chat.py
    cd backend && .venv/bin/python scripts/chat.py --save transcript.md   # keep a transcript

While chatting:
    type a message   → sent as a text message
    1, 2, 3 …        → tap that button / list option from the bot's last message
    /photo <path>    → send a photo (file must be inside LOCAL_MEDIA_DIR)
    /voice <path>    → send a voice note (file must be inside LOCAL_MEDIA_DIR)
    /state           → show what the bot has saved about you (language, profile)
    /new             → start over as a brand-new user (new fake phone number)
    /quit            → exit
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

import httpx

from simulate import (FAKE_NUMBER, SimulateError, local_media_id, post_and_wait,
                      saved_media_path)


class Chat:
    def __init__(self, url: str, wa_id: str, wait: float, save: str | None) -> None:
        self.url, self.wa_id, self.wait = url, wa_id, wait
        self.options: list[tuple[str, str, str]] = []  # (kind, id, title)
        self.save = Path(save) if save else None
        if self.save:
            self.save.write_text("# UdyamSaathi test transcript\n\n", encoding="utf-8")

    def log(self, who: str, text: str) -> None:
        if self.save:
            with self.save.open("a", encoding="utf-8") as f:
                f.write(f"**{who}:** {text}\n\n")

    def send(self, msg: dict, shown: str) -> None:
        self.log("User", shown)
        try:
            rows = post_and_wait(self.url, self.wa_id, msg, self.wait)
        except SimulateError as e:
            print(f"!! {e}")
            return
        if not rows:
            print("   (no reply within the wait time; check the server terminal)")
        for row in rows:
            self.show(row["payload"])

    def show(self, payload: dict) -> None:
        kind = payload.get("type")
        if kind == "text":
            body = payload["text"]["body"]
            print(f"\n🤖 {body}")
            self.log("Bot", body.replace("\n", "  \n"))
            return
        if kind == "interactive":
            inter = payload["interactive"]
            body = inter["body"]["text"]
            self.options = []
            if inter["type"] == "button":
                for b in inter["action"]["buttons"]:
                    self.options.append(("button_reply", b["reply"]["id"], b["reply"]["title"]))
            else:
                for section in inter["action"]["sections"]:
                    for r in section["rows"]:
                        title = r["title"] + (f" — {r['description']}" if r.get("description")
                                              else "")
                        self.options.append(("list_reply", r["id"], title))
            print(f"\n🤖 {body}")
            if inter["type"] == "list":
                print(f"   [list button: {inter['action']['button']}]")
            for i, (_, oid, title) in enumerate(self.options, 1):
                print(f"   {i}) {title}    ({oid})")
            self.log("Bot", body.replace("\n", "  \n") + "  \n"
                     + " · ".join(f"[{t}]" for _, _, t in self.options))
            return
        saved = saved_media_path(payload)
        if kind == "audio":
            size = payload["audio"].get("_dry_run_media", {}).get("bytes", "?")
            print(f"\n🤖 🔊 [voice note, {size} bytes]" + (f" → {saved}" if saved else ""))
            self.log("Bot", "🔊 [voice note]")
            return
        if kind in ("image", "document"):
            content = payload[kind]
            name = (content.get("filename")
                    or content.get("_dry_run_media", {}).get("filename") or kind)
            caption = f" {content['caption']}" if content.get("caption") else ""
            print(f"\n🤖 📎 [{kind}: {name}]{caption}" + (f"\n   → {saved}" if saved else ""))
            self.log("Bot", f"📎 [{kind}: {name}]{caption}")
            return
        print(f"\n🤖 [{kind} message]" + (f" → {saved}" if saved else f" {payload}"))
        self.log("Bot", f"[{kind} message]")

    def tap(self, n: int) -> None:
        if not 1 <= n <= len(self.options):
            print("   No such option. Type a message instead, or pick a shown number.")
            return
        kind, oid, title = self.options[n - 1]
        title = title.split(" — ")[0]
        self.send({"type": "interactive", "interactive": {
            "type": kind, kind: {"id": oid, "title": title}}}, f"[tapped] {title}")

    def state(self) -> None:
        try:
            r = httpx.get(f"{self.url}/dev/state", params={"wa_id": self.wa_id}, timeout=10)
            print(r.json())
        except httpx.HTTPError as e:
            print(f"!! {e}")

    def media(self, kind: str, path: str) -> None:
        try:
            media_id, mime = local_media_id(path)
        except SystemExit as e:  # local_media_id exits with a message on bad paths
            print(f"!! {e}")
            return
        if kind == "photo":
            msg = {"type": "image", "image": {"id": media_id, "mime_type": mime}}
        else:
            msg = {"type": "audio", "audio": {"id": media_id, "mime_type": mime, "voice": True}}
        self.send(msg, f"[{kind}: {Path(path).name}]")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--url", default="http://localhost:8000")
    p.add_argument("--from", dest="wa_id", default=FAKE_NUMBER,
                   help="fake phone number to chat as (default %(default)s)")
    p.add_argument("--wait", type=float, default=45.0, help="max seconds to wait for a reply")
    p.add_argument("--save", help="write the conversation to this Markdown file")
    args = p.parse_args()

    chat = Chat(args.url, args.wa_id, args.wait, args.save)
    print(f"Chatting as {chat.wa_id}. Type /quit to stop, or see --help for commands.")
    while True:
        try:
            line = input("\n🙋 ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line == "/quit":
            break
        if line == "/state":
            chat.state()
        elif line == "/new":
            chat.wa_id = "91000" + "".join(random.choice("0123456789") for _ in range(7))
            chat.options = []
            print(f"   Now chatting as new user {chat.wa_id}")
        elif line.startswith("/photo "):
            chat.media("photo", line[7:].strip())
        elif line.startswith("/voice "):
            chat.media("voice", line[7:].strip())
        elif line.isdigit() and chat.options:
            chat.tap(int(line))
        else:
            chat.send({"type": "text", "text": {"body": line}}, line)
    if chat.save:
        print(f"Transcript saved to {chat.save}")


if __name__ == "__main__":
    sys.exit(main())
