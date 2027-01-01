"""Product labels (plan §6.9): the label fields, the mandatory-field check, and rendering.

- Which fields a label MUST show comes from the `label:` block of the `create_label` rule
  in app/rules/requirements.yaml (hard rule 4), never from this code or the LLM.
- `render` fills templates/label.html (Jinja2) and turns it into a PDF with PyMuPDF's
  HTML engine (`Story`), then a 200-dpi PNG. Noto Sans fonts are bundled in fonts/.
  (The plan said WeasyPrint; it needs the pango system libraries, which PyMuPDF doesn't.
  PyMuPDF shapes Kannada and Devanagari correctly with HarfBuzz.)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.i18n.strings import t
from app.rules import engine

HERE = Path(__file__).parent
FONTS_DIR = HERE / "fonts"
TEMPLATES_DIR = HERE / "templates"
LABEL_RULE_ID = "create_label"

WIDTH_PT = 288          # 4 inches wide; the height grows with the content
MARGIN_PT = 10
PNG_DPI = 200
TEXT_MAX = 300
MAX_HEIGHT_PT = 2000   # about 70 cm: anything longer is a mistake

Unit = Literal["g", "kg", "ml", "l", "pieces"]


class LabelError(RuntimeError):
    pass


class LabelData(BaseModel):
    """Everything that can go on the label. All optional: a draft fills up over a chat."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    product_name: Optional[str] = Field(None, max_length=80)
    product_name_local: Optional[str] = Field(None, max_length=80)
    ingredients: Optional[list[str]] = None
    net_quantity: Optional[float] = Field(None, gt=0)
    net_quantity_unit: Optional[Unit] = None
    mrp_rs: Optional[float] = Field(None, gt=0)
    mfg_or_pack_date: Optional[str] = Field(None, max_length=40)
    best_before: Optional[str] = Field(None, max_length=60)
    manufacturer_name_address: Optional[str] = Field(None, max_length=TEXT_MAX)
    fssai_license_no: Optional[str] = Field(None, max_length=40)
    veg_nonveg: Optional[Literal["veg", "nonveg"]] = None
    customer_care_contact: Optional[str] = Field(None, max_length=120)
    allergen_info: Optional[str] = Field(None, max_length=TEXT_MAX)
    nutrition_info: Optional[str] = Field(None, max_length=TEXT_MAX)
    storage_instructions: Optional[str] = Field(None, max_length=TEXT_MAX)

    @field_validator("ingredients", mode="before")
    @classmethod
    def _split_ingredients(cls, v: Any) -> Any:
        if isinstance(v, str):  # "mango, oil, salt" → ["mango", "oil", "salt"]
            v = re.split(r"[,;\n]+", v)
        if isinstance(v, list):
            v = [str(x).strip() for x in v if str(x).strip()]
            return v or None
        return v

    @field_validator("net_quantity_unit", mode="before")
    @classmethod
    def _unit(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip().lower().rstrip(".")
            return {"gm": "g", "gms": "g", "grams": "g", "gram": "g", "kgs": "kg",
                    "litre": "l", "liter": "l", "ltr": "l", "pcs": "pieces",
                    "piece": "pieces", "nos": "pieces"}.get(v, v)
        return v

    @field_validator("veg_nonveg", mode="before")
    @classmethod
    def _veg(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip().lower().replace("-", "").replace(" ", "")
            return {"vegetarian": "veg", "nonvegetarian": "nonveg"}.get(v, v)
        return v


# Shown to the LLM so it asks the right questions. No legal facts here (hard rule 4).
FIELD_GUIDE = {
    "product_name": "the product's name in English, e.g. 'Mango Pickle'",
    "product_name_local": "optional: the name in her language, e.g. 'ಮಾವಿನಕಾಯಿ ಉಪ್ಪಿನಕಾಯಿ'",
    "ingredients": "list, biggest amount first, e.g. ['raw mango', 'mustard oil', 'salt']",
    "net_quantity": "a number, e.g. 500 (with net_quantity_unit)",
    "net_quantity_unit": "g | kg | ml | l | pieces",
    "mrp_rs": "the maximum price in rupees, a number, e.g. 180",
    "mfg_or_pack_date": "month and year it was made or packed, e.g. 'Dec 2026'",
    "best_before": "e.g. '12 months from packing' or 'Dec 2027'",
    "manufacturer_name_address": "her business name and full address",
    "fssai_license_no": "her FSSAI registration/licence number, exactly as on her certificate",
    "veg_nonveg": "veg | nonveg",
    "customer_care_contact": "a phone number or email customers can contact",
    "allergen_info": "optional, e.g. 'Contains mustard'",
    "nutrition_info": "optional, as she has it measured",
    "storage_instructions": "optional, e.g. 'Store in a cool, dry place. Use a dry spoon.'",
}
FIELDS = tuple(LabelData.model_fields)

# Hard rule 6: Aadhaar (12 digits) and PAN (ABCDE1234F) numbers never go on a label.
_AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")
_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)


def spec() -> engine.LabelSpec:
    rule = engine.get_rule(LABEL_RULE_ID)
    if rule is None or rule.label is None:
        raise LabelError(f"the '{LABEL_RULE_ID}' rule has no label: block in requirements.yaml")
    return rule.label


def required_fields(category: Optional[str]) -> list[str]:
    """Mandatory fields for this category, from the YAML. Unknown names raise LabelError."""
    s = spec()
    names = list(s.required.get("all", []))
    names += [f for f in s.required.get(category or "", []) if f not in names]
    if unknown := [f for f in names if f not in FIELDS]:
        raise LabelError(f"requirements.yaml names unknown label fields: {unknown}")
    return names


def _is_set(data: LabelData, name: str) -> bool:
    value = getattr(data, name)
    if name == "net_quantity":
        return value is not None and data.net_quantity_unit is not None
    return value not in (None, "", [])


def check(data: LabelData, category: Optional[str]) -> list[str]:
    """The mandatory fields that are still missing (in YAML order). Deterministic."""
    return [f for f in required_fields(category) if not _is_set(data, f)]


def apply_patch(draft: dict, patch: Any) -> tuple[dict, dict[str, str]]:
    """Merge her answers into the draft, one field at a time.

    Returns (new draft, {field: problem}). A bad value is rejected and the old one kept;
    an empty value ("" / null) clears the field.
    """
    if not isinstance(patch, dict):
        return dict(draft), {"fields": "must be an object"}
    formats = spec().formats
    new = dict(draft)
    errors: dict[str, str] = {}
    for name, value in patch.items():
        if name not in FIELDS:
            errors[name] = "unknown field"
            continue
        if value in (None, "", []):
            new.pop(name, None)
            continue
        text = " ".join(map(str, value)) if isinstance(value, list) else str(value)
        if _AADHAAR_RE.search(text) or _PAN_RE.search(text):
            errors[name] = ("looks like an Aadhaar or PAN number; those never go on a label. "
                            "Tell her not to share them here.")
            continue
        try:
            checked = LabelData.model_validate({name: value})
        except ValidationError as e:
            errors[name] = e.errors()[0]["msg"]
            continue
        clean = checked.model_dump()[name]
        if name in formats and not re.fullmatch(formats[name].pattern, str(clean)):
            errors[name] = f"should be {formats[name].hint}; please check it with her"
            continue
        new[name] = clean
    return new, errors


def from_draft(draft: dict) -> LabelData:
    return LabelData.model_validate({k: v for k, v in (draft or {}).items() if k in FIELDS})


# ---------------------------------------------------------------- rendering

@dataclass
class RenderedLabel:
    pdf: bytes
    png: bytes
    html: str


_SCRIPTS = (("kn", 0x0C80, 0x0CFF), ("hi", 0x0900, 0x097F), ("hi", 0xA8E0, 0xA8FF))
_JOINERS = {"‌", "‍"}


def _script_of(ch: str) -> Optional[str]:
    code = ord(ch)
    return next((name for name, lo, hi in _SCRIPTS if lo <= code <= hi), None)


def script_spans(value: Any) -> Markup:
    """Escape text and wrap Kannada / Devanagari runs in <span class="kn|hi"> so each
    gets its Noto font (PyMuPDF doesn't fall back along a font-family list)."""
    text = "" if value is None else str(value)
    out: list[str] = []
    run, run_script = "", None
    for ch in text:
        script = _script_of(ch)
        if script is None and run_script and (ch in _JOINERS or (ch == " " and run)):
            script = run_script  # keep joiners and spaces inside a run
        if script != run_script and run:
            out.append(_wrap(run, run_script))
            run = ""
        run_script = script
        run += ch
    if run:
        out.append(_wrap(run, run_script))
    return Markup("".join(out))


def _wrap(text: str, script: Optional[str]) -> str:
    safe = str(escape(text))
    return f'<span class="{script}">{safe}</span>' if script else safe


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES_DIR),
                      autoescape=select_autoescape(["html"]))
    env.filters["s"] = script_spans
    return env


def _number(x: float) -> str:
    return f"{x:g}" if x != int(x) else str(int(x))


def label_context(data: LabelData, language: Optional[str]) -> dict:
    lang = language if language in ("kn", "hi") else None

    def caption(key: str) -> str:
        en = t(key, "en")
        return f"{en} / {t(key, lang)}" if lang else en

    symbol = None
    if data.veg_nonveg:
        mark = spec().symbols.get(data.veg_nonveg)
        if mark:
            symbol = {"color": mark.color, "glyph": "●" if mark.shape == "circle" else "▲",
                      "text": caption(f"label_{data.veg_nonveg}")}
    rows = []
    if data.net_quantity is not None:
        rows.append((caption("label_net_quantity"),
                     f"{_number(data.net_quantity)} {data.net_quantity_unit or ''}".strip()))
    if data.mrp_rs is not None:
        rows.append((caption("label_mrp"), f"₹ {data.mrp_rs:.2f}"))
    if data.mfg_or_pack_date:
        rows.append((caption("label_mfg_date"), data.mfg_or_pack_date))
    if data.best_before:
        rows.append((caption("label_best_before"), data.best_before))
    if data.fssai_license_no:
        rows.append((caption("label_fssai"), data.fssai_license_no))
    extras = [(caption(key), value) for key, value in (
        ("label_allergens", data.allergen_info), ("label_nutrition", data.nutrition_info),
        ("label_storage", data.storage_instructions)) if value]
    return {
        "d": data, "symbol": symbol, "rows": rows, "extras": extras,
        "ingredients_caption": caption("label_ingredients"),
        "manufacturer_caption": caption("label_manufacturer"),
        "care_caption": caption("label_customer_care"),
        "draft": caption("label_draft"),
    }


def render_html(data: LabelData, language: Optional[str]) -> str:
    return _env().get_template("label.html").render(**label_context(data, language))


def html_to_pdf(html: str, width: float = WIDTH_PT, margin: float = MARGIN_PT) -> bytes:
    """One PDF page exactly as tall as the content."""
    import io

    import pymupdf

    css = (TEMPLATES_DIR / "label.css").read_text(encoding="utf-8")
    archive = pymupdf.Archive(str(FONTS_DIR))
    # Measure: lay it out once in a very tall box. (Story.fit_height misreports the
    # height when tables are nested.)
    tall = pymupdf.Rect(margin, margin, width - margin, MAX_HEIGHT_PT)
    more, filled = pymupdf.Story(html, user_css=css, archive=archive).place(tall)
    if more:
        raise LabelError("the label is too long to fit on one page")
    height = pymupdf.Rect(filled).y1 + margin + 4  # + room for the outer border
    page = pymupdf.Rect(0, 0, width, height)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    story = pymupdf.Story(html, user_css=css, archive=archive)
    device = writer.begin_page(page)
    story.place(pymupdf.Rect(margin, margin, width - margin, height))
    story.draw(device)
    writer.end_page()
    writer.close()
    with pymupdf.open(stream=buf.getvalue(), filetype="pdf") as doc:
        doc.subset_fonts()  # only the letters used: ~2 MB of fonts → a few KB
        return doc.tobytes(garbage=3, deflate=True)


def pdf_to_png(pdf: bytes, dpi: int = PNG_DPI) -> bytes:
    import pymupdf

    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return doc[0].get_pixmap(dpi=dpi).tobytes("png")


def render(data: LabelData, language: Optional[str] = None) -> RenderedLabel:
    """The label as PDF + PNG. Every label says "Draft — verify before printing"."""
    html = render_html(data, language)
    pdf = html_to_pdf(html)
    return RenderedLabel(pdf=pdf, png=pdf_to_png(pdf), html=html)
