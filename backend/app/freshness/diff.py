"""What changed between two versions of a source (plan §6.13 step 2).

Python's difflib finds the changed lines. Only those (with one line of context) go to
the LLM for a short plain-English note. A huge diff gets "Large update" instead.
"""

from __future__ import annotations

import difflib
from typing import Any

from app.log import get_logger

log = get_logger(__name__)

CONTEXT_LINES = 1
MAX_DIFF_CHARS = 6000  # more than this = "large update", not summarised
FALLBACK_LINES = 5

_PROMPT = (
    "You compare two versions of an official Indian government web page or document. "
    "Below is a diff: lines starting with '-' were removed, '+' were added, and lines "
    "starting with a space are unchanged context.\n"
    "Write 3 to 5 short lines in plain English saying what changed. Quote the important "
    "changed words exactly, in double quotes. Describe only what is in the diff: don't "
    "guess what it means legally and don't add anything else.")


def changed_lines(old: str, new: str) -> list[str]:
    """The diff without its headers: '-removed', '+added', ' context' lines."""
    return [line for line in difflib.unified_diff(old.splitlines(), new.splitlines(),
                                                   lineterm="", n=CONTEXT_LINES)
            if not line.startswith(("---", "+++", "@@"))]


def _counts(lines: list[str]) -> tuple[int, int]:
    return (sum(line.startswith("+") for line in lines),
            sum(line.startswith("-") for line in lines))


def _fallback(lines: list[str]) -> str:
    added, removed = _counts(lines)
    shown = [line[:200] for line in lines if line.startswith(("+", "-"))][:FALLBACK_LINES]
    return (f"{added} lines added, {removed} removed. First changes:\n" + "\n".join(shown))


async def summarize(old: str, new: str, llm: Any = None) -> str:
    """A 3–5 line "what changed" note. Works without an LLM (lists the first changes)."""
    lines = changed_lines(old, new)
    if not lines:
        return "No text changes."
    added, removed = _counts(lines)
    diff_text = "\n".join(lines)
    if len(diff_text) > MAX_DIFF_CHARS:
        return (f"Large update: {added} lines added and {removed} removed. Please read "
                "the new version on the official site.")
    if llm is None:
        return _fallback(lines)
    try:
        resp = await llm.generate(_PROMPT, [{"role": "user", "content": diff_text}], [])
        note = resp.text.strip()
    except Exception as e:  # no LLM key, or it's busy: the plain list is still useful
        log.warning("Couldn't summarise the change: %s", e)
        return _fallback(lines)
    return note or _fallback(lines)
