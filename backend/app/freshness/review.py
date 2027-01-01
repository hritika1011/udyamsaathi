"""Team review of source changes: python -m app.freshness.review  (from backend/)

  --list                                  open changes and sources that need review
  --source ID --ok --by "<name>"          mark a source reviewed: review_status back to
                                          'ok' and its open changes closed

If a change affects a roadmap step, update the rule in app/rules/requirements.yaml first
(conditions, summary, docs, checked_on), then mark the source reviewed.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Optional

from app.config import get_settings
from app.db import Store, create_store
from app.log import setup_logging


async def list_open(store: Store) -> int:
    sources = await store.list_sources()
    flagged = [s for s in sources if s["review_status"] != "ok"]
    changes = await store.list_source_changes()
    if not flagged and not changes:
        print("Nothing to review. 🎉")
        return 0
    if flagged:
        print("Sources that need review (the bot warns users about these):")
        for s in flagged:
            changed = s["last_changed_at"].date().isoformat() if s["last_changed_at"] else "-"
            print(f"  {s['id']:<28} changed {changed}  {s['url']}")
        print()
    print(f"Open changes ({len(changes)}):")
    for c in changes:
        print(f"\n  #{c['id']} {c['kind']} · {c['source_id']} · "
              f"{c['created_at'].date().isoformat()}")
        if c["new_url"]:
            print(f"    link: {c['new_url']}")
        if c["affected_rule_ids"]:
            print(f"    affected roadmap steps: {', '.join(c['affected_rule_ids'])}")
        for line in (c["summary"] or "").splitlines()[:6]:
            print(f"    {line}")
    print('\nMark one reviewed: python -m app.freshness.review --source <id> --ok '
          '--by "<your name>"')
    return 0


async def mark_ok(store: Store, source_id: str, reviewed_by: str) -> int:
    known = {s["id"] for s in await store.list_sources()}
    if source_id not in known:
        print(f"Unknown source '{source_id}' (not checked yet). Known: {sorted(known)}")
        return 2
    await store.set_review_status(source_id, "ok")
    closed = await store.mark_changes_reviewed(source_id, reviewed_by)
    print(f"{source_id}: marked ok by {reviewed_by}; {closed} open changes closed.")
    return 0


async def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Review changes to official sources")
    parser.add_argument("--list", action="store_true", help="show open changes")
    parser.add_argument("--source", metavar="ID", help="the source to mark reviewed")
    parser.add_argument("--ok", action="store_true", help="the change was checked")
    parser.add_argument("--by", metavar="NAME", help="who checked it")
    args = parser.parse_args(argv)
    if not args.list and not (args.source and args.ok):
        parser.print_help()
        return 2
    if args.source and args.ok and not (args.by or "").strip():
        print('Say who checked it: --by "<your name>"')
        return 2

    setup_logging()
    settings = get_settings()
    store = create_store(settings.database_url, settings.knowledge_local_path)
    await store.open()
    try:
        if args.source and args.ok:
            return await mark_ok(store, args.source, args.by.strip())
        return await list_open(store)
    finally:
        await store.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
