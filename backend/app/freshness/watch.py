"""The freshness watcher: python -m app.freshness.watch  (from backend/; plan §6.13)

Checks every official source in knowledge/sources.yaml:
- A document: download → extract → fingerprint (whitespace and "last updated" dates
  don't count).
  - Same text: only `last_checked_at` is updated.
  - New text: it becomes the active version (the old one is superseded), is re-embedded,
    the source is marked `needs_review`, a "what changed" note is written, the roadmap
    steps that cite it are listed, cached answers that used it are deleted, and the team
    gets an alert.
  - Download fails 3 times (or there's no text): an `unreachable` change and an alert;
    the current version stays in use. A temporary outage is not a change.
- A watch page ("what's new" / circulars list): its links are saved. Links that are new
  since the last check and match a topic (labelling, registration, licence, amendment,
  scheme, ...) become `new_document` changes and the team is alerted. Nothing is added to
  the knowledge base automatically; the team adds new documents to sources.yaml. The
  first check of a page only saves its links (otherwise every old link would be "new").

Polite: obeys robots.txt, waits 2 seconds between requests to a site, generic User-Agent.

Options:
  --daily                    only sources with `check: daily`
  --only ID [ID ...]         only these sources
  --simulate-change ID       demo: pretend this source's text changed (adds a clearly
                             marked paragraph) and run the whole change flow
After a change, the team runs `python -m app.freshness.review` (see review.py).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urldefrag, urljoin, urlparse

from app.agent.llm import create_llm
from app.config import Settings, get_settings
from app.db import Store, create_store
from app.freshness import alerts, diff
from app.log import get_logger, setup_logging
from app.rag import extract, ingest
from app.rag.embed import Embedder, create_embedder
from app.rag.sources import Source, get_sources, is_official
from app.rules import engine

log = get_logger(__name__)

RETRIES = 3
RETRY_SECONDS = 20.0
# A link on a watch page is interesting if its title or address has one of these words.
TOPIC_KEYWORDS = (
    "label", "registration", "licence", "license", "licensing", "threshold", "amendment",
    "amended", "notification", "notified", "scheme", "circular", "advisory", "regulation",
    "rules", "packaged", "gazette", "udyam", "msme", "fssai", "gst", "mudra", "pmegp",
    "loan", "women",
)
DEMO_PARAGRAPH = (
    "DEMO ONLY – simulated change: this paragraph was added by the UdyamSaathi team to "
    "show how the app notices a change in an official source. It is not part of the "
    "official text.")

REVIEW_HINT = ('After checking (and updating app/rules/requirements.yaml if needed):\n'
               'python -m app.freshness.review --source {id} --ok --by "<your name>"')


@dataclass
class WatchOutcome:
    source_id: str
    # unchanged | changed | new | baseline | new_links | links_changed | unreachable | failed
    status: str
    detail: str = ""
    change_ids: list[int] = field(default_factory=list)


def affected_rules(source_id: str) -> list[str]:
    """Roadmap steps (rules), schemes and form datasheets whose `source_ids` include
    this source. Schemes show as "scheme:<id>", datasheets as "form:<rule_id>"."""
    from app.forms import service as forms
    from app.rules import schemes

    out = [r.id for r in engine.get_rules() if source_id in r.source_ids]
    out += [f"scheme:{s.id}" for s in schemes.get_schemes() if source_id in s.source_ids]
    out += [f"form:{f.rule_id}" for f in forms.get_forms() if source_id in f.source_ids]
    return out


# ---------------------------------------------------------------- watch-page links

class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: Optional[str] = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "a":
            a = dict(attrs)
            self._href = a.get("href")
            self._text = [a.get("title") or ""]

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, extract.clean(" ".join(self._text))))
            self._href = None


def page_links(html: bytes | str, base_url: str) -> dict[str, str]:
    """{absolute url: title} for links to official sites (.gov.in, .nic.in, ...)."""
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    parser = _LinkParser()
    parser.feed(html)
    parser.close()
    out: dict[str, str] = {}
    for href, title in parser.links:
        href = (href or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = urldefrag(urljoin(base_url, href)).url
        if urlparse(url).scheme not in ("http", "https") or not is_official(url):
            continue
        if url == base_url:
            continue
        title = extract.normalize([(None, title)])  # drops dates like a live clock
        if url not in out or len(title) > len(out[url]):
            out[url] = title  # the same link may appear twice: keep the longer title
    return out


def matches_topic(url: str, title: str) -> bool:
    text = f"{title} {urlparse(url).path}".lower()
    return any(word in text for word in TOPIC_KEYWORDS)


def _links_text(links: dict[str, str]) -> str:
    return "\n".join(f"{url}\t{links[url]}" for url in sorted(links))


def _parse_links_text(text: str) -> dict[str, str]:
    out = {}
    for line in (text or "").splitlines():
        url, _, title = line.partition("\t")
        if url:
            out[url] = title
    return out


# ---------------------------------------------------------------- the watcher

class Watcher:
    def __init__(self, store: Store, settings: Settings, downloader: ingest.Downloader,
                 embedder: Optional[Embedder] = None, llm: Any = None,
                 retries: int = RETRIES, retry_delay: float = RETRY_SECONDS) -> None:
        self.store = store
        self.settings = settings
        self.downloader = downloader
        self.embedder = embedder
        self.llm = llm
        self.retries = retries
        self.retry_delay = retry_delay

    async def alert(self, text: str) -> bool:
        return await alerts.send_team_alert(text, self.settings)

    async def download(self, source: Source) -> bytes:
        """Download, trying up to `retries` times. Raises IngestError."""
        last: Optional[ingest.IngestError] = None
        for attempt in range(1, self.retries + 1):
            try:
                return await self.downloader.get(source)
            except ingest.BlockedByRobots:
                raise  # asking again won't help
            except ingest.IngestError as e:
                last = e
                log.warning("%s: attempt %d of %d failed: %s", source.id, attempt,
                            self.retries, e)
                if attempt < self.retries:
                    await asyncio.sleep(self.retry_delay)
        assert last is not None
        raise last

    async def check(self, source: Source) -> WatchOutcome:
        await self.store.upsert_source(source.id, source.title, source.url, source.kind)
        try:
            data = await self.download(source)
        except ingest.IngestError as e:
            return await self.unreachable(source, str(e))
        if source.kind == "watch_page":
            return await self.check_watch_page(source, data)
        try:
            paragraphs = ingest.read_text(source, data)
        except ingest.IngestError as e:  # e.g. an error page instead of the document
            return await self.unreachable(source, str(e))
        return await self.check_document(source, paragraphs)

    async def unreachable(self, source: Source, error: str) -> WatchOutcome:
        """Record it and alert the team once; the current version stays in use."""
        open_rows = [c for c in await self.store.list_source_changes(source.id)
                     if c["kind"] == "unreachable"]
        if open_rows:
            return WatchOutcome(source.id, "unreachable",
                                f"{error} (already reported in change #{open_rows[0]['id']})")
        change_id = await self.store.add_source_change(source.id, "unreachable", summary=error)
        await self.alert(
            f"⚠️ Can't check an official source: {source.title}\n{source.url}\n"
            f"Problem: {error}\n"
            "The bot keeps using the version it has. If the link moved, update "
            f"knowledge/sources.yaml.\n" + REVIEW_HINT.format(id=source.id))
        return WatchOutcome(source.id, "unreachable", error, [change_id])

    async def check_document(self, source: Source,
                             paragraphs: list[extract.Paragraph]) -> WatchOutcome:
        if self.embedder is None:
            return WatchOutcome(source.id, "failed", "no embedder (set GEMINI_EMBED_MODEL)")
        before = await self.store.active_version(source.id)
        old_text = await self.store.version_text(before["id"]) if before else None
        outcome = await ingest.ingest_paragraphs(source, paragraphs, self.store, self.embedder)
        if outcome.status == "failed":  # embedding failed: nothing was saved
            await self.alert(f"⚠️ {source.id}: the new text couldn't be embedded: "
                             f"{outcome.detail}. Run the watcher again later.")
            return WatchOutcome(source.id, "failed", outcome.detail)
        if outcome.status in ("unchanged", "new"):
            return WatchOutcome(source.id, outcome.status, outcome.detail)

        # The text changed (plan §6.13 step 2).
        after = await self.store.active_version(source.id)
        assert before is not None and after is not None
        new_text = await self.store.version_text(after["id"]) or ""
        summary = await diff.summarize(old_text or "", new_text, self.llm)
        await self.store.set_review_status(source.id, "needs_review")
        rules = affected_rules(source.id)
        change_id = await self.store.add_source_change(
            source.id, "changed", old_version_id=before["id"], new_version_id=after["id"],
            summary=summary, affected_rule_ids=rules)
        await self.alert(
            f"🔔 An official source changed: {source.title}\n{source.url}\n\n"
            f"What changed:\n{summary}\n\n"
            f"Affected roadmap steps: {', '.join(rules) or 'none'}\n"
            f"{outcome.chunks} new chunks; {outcome.detail}.\n"
            "Until it's reviewed, the bot tells users this rule was recently updated.\n"
            + REVIEW_HINT.format(id=source.id))
        return WatchOutcome(source.id, "changed", summary, [change_id])

    async def check_watch_page(self, source: Source, data: bytes) -> WatchOutcome:
        links = page_links(data, source.url)
        if not links:
            return await self.unreachable(
                source, "no links found on the page (it may need JavaScript)")
        text = _links_text(links)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        before = await self.store.active_version(source.id)
        if before and before["sha256"] == sha:
            await self.store.touch_source(source.id)
            return WatchOutcome(source.id, "unchanged", f"{len(links)} links")
        old_links = (_parse_links_text(await self.store.version_text(before["id"]) or "")
                     if before else None)
        await self.store.save_version(source.id, sha, text, [])  # links only, no chunks
        if old_links is None:
            return WatchOutcome(source.id, "baseline",
                                f"{len(links)} links saved; new ones are reported from the "
                                "next check")

        reported = {c["new_url"] for c in
                    await self.store.list_source_changes(source.id, open_only=False)}
        fresh = [(url, title) for url, title in links.items()
                 if url not in old_links and url not in reported and matches_topic(url, title)]
        ids = [await self.store.add_source_change(source.id, "new_document", new_url=url,
                                                  summary=title or None)
               for url, title in fresh]
        if not fresh:
            return WatchOutcome(source.id, "links_changed", "no new links on our topics")
        lines = "\n".join(f"• {title or '(no title)'}\n  {url}" for url, title in fresh)
        await self.alert(
            f"📄 New on {source.title}:\n{lines}\n\n"
            "If one of these is a new or amended rule for our users, add it to "
            "knowledge/sources.yaml (and update app/rules/requirements.yaml), then run "
            "python -m app.rag.ingest. Then close this with:\n"
            f'python -m app.freshness.review --source {source.id} --ok --by "<your name>"')
        return WatchOutcome(source.id, "new_links", f"{len(fresh)} new links", ids)

    async def simulate_change(self, source: Source) -> WatchOutcome:
        """Demo: run the change flow with the stored text plus a marked paragraph."""
        if source.kind != "document":
            return WatchOutcome(source.id, "failed", "only documents can be simulated")
        active = await self.store.active_version(source.id)
        text = await self.store.version_text(active["id"]) if active else None
        if not text:
            return WatchOutcome(source.id, "failed",
                                "no stored text yet: run python -m app.rag.ingest first")
        lines = [line for line in text.split("\n") if line != DEMO_PARAGRAPH]
        if len(lines) == len(text.split("\n")):  # not simulated yet: add the paragraph
            lines.insert(min(3, len(lines)), DEMO_PARAGRAPH)
        return await self.check_document(source, [(None, line) for line in lines])


# ---------------------------------------------------------------- CLI

def _print_report(outcomes: list[WatchOutcome]) -> None:
    print()
    for o in outcomes:
        first_line = o.detail.splitlines()[0] if o.detail else ""
        print(f"  {o.status:<13} {o.source_id:<28} {first_line[:90]}")
    changed = [o for o in outcomes if o.change_ids]
    if changed:
        print("\nOpen changes: python -m app.freshness.review --list")


async def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Check the official sources for changes")
    parser.add_argument("--daily", action="store_true", help="only sources with check: daily")
    parser.add_argument("--only", nargs="+", metavar="ID", help="only these source ids")
    parser.add_argument("--simulate-change", metavar="ID",
                        help="demo: pretend this source changed")
    args = parser.parse_args(argv)

    setup_logging()
    settings = get_settings()
    sources = list(get_sources())
    wanted = args.only or ([args.simulate_change] if args.simulate_change else None)
    if wanted:
        if unknown := sorted(set(wanted) - {s.id for s in sources}):
            print(f"Unknown source ids: {unknown}")
            return 2
        sources = [s for s in sources if s.id in wanted]
    if args.daily:
        sources = [s for s in sources if s.check == "daily"]
    if os.environ.get("CI") == "true" and not settings.database_url:
        print("DATABASE_URL is not set: in CI the results would be lost. Add it as a secret.")
        return 2

    embedder = create_embedder(settings)
    if embedder is None and any(s.kind == "document" for s in sources):
        print("Set GEMINI_API_KEY and GEMINI_EMBED_MODEL in .env first "
              "(changed documents are embedded again).")
        return 2
    if not alerts.configured(settings):
        print("Note: Telegram alerts are not set up, so alerts are only logged.")

    store = create_store(settings.database_url, settings.knowledge_local_path)
    await store.open()
    downloader = ingest.Downloader(ingest.RAW_DIR, refresh=True, robots=True,
                                   timeout=settings.http_timeout_seconds)
    watcher = Watcher(store, settings, downloader, embedder, create_llm(settings))
    try:
        if args.simulate_change:
            outcomes = [await watcher.simulate_change(sources[0])]
        else:
            outcomes = []
            for source in sources:
                outcome = await watcher.check(source)
                log.info("%s: %s %s", outcome.source_id, outcome.status,
                         outcome.detail.splitlines()[0] if outcome.detail else "")
                outcomes.append(outcome)
        _print_report(outcomes)
        if not settings.database_url and settings.knowledge_local_path:
            print(f"Saved to {settings.knowledge_local_path} (no DATABASE_URL). "
                  "Restart the server to use it.")
        return 1 if any(o.status == "failed" for o in outcomes) else 0
    finally:
        await downloader.close()
        await store.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
