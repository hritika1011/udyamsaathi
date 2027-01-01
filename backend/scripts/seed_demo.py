"""Get a WhatsApp number ready for the demo (plan Phase 10).

    cd backend && .venv/bin/python scripts/seed_demo.py --wa-id <number> [--language kn]
    cd backend && .venv/bin/python scripts/seed_demo.py --wa-id <number> --reset

- Default: that number becomes the made-up demo user "Demo Lakshmi, mango pickle,
  Mysuru" with her roadmap and some steps done (Udyam done, FSSAI started). Use it to
  show the roadmap, the journey page and reminders without answering all the questions.
- `--reset`: forget everything about that number (chat, answers, roadmap, documents,
  language) so the live demo can start from "hi". Her old journey link stops working.

`<number>` is the demo phone's WhatsApp number with the country code, digits only
(e.g. 91 and 10 digits). It is only written to the database, never to a file. Needs
DATABASE_URL (the same database the server uses).
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # make `app` importable

from app import demo  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import Store, create_store  # noqa: E402
from app.i18n.strings import LANGUAGES  # noqa: E402
from app.log import mask_phone  # noqa: E402
from app.roadmap import service as roadmap  # noqa: E402


async def run(store: Store, wa_id: str, language: str, reset: bool, web_base_url: str) -> str:
    """Do the work and return the report to print."""
    user = await store.get_or_create_user(wa_id)
    user = await store.reset_user(user.id)
    who = mask_phone(wa_id)
    if reset:
        return f"✓ {who} was reset. Send \"hi\" from that phone to start the demo."
    tasks = await demo.seed(store, user, language)
    p = roadmap.progress(tasks)
    return (f"✓ {who} is now the demo user ({language}): {p['done']} of {p['total']} steps "
            f"done.\n  Journey page: {roadmap.journey_link(web_base_url, user.journey_token)}")


async def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--wa-id", required=True,
                    help="the demo phone's WhatsApp number, country code + digits")
    ap.add_argument("--language", default="kn", choices=LANGUAGES)
    ap.add_argument("--reset", action="store_true", help="start that number from scratch")
    args = ap.parse_args(argv)

    wa_id = re.sub(r"[\s+-]", "", args.wa_id)
    if not re.fullmatch(r"\d{10,15}", wa_id):
        print("✗ --wa-id must be the number with the country code, digits only "
              "(e.g. 91 and 10 digits)")
        return 2
    s = get_settings()
    if not s.database_url:
        print("✗ DATABASE_URL is not set. Without a database, the server keeps users in "
              "memory, so this script can't reach them.\n  For a local try (DRY_RUN), use: "
              "curl -X POST \"http://localhost:8000/dev/demo_journey?language=kn\"")
        return 1
    store = create_store(s.database_url)
    await store.open()
    try:
        print(await run(store, wa_id, args.language, args.reset, s.web_base_url))
    finally:
        await store.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
