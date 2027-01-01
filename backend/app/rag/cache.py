"""Cache of answers to common knowledge questions (plan §6.8).

The key is a hash of (language, the normalised question, the steps in her roadmap), so
two people only share an answer if the rules engine gave them the same steps (hard rule
5: what applies to her is never taken from someone else's answer).

An answer is cached only when it is safe to reuse:
- her profile is complete and she has a roadmap,
- the turn used no tool except search_knowledge, with at least one result, and sent no
  buttons or lists,
- none of the sources it used is `needs_review` or stale.
Cached rows remember their source ids; they are deleted when one of those sources gets
new text.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Optional

from app.config import Settings
from app.db import Store

MIN_QUESTION_CHARS = 8
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def normalize_question(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return " ".join(_PUNCT.sub(" ", text).split())


def cache_key(language: Optional[str], text: str, rule_ids: list[str]) -> Optional[str]:
    """None if this message shouldn't use the cache (too short, a button tap, ...)."""
    if "[tapped option:" in text or not rule_ids:
        return None
    question = normalize_question(text)
    if len(question) < MIN_QUESTION_CHARS:
        return None
    raw = "|".join([language or "en", question, ",".join(sorted(rule_ids))])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def lookup(store: Store, settings: Settings, key: Optional[str]) -> Optional[str]:
    if not key or settings.answer_cache_days <= 0:
        return None
    return await store.get_cached_answer(key, settings.answer_cache_days)


def safe_sources(tools_used: list[str], results: list[dict],
                 attachments: list[dict]) -> Optional[list[str]]:
    """The source ids to remember, or None if this answer must not be cached."""
    if not tools_used or set(tools_used) != {"search_knowledge"} or attachments:
        return None
    if not results:
        return None
    if any(r.get("review_status") != "ok" or r.get("stale") for r in results):
        return None
    return sorted({r["source_id"] for r in results})


async def remember(store: Store, settings: Settings, key: Optional[str], answer: str,
                   source_ids: Optional[list[str]]) -> bool:
    if not key or not source_ids or not answer.strip() or settings.answer_cache_days <= 0:
        return False
    await store.save_cached_answer(key, answer, source_ids)
    return True
