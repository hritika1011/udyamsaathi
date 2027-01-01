"""An online listing for her product (plan §6.9): title, 5 bullets, description, keywords.

In English (marketplaces need it) plus her language (so she understands what it says).
The LLM writes it ONLY from her profile and label facts: no made-up claims.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator

from app.content.vision import parse_json
from app.i18n.strings import t

TITLE_MAX = 150
BULLETS = 5
KEYWORDS = 10
LANGUAGE_NAMES = {"kn": "Kannada", "hi": "Hindi", "en": "English"}

PROMPT = """You write an online marketplace listing for a woman's small home business.
Use ONLY the facts given. Never invent: certifications, awards, "organic", health or \
medical benefits, prices, weights, shelf life or ingredients that are not in the facts. \
Simple, warm, honest words.
Reply with ONLY a JSON object:
{{
  "title": "English, at most {title_max} characters: product, key feature, quantity",
  "bullets": ["{bullets} short English bullet points"],
  "description": "English, 2 to 4 sentences",
  "keywords": ["{keywords} English search keywords, lower case"],
  "title_local": "the title in {language}",
  "description_local": "the description in {language}"
}}"""


class ListingError(RuntimeError):
    pass


class Listing(BaseModel):
    title: str = Field(min_length=3)
    bullets: list[str]
    description: str = Field(min_length=3)
    keywords: list[str]
    title_local: Optional[str] = None
    description_local: Optional[str] = None

    @field_validator("title")
    @classmethod
    def _short_title(cls, v: str) -> str:
        v = " ".join(v.split())
        return v if len(v) <= TITLE_MAX else v[:TITLE_MAX - 1].rstrip() + "…"

    @field_validator("bullets")
    @classmethod
    def _bullets(cls, v: list[str]) -> list[str]:
        return [str(b).strip() for b in v if str(b).strip()][:BULLETS]

    @field_validator("keywords")
    @classmethod
    def _keywords(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for k in v:
            k = str(k).strip().lower()
            if k and k not in out:
                out.append(k)
        return out[:KEYWORDS]


def facts_for_listing(profile: dict, label: dict) -> dict:
    """Only what the listing may use. No phone numbers or addresses (they're on the label)."""
    keep_profile = ("product", "category", "business_name", "state", "district")
    keep_label = ("product_name", "product_name_local", "ingredients", "net_quantity",
                  "net_quantity_unit", "mrp_rs", "best_before", "veg_nonveg",
                  "allergen_info", "storage_instructions", "fssai_license_no")
    facts = {k: profile[k] for k in keep_profile if profile.get(k)}
    facts.update({k: label[k] for k in keep_label if label.get(k) not in (None, "", [])})
    if "fssai_license_no" in facts:  # it's printed on the label; the listing just says so
        facts["fssai_license_no"] = "yes, she has one (number is on the label)"
    return facts


async def generate(profile: dict, label: dict, marketplace: str, language: Optional[str],
                   llm: Any) -> Listing:
    """Raises ListingError, or LLMUnavailable."""
    lang = LANGUAGE_NAMES.get(language or "en", "English")
    system = PROMPT.format(title_max=TITLE_MAX, bullets=BULLETS, keywords=KEYWORDS,
                           language=lang)
    facts = facts_for_listing(profile, label)
    if not facts.get("product_name") and not facts.get("product"):
        raise ListingError("no product name yet")
    msg = (f"Marketplace: {marketplace}\nFacts:\n"
           f"{json.dumps(facts, ensure_ascii=False, indent=1)}")
    resp = await llm.generate(system, [{"role": "user", "content": msg}], [])
    try:
        data = parse_json(resp.text)
        listing = Listing.model_validate(data)
    except Exception as e:  # VisionError or ValidationError
        raise ListingError(f"the listing reply was not usable: {e}") from None
    if language == "en":
        listing.title_local = listing.description_local = None
    return listing


def as_text(listing: Listing, marketplace: str, language: Optional[str]) -> str:
    """The WhatsApp message (easy to copy into the seller app)."""
    lines = [f"*{t('listing_heading', language, marketplace=marketplace)}*", "",
             "*Title*", listing.title, "", "*Bullet points*"]
    lines += [f"• {b}" for b in listing.bullets]
    lines += ["", "*Description*", listing.description, "",
              "*Keywords*", ", ".join(listing.keywords)]
    if listing.title_local or listing.description_local:
        lines += ["", "———", listing.title_local or "", listing.description_local or ""]
    return "\n".join(lines).strip()
