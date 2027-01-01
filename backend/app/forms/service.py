"""Datasheets for government forms (plan §6.10, Phase 7).

For a roadmap step with a form (Udyam, FSSAI Basic), `render` makes a PDF that lists each
portal field with the value from her profile (or what she will need) and a short tip,
plus the documents to keep ready and a 4–6 step walkthrough. She fills in and submits
the form herself (hard rule 8).

The fields, steps and links live in `app/rules/forms.yaml` (hard rule 4). ID numbers are
never filled in (hard rule 6): `private` fields say "type it yourself on the portal", and
a last scrub masks anything that looks like an Aadhaar or PAN number.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional, Union

from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.content import label as label_mod
from app.i18n.strings import t
from app.rules import engine
from app.rules.engine import RulesError, Text, load_yaml_list

FORMS_PATH = Path(__file__).parent.parent / "rules" / "forms.yaml"
TEMPLATES_DIR = Path(__file__).parent / "templates"

PAGE_W, PAGE_H = 595, 842   # A4 in points
MARGIN = 36
MAX_PAGES = 10

_AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")
_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)


class FormError(RuntimeError):
    pass


# ---------------------------------------------------------------- the YAML model

class FormField(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    label: Text
    from_: Union[str, list[str], None] = Field(None, alias="from")
    map: dict[str, Text] = Field(default_factory=dict)
    has: Optional[str] = None
    format: Optional[str] = Field(None, pattern=r"^rupees$")
    fixed: Optional[Text] = None
    private: bool = False
    need: Optional[Text] = None
    tip: Optional[Text] = None

    @field_validator("from_")
    @classmethod
    def _known_fields(cls, v: Union[str, list[str], None]) -> Union[str, list[str], None]:
        for name in ([v] if isinstance(v, str) else v or []):
            if name not in engine.KNOWN_FIELDS:
                raise ValueError(f"unknown profile field '{name}'")
        return v

    @model_validator(mode="after")
    def _one_source(self) -> "FormField":
        sources = [self.from_ is not None, self.fixed is not None, self.private]
        if sum(sources) > 1:
            raise ValueError("use only one of from / fixed / private")
        if self.private and self.need:
            raise ValueError("a private field can't have `need` (it's never filled in)")
        if not any(sources) and not self.need:
            raise ValueError("a field with no value needs `need` (what she will need)")
        if (self.map or self.has or self.format) and self.from_ is None:
            raise ValueError("map / has / format only work with `from`")
        return self

    @property
    def sources(self) -> list[str]:
        return [self.from_] if isinstance(self.from_, str) else list(self.from_ or [])


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str
    title: Text
    portal_url: str = Field(pattern=r"^https://")
    source_url: str = Field(pattern=r"^https://")
    source_title: str
    source_ids: list[str] = Field(default_factory=list)
    verified: bool
    checked_on: Optional[date] = None
    steps: list[Text] = Field(min_length=4, max_length=6)
    fields: list[FormField] = Field(min_length=1)


def load_forms(path: Optional[Path] = None) -> list[Form]:
    """Read and check forms.yaml. Every rule_id must be a roadmap rule. Raises RulesError."""
    path = path or FORMS_PATH
    forms = load_yaml_list(path, Form, what="form", key="rule_id")
    rule_ids = {r.id for r in engine.get_rules()}
    if unknown := [f.rule_id for f in forms if f.rule_id not in rule_ids]:
        raise RulesError(f"{path}: forms for unknown rules {unknown}")
    return forms


@lru_cache
def get_forms() -> tuple[Form, ...]:
    return tuple(load_forms())


def get_form(rule_id: str) -> Optional[Form]:
    return next((f for f in get_forms() if f.rule_id == rule_id), None)


# ---------------------------------------------------------------- filling it in

def rupees(n: Any) -> str:
    """1200000 → '₹12,00,000' (Indian digit grouping)."""
    n = int(round(float(n)))
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}", head[::-1]))[::-1]
        s = f"{head},{tail}"
    return f"{'-' if n < 0 else ''}₹{s}"


def scrub(text: Optional[str]) -> Optional[str]:
    """Mask anything that looks like an Aadhaar or PAN number (hard rule 6)."""
    if not text:
        return text
    text = _AADHAAR_RE.sub("XXXX XXXX XXXX", text)
    return _PAN_RE.sub("XXXXXXXXXX", text)


def _value(field: FormField, facts: dict, lang: str) -> Optional[str]:
    if field.private:
        return None
    if field.fixed:
        return field.fixed.get(lang)
    values = []
    for name in field.sources:
        v = facts.get(name)
        if field.has is not None:
            v = "true" if isinstance(v, list) and field.has in v else "false"
        if v is None or v == "" or v == []:
            continue
        if field.map:
            key = str(v).lower() if isinstance(v, bool) else str(v)
            if key not in field.map:
                continue
            v = field.map[key].get(lang)
        elif field.format == "rupees":
            v = rupees(v)
        elif isinstance(v, list):
            v = ", ".join(map(str, v))
        values.append(str(v))
    return ", ".join(values) or None


@dataclass
class Row:
    label: str
    value: Optional[str]
    need: Optional[str]
    private: bool
    tip: Optional[str]


def _both(text: Text, lang: Optional[str]) -> str:
    """English (as the portal shows it) plus her language."""
    en = text.get("en")
    local = text.get(lang) if lang in ("kn", "hi") else None
    return f"{en} / {local}" if local and local != en else en


def rows_for(form: Form, profile: dict, language: Optional[str]) -> list[Row]:
    lang = language or "en"
    facts = engine.facts_for(profile)
    rows = []
    for f in form.fields:
        value = scrub(_value(f, facts, lang))
        rows.append(Row(label=_both(f.label, language), value=value,
                        need=None if value else (f.need.get(lang) if f.need else None),
                        private=f.private, tip=f.tip.get(lang) if f.tip else None))
    return rows


def docs_for(form: Form, language: Optional[str]) -> list[str]:
    rule = engine.get_rule(form.rule_id)
    return [t(f"doc_{d}", language) for d in (rule.docs_needed if rule else [])]


def steps_for(form: Form, language: Optional[str]) -> list[str]:
    return [s.get(language) for s in form.steps]


def steps_text(form: Form, language: Optional[str]) -> str:
    """The WhatsApp message sent with the PDF: numbered steps and the portal link."""
    lines = [f"*{t('datasheet_steps_heading', language, title=form.title.get(language))}*"]
    lines += [f"{i}. {s}" for i, s in enumerate(steps_for(form, language), 1)]
    lines += ["", f"🔗 {form.portal_url}", t("datasheet_you_submit", language)]
    if not form.verified:
        lines.append(t("datasheet_unverified", language))
    return "\n".join(lines)


# ---------------------------------------------------------------- rendering

@dataclass
class RenderedDatasheet:
    pdf: bytes
    html: str
    pages: int


def context(form: Form, profile: dict, language: Optional[str],
            today: Optional[date] = None) -> dict:
    lang = language or "en"

    def caption(key: str, **kw: str) -> str:
        en = t(key, "en", **kw)
        return f"{en} / {t(key, lang, **kw)}" if lang in ("kn", "hi") else en

    return {
        "title": _both(form.title, language),
        "heading": caption("datasheet_heading"),
        "intro": t("datasheet_intro", lang),
        "rows": rows_for(form, profile, language),
        "docs": docs_for(form, language),
        "steps": steps_for(form, language),
        "portal_url": form.portal_url,
        "private_text": t("datasheet_private", lang),
        "you_need": t("datasheet_you_need", lang),
        "col_field": caption("datasheet_col_field"),
        "col_value": caption("datasheet_col_value"),
        "col_tip": caption("datasheet_col_tip"),
        "docs_heading": caption("datasheet_docs_heading"),
        "steps_heading": caption("datasheet_steps_only"),
        "you_submit": t("datasheet_you_submit", lang),
        "unverified": None if form.verified else t("datasheet_unverified", lang),
        "source": t("datasheet_source", lang, title=form.source_title,
                    url=form.source_url),
        "made_on": t("datasheet_made_on", lang,
                     date=(today or date.today()).strftime("%d %b %Y")),
    }


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES_DIR),
                      autoescape=select_autoescape(["html"]))
    env.filters["s"] = label_mod.script_spans
    return env


def render_html(form: Form, profile: dict, language: Optional[str],
                today: Optional[date] = None) -> str:
    html = _env().get_template("datasheet.html").render(
        **context(form, profile, language, today))
    return scrub(html)


def html_to_pdf(html: str) -> tuple[bytes, int]:
    """A4 pages; the content flows on to as many pages as it needs."""
    import pymupdf

    css = (TEMPLATES_DIR / "datasheet.css").read_text(encoding="utf-8")
    archive = pymupdf.Archive(str(label_mod.FONTS_DIR))
    story = pymupdf.Story(html, user_css=css, archive=archive)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    where = pymupdf.Rect(MARGIN, MARGIN, PAGE_W - MARGIN, PAGE_H - MARGIN)
    pages, more = 0, 1
    while more:
        pages += 1
        if pages > MAX_PAGES:
            raise FormError("the datasheet is too long")
        device = writer.begin_page(pymupdf.Rect(0, 0, PAGE_W, PAGE_H))
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
    writer.close()
    with pymupdf.open(stream=buf.getvalue(), filetype="pdf") as doc:
        doc.subset_fonts()
        return doc.tobytes(garbage=3, deflate=True), pages


def render(form: Form, profile: dict, language: Optional[str] = None,
           today: Optional[date] = None) -> RenderedDatasheet:
    html = render_html(form, profile, language, today)
    pdf, pages = html_to_pdf(html)
    return RenderedDatasheet(pdf=pdf, html=html, pages=pages)


def filename(form: Form) -> str:
    return f"{form.rule_id.replace('_', '-')}-datasheet.pdf"
