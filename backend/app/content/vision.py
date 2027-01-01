"""Read a product photo with Gemini (plan §6.9): what's in it and what's printed on it.

The result only *suggests* label values; the agent confirms them with her.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.log import get_logger

log = get_logger(__name__)

KEYS = ("product_name", "visible_text", "probable_ingredients", "container_type", "notes")

PROMPT = """You look at a photo of a small home-made product (for example a pickle jar, \
a soap or a handicraft) and describe it for making its label.
Reply with ONLY a JSON object, no other text:
{
  "product_name": "a short English name for the product, e.g. 'Mango Pickle'",
  "product_name_local": "the name if it is printed in an Indian language, else null",
  "visible_text": "all text you can read on the product, exactly as printed",
  "probable_ingredients": ["what it is probably made of, main one first"],
  "container_type": "e.g. glass jar, plastic pouch, paper box, none",
  "printed": {"net_quantity": null, "net_quantity_unit": null, "mrp_rs": null,
              "fssai_license_no": null, "best_before": null},
  "notes": "anything that would help, e.g. 'the photo is blurry'"
}
Rules: in "printed", fill a value ONLY if it is clearly printed in the photo; otherwise \
null. Never guess numbers. If it isn't a product photo, say so in "notes"."""


class VisionError(RuntimeError):
    pass


def parse_json(text: str) -> dict:
    """The first JSON object in a reply (it may be wrapped in ```json fences)."""
    text = (text or "").strip()
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise VisionError("no JSON in the reply")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as e:
        raise VisionError(f"bad JSON in the reply: {e}") from None
    if not isinstance(data, dict):
        raise VisionError("the reply is not a JSON object")
    return data


async def extract(image: bytes, mime: str, llm: Any) -> dict:
    """{product_name, product_name_local, visible_text, probable_ingredients,
    container_type, printed, notes}. Raises VisionError, or LLMUnavailable."""
    resp = await llm.generate(PROMPT, [{"role": "user", "content": "Here is the photo.",
                                        "image": (image, mime)}], [])
    data = parse_json(resp.text)
    ingredients = data.get("probable_ingredients")
    if isinstance(ingredients, str):
        ingredients = [x.strip() for x in ingredients.split(",") if x.strip()]
    printed = data.get("printed") if isinstance(data.get("printed"), dict) else {}
    return {
        "product_name": _text(data.get("product_name")),
        "product_name_local": _text(data.get("product_name_local")),
        "visible_text": _text(data.get("visible_text"), 500),
        "probable_ingredients": [str(x)[:60] for x in (ingredients or [])][:15],
        "container_type": _text(data.get("container_type")),
        "printed": {k: v for k, v in printed.items() if v not in (None, "", "null")},
        "notes": _text(data.get("notes"), 300),
    }


def _text(value: Any, limit: int = 80) -> str | None:
    if value in (None, "", "null"):
        return None
    return str(value).strip()[:limit] or None


def suggested_fields(found: dict) -> dict:
    """Label values the photo suggests (to confirm with her)."""
    out: dict = {}
    for key in ("product_name", "product_name_local"):
        if found.get(key):
            out[key] = found[key]
    if found.get("probable_ingredients"):
        out["ingredients"] = found["probable_ingredients"]
    out.update(found.get("printed") or {})
    return out
