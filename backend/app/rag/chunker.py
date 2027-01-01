"""Split text into ~1,000-character chunks with 150 characters of overlap (plan §6.8).

Chunks end at paragraph boundaries where possible. A paragraph that is too long is split
at sentence ends, then at spaces. Each chunk starts with the last ~150 characters of the
previous chunk, so a fact that crosses a boundary is still found.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from app.rag.extract import Paragraph

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150

_SENTENCE_END = re.compile(r"(?<=[.!?।;])\s+")


@dataclass
class Chunk:
    text: str
    page: Optional[int]


def _pack(units: list[str], limit: int, sep: str) -> list[str]:
    out: list[str] = []
    cur = ""
    for u in units:
        if cur and len(cur) + len(sep) + len(u) > limit:
            out.append(cur)
            cur = u
        else:
            cur = f"{cur}{sep}{u}" if cur else u
    if cur:
        out.append(cur)
    return out


def _split_long(text: str, limit: int) -> list[str]:
    """Pieces of at most `limit` characters: by sentence, then by word, then hard cuts."""
    if len(text) <= limit:
        return [text]
    words: list[str] = []
    for sentence in _SENTENCE_END.split(text):
        if len(sentence) <= limit:
            words.append(sentence)
            continue
        for w in sentence.split(" "):
            words.extend(w[i:i + limit] for i in range(0, len(w), limit))
    # Pack sentences first; a sentence longer than `limit` was already split into words.
    return _pack(words, limit, " ")


def _tail(text: str, overlap: int) -> str:
    """The last ~`overlap` characters, starting at a word."""
    if overlap <= 0 or len(text) <= overlap:
        return text if overlap > 0 else ""
    tail = text[-overlap:]
    space = tail.find(" ")
    return tail[space + 1:] if 0 <= space < len(tail) - 1 else tail


def chunk(paragraphs: list[Paragraph], size: int = CHUNK_SIZE,
          overlap: int = CHUNK_OVERLAP) -> list[Chunk]:
    if overlap >= size // 2:
        raise ValueError("overlap must be less than half the chunk size")
    sep = "\n\n"
    # Any piece fits in a chunk together with the overlap from the previous chunk.
    piece_limit = size - overlap - len(sep)
    pieces = [(page, piece) for page, text in paragraphs if text.strip()
              for piece in _split_long(text.strip(), piece_limit)]

    chunks: list[Chunk] = []
    cur: list[str] = []
    cur_page: Optional[int] = None
    has_new = False  # does `cur` have more than the overlap?

    def cur_len() -> int:
        return sum(map(len, cur)) + len(sep) * max(0, len(cur) - 1)

    for page, piece in pieces:
        if has_new and cur_len() + len(sep) + len(piece) > size:
            text = sep.join(cur)
            chunks.append(Chunk(text, cur_page))
            cur = [t] if (t := _tail(text, overlap)) else []
            has_new = False
        if not has_new:
            cur_page = page
        cur.append(piece)
        has_new = True
    if has_new:
        chunks.append(Chunk(sep.join(cur), cur_page))
    return chunks
