"""Semantic search over the knowledge base (active source versions only).

Sources are mostly in English, so a Kannada or Hindi query is translated to English
first (one short LLM call). The agent is also asked to send English queries, so this is
usually skipped.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.config import Settings
from app.db import Store
from app.log import get_logger
from app.rag.embed import Embedder

log = get_logger(__name__)

DEFAULT_K = 4
_INDIC = re.compile(r"[ऀ-ॿಀ-೿]")  # Devanagari, Kannada
_TRANSLATE_PROMPT = (
    "Translate the user's question into short, plain English for a search engine. "
    "Keep names and acronyms (FSSAI, GST, Udyam, MUDRA...). Reply with the English "
    "question only.")


def needs_translation(query: str) -> bool:
    return bool(_INDIC.search(query))


async def to_english(query: str, llm: Any) -> str:
    if llm is None or not needs_translation(query):
        return query
    try:
        resp = await llm.generate(_TRANSLATE_PROMPT, [{"role": "user", "content": query}], [])
        return resp.text.strip() or query
    except Exception as e:  # search still works on the original text
        log.warning("Couldn't translate the search query: %s", e)
        return query


def is_stale(last_checked_at: Optional[datetime], stale_days: int,
             now: Optional[datetime] = None) -> bool:
    if last_checked_at is None:
        return True
    now = now or datetime.now(timezone.utc)
    return last_checked_at < now - timedelta(days=stale_days)


async def search(query: str, store: Store, embedder: Embedder, settings: Settings,
                 llm: Any = None, k: int = DEFAULT_K) -> dict:
    """{"query_used": str, "results": [...]}; each result has the source title, url,
    page, checked_on, review_status, stale flag and the text."""
    english = await to_english(query.strip(), llm)
    [vector] = await embedder.embed([english], "query")
    rows = await store.search_chunks(vector, k)
    results = []
    for r in rows:
        checked = r["last_checked_at"]
        results.append({
            "source_id": r["source_id"],
            "source_title": r["source_title"],
            "source_url": r["source_url"],
            "page": r["page"],
            "checked_on": checked.date().isoformat() if checked else None,
            "review_status": r["review_status"],
            "stale": is_stale(checked, settings.source_stale_days),
            "score": r["score"],
            "text": r["content"],
        })
    return {"query_used": english, "results": results}
