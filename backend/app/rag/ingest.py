"""Build the knowledge base: python -m app.rag.ingest  (from backend/)

For each document in knowledge/sources.yaml:
  download (skipped if already in knowledge/raw/, unless --refresh) → extract text →
  fingerprint (sha256 of the normalised text) → if the text is new: split into chunks,
  embed, and save as the source's new active version. Unchanged text only updates
  `last_checked_at`, so running it again adds nothing.

Options:
  --only ID [ID ...]   just these sources
  --refresh            download again even if a copy is in knowledge/raw/
  --reembed            embed everything again, even unchanged text (new embedding model)
  --list               show the sources and what's stored, then stop

Without DATABASE_URL, the result is kept in KNOWLEDGE_LOCAL_FILE, which the server loads.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from app.config import get_settings
from app.db import Store, create_store
from app.log import get_logger, setup_logging
from app.rag import chunker, extract
from app.rag.embed import Embedder, EmbedderError, create_embedder
from app.rag.sources import Source, get_sources

log = get_logger(__name__)

RAW_DIR = Path(__file__).resolve().parents[2] / "knowledge" / "raw"
# A generic name, no personal details (plan §6.13).
USER_AGENT = "Mozilla/5.0 (compatible; UdyamSaathiBot/0.1; knowledge-base ingest)"
MIN_TEXT_CHARS = 300  # less than this = the page probably needs JavaScript
SECONDS_BETWEEN_REQUESTS = 2.0  # per website, to be polite


class IngestError(Exception):
    pass


class BlockedByRobots(IngestError):
    """The site's robots.txt asks bots not to download this page."""


@dataclass
class Outcome:
    source_id: str
    status: str  # new | updated | unchanged | failed
    chunks: int = 0
    detail: str = ""


class Downloader:
    """Downloads with a pause between requests to the same website.

    `robots=True`: obey each site's robots.txt (a missing or unreadable robots.txt
    allows everything).
    """

    def __init__(self, raw_dir: Path, refresh: bool = False, timeout: float = 30.0,
                 delay: float = SECONDS_BETWEEN_REQUESTS, robots: bool = False) -> None:
        self.raw_dir = raw_dir
        self.refresh = refresh
        self.delay = delay
        self.robots = robots
        self.client = httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                        headers={"User-Agent": USER_AGENT})
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser] = {}

    async def close(self) -> None:
        await self.client.aclose()

    def path(self, source: Source) -> Path:
        return self.raw_dir / f"{source.id}.{source.type}"

    def forget(self, source: Source) -> None:
        """Delete the saved copy (e.g. an error page), so the next run downloads again."""
        self.path(source).unlink(missing_ok=True)

    async def _polite_get(self, url: str) -> httpx.Response:
        host = urlparse(url).hostname or ""
        wait = self._last.get(host, 0) + self.delay - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            return await self.client.get(url)
        finally:
            self._last[host] = time.monotonic()

    async def allowed(self, url: str) -> bool:
        """Does the site's robots.txt let us download this URL?"""
        parts = urlparse(url)
        site = f"{parts.scheme}://{parts.netloc}"
        if site not in self._robots:
            parser = RobotFileParser()
            lines: list[str] = []
            try:
                resp = await self._polite_get(site + "/robots.txt")
                # Some sites answer with their HTML home page: that's not a robots.txt.
                if resp.status_code == 200 and "<html" not in resp.text[:500].lower():
                    lines = resp.text.splitlines()
            except httpx.HTTPError as e:
                log.info("No robots.txt for %s (%r): allowed", site, e)
            parser.parse(lines)
            self._robots[site] = parser
        return self._robots[site].can_fetch(USER_AGENT, url)

    async def get(self, source: Source) -> bytes:
        path = self.path(source)
        if path.exists() and not self.refresh:
            return path.read_bytes()
        if self.robots and not await self.allowed(source.url):
            raise BlockedByRobots("the site's robots.txt asks bots not to download this page")
        try:
            resp = await self._polite_get(source.url)
        except httpx.HTTPError as e:
            raise IngestError(f"download failed: {e!r}") from e
        if resp.status_code != 200:
            raise IngestError(f"download failed: HTTP {resp.status_code}")
        data = resp.content
        if source.type == "pdf" and not data.startswith(b"%PDF"):
            raise IngestError("expected a PDF but got something else (maybe an error page)")
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return data


def read_text(source: Source, data: bytes) -> list[extract.Paragraph]:
    """The paragraphs of a download. Raises IngestError if there's no usable text."""
    try:
        paragraphs = extract.paragraphs(data, source.type)
    except Exception as e:  # a broken PDF or page must not stop the other sources
        raise IngestError(f"can't read the file: {e!r}") from e
    text = extract.normalize(paragraphs)
    if len(text) < MIN_TEXT_CHARS:
        raise IngestError(f"no text found ({len(text)} characters; the page may need "
                          "JavaScript). Find a direct PDF or plain page link.")
    return paragraphs


async def ingest_source(source: Source, data: bytes, store: Store,
                        embedder: Embedder, reembed: bool = False) -> Outcome:
    """`reembed`: embed and save again even if the text is unchanged (new model)."""
    try:
        paragraphs = read_text(source, data)
    except IngestError as e:
        return Outcome(source.id, "failed", detail=str(e))
    return await ingest_paragraphs(source, paragraphs, store, embedder, reembed)


async def ingest_paragraphs(source: Source, paragraphs: list[extract.Paragraph],
                            store: Store, embedder: Embedder,
                            reembed: bool = False) -> Outcome:
    text = extract.normalize(paragraphs)
    sha = extract.fingerprint(paragraphs)
    await store.upsert_source(source.id, source.title, source.url, source.kind)
    active = await store.active_version(source.id)
    if active and active["sha256"] == sha and not reembed:
        await store.touch_source(source.id)
        return Outcome(source.id, "unchanged")

    chunks = chunker.chunk(paragraphs)
    try:
        vectors = await embedder.embed([c.text for c in chunks], "document")
    except EmbedderError as e:
        return Outcome(source.id, "failed", detail=str(e))
    await store.save_version(source.id, sha, text, [
        {"chunk_index": i, "content": c.text, "page": c.page, "embedding": v}
        for i, (c, v) in enumerate(zip(chunks, vectors))])
    detail = ""
    if active:  # the text (or the model) changed: cached answers may be wrong now
        removed = await store.delete_cached_answers([source.id])
        what = "embedded again" if active["sha256"] == sha else "replaced the old version"
        detail = f"{what}; {removed} cached answers removed"
    return Outcome(source.id, "updated" if active else "new", len(chunks), detail)


async def run(sources: list[Source], store: Store, embedder: Embedder,
              downloader: Downloader, reembed: bool = False) -> list[Outcome]:
    outcomes = []
    for source in sources:
        if source.kind != "document":
            continue  # watch pages are checked by the freshness watcher (Phase 5b)
        try:
            data = await downloader.get(source)
        except IngestError as e:
            outcome = Outcome(source.id, "failed", detail=str(e))
        else:
            outcome = await ingest_source(source, data, store, embedder, reembed)
            if outcome.status == "failed":
                downloader.forget(source)
        log.info("%s: %s %s", outcome.source_id, outcome.status, outcome.detail)
        outcomes.append(outcome)
    return outcomes


def _print_report(outcomes: list[Outcome], stats: dict) -> None:
    print()
    for o in outcomes:
        chunks = f"{o.chunks} chunks" if o.chunks else ""
        print(f"  {o.status:<10} {o.source_id:<26} {chunks:<11} {o.detail}")
    print(f"\nKnowledge base: {stats['sources']} sources, {stats['chunks']} chunks.")


async def _list(store: Store) -> None:
    stored = {s["id"]: s for s in await store.list_sources()}
    for src in get_sources():
        row = stored.get(src.id)
        checked = row["last_checked_at"].date().isoformat() if row and row["last_checked_at"] else "-"
        status = row["review_status"] if row else "not ingested"
        print(f"  {src.id:<26} {src.type:<5} checked {checked:<11} {status}")
    stats = await store.knowledge_stats()
    print(f"\nKnowledge base: {stats['sources']} sources, {stats['chunks']} chunks.")


async def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build the knowledge base from sources.yaml")
    parser.add_argument("--only", nargs="+", metavar="ID", help="just these source ids")
    parser.add_argument("--refresh", action="store_true", help="download again")
    parser.add_argument("--reembed", action="store_true",
                        help="embed everything again (after changing GEMINI_EMBED_MODEL)")
    parser.add_argument("--list", action="store_true", help="show sources and stop")
    args = parser.parse_args(argv)

    setup_logging()
    settings = get_settings()
    sources = list(get_sources())
    if args.only:
        unknown = sorted(set(args.only) - {s.id for s in sources})
        if unknown:
            print(f"Unknown source ids: {unknown}")
            return 2
        sources = [s for s in sources if s.id in args.only]

    store = create_store(settings.database_url, settings.knowledge_local_path)
    await store.open()
    try:
        if args.list:
            await _list(store)
            return 0
        embedder = create_embedder(settings)
        if embedder is None:
            print("Set GEMINI_API_KEY and GEMINI_EMBED_MODEL in .env first.")
            return 2
        downloader = Downloader(RAW_DIR, refresh=args.refresh,
                                timeout=settings.http_timeout_seconds, robots=True)
        try:
            outcomes = await run(sources, store, embedder, downloader, args.reembed)
        finally:
            await downloader.close()
        _print_report(outcomes, await store.knowledge_stats())
        if not settings.database_url:
            print(f"Saved to {settings.knowledge_local_path} (no DATABASE_URL).")
        failed = [o for o in outcomes if o.status == "failed"]
        return 1 if outcomes and len(failed) == len(outcomes) else 0
    finally:
        await store.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
