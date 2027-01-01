"""Turn a downloaded PDF or HTML page into clean text paragraphs.

A paragraph is (page, text); page is the PDF page number (1-based), or None for HTML.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from html.parser import HTMLParser
from typing import Optional

Paragraph = tuple[Optional[int], str]

_SPACES = re.compile(r"\s+")


def clean(text: str) -> str:
    """Unicode NFKC + one space between words."""
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", text)).strip()


# Parts of a page that change without the content changing (plan §6.13): "Last updated
# on 01-01-2026", visitor counters, and lines that are only a date, time or weekday.
_DATE = (r"(?:\d{1,4}[./-]\d{1,2}[./-]\d{1,4}"
         r"|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9},?\s+\d{4}"
         r"|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})")
_TIME = r"\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp]\.?[Mm]\.?|hrs|IST)?"
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_VOLATILE_PHRASES = [
    re.compile(r"(?:page\s+)?last\s+(?:updated|modified|reviewed)(?:\s+on)?\s*[:\-]?\s*"
               + _DATE + r"(?:\s*,?\s*" + _TIME + r")?", re.IGNORECASE),
    re.compile(r"(?:total\s+)?(?:visitors?|hits?|visitor\s+count)(?:\s+(?:no\.?|count))?"
               r"\s*[:\-]\s*[\d,]+", re.IGNORECASE),
]
_DATE_ONLY_LINE = re.compile(
    rf"^(?:{_WEEKDAY}|{_DATE}|{_TIME}|[\s,|·\-])+$", re.IGNORECASE)


def _stable(text: str) -> str:
    """Drop the parts of a line that change on every visit."""
    for pattern in _VOLATILE_PHRASES:
        text = pattern.sub(" ", text)
    text = clean(text)
    return "" if _DATE_ONLY_LINE.match(text) else text


def normalize(paragraphs: list[Paragraph]) -> str:
    """The text used for the fingerprint: a redesign that keeps the words keeps the hash,
    and so does a new "last updated" date or visitor count."""
    lines = (_stable(text) for _, text in paragraphs)
    return "\n".join(line for line in lines if line)


def fingerprint(paragraphs: list[Paragraph]) -> str:
    """The hash of the words: line breaks and spacing don't count (a page that only
    re-wraps its text keeps its fingerprint)."""
    words = " ".join(normalize(paragraphs).split())
    return hashlib.sha256(words.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- PDF

def pdf_paragraphs(data: bytes) -> list[Paragraph]:
    import pymupdf

    out: list[Paragraph] = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for page_no, page in enumerate(doc, 1):
            # Text blocks are roughly paragraphs. block = (x0, y0, x1, y1, text, no, type)
            for block in page.get_text("blocks", sort=True):
                if block[6] == 0 and (text := clean(block[4])):
                    out.append((page_no, text))
    return out


# ---------------------------------------------------------------- HTML

# Not "form": ASP.NET pages (Udyam, PMJDY) wrap the whole page in one <form>.
_SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "header", "footer",
              "select", "option", "button", "iframe", "template", "head"}
_BLOCK_TAGS = {"p", "div", "li", "ul", "ol", "br", "tr", "table", "section", "article",
               "main", "aside", "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd", "td", "th",
               "blockquote", "pre", "hr", "title"}


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.parts: list[str] = []
        self.description = ""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "meta":
            a = dict(attrs)
            if (a.get("name") or "").lower() == "description" and a.get("content"):
                self.description = a["content"]
            return
        if tag in _SKIP_TAGS:
            self.skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip_depth:
            self.parts.append(data)


def html_paragraphs(data: bytes | str) -> list[Paragraph]:
    html = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
    parser = _TextParser()
    parser.feed(html)
    parser.close()
    lines = [clean(line) for line in "".join(parser.parts).split("\n")]
    if parser.description:
        lines.insert(0, clean(parser.description))
    out: list[Paragraph] = []
    seen: set[str] = set()
    for line in lines:
        # Menus and footers repeat the same short lines: keep each line once.
        if len(line) < 3 or line in seen:
            continue
        seen.add(line)
        out.append((None, line))
    return out


def paragraphs(data: bytes, kind: str) -> list[Paragraph]:
    return pdf_paragraphs(data) if kind == "pdf" else html_paragraphs(data)
