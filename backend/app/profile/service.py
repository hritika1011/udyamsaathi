"""The business profile: what we know about her business.

Stored as JSON in `business_profiles.data`. The agent fills it in during discovery by
calling the `update_profile` tool. Each field is checked on its own, so one bad value
doesn't throw away the good ones.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

Category = Literal["food", "cosmetics_soap", "handicraft", "textile", "other"]
AreaType = Literal["rural", "urban"]
SellsWhere = Literal["neighbourhood", "shops", "instagram_whatsapp", "marketplace", "exhibitions"]
Goal = Literal["sell_online", "get_loan", "grow_production", "export"]
Registration = Literal["udyam", "fssai", "gst", "trade_licence", "other"]
SocialCategory = Literal["general", "obc", "sc", "st", "minority", "prefer_not_to_say"]

_ENUM_FIELDS = {"category", "area_type", "sells_where", "goals", "existing_registrations",
                "social_category"}


def _enum_key(v: Any) -> Any:
    """'Instagram WhatsApp' / 'instagram-whatsapp' → 'instagram_whatsapp'."""
    if isinstance(v, str):
        return v.strip().lower().replace("-", "_").replace(" ", "_")
    return v


class BusinessProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    product: Optional[str] = Field(None, min_length=2, max_length=100)
    category: Optional[Category] = None
    state: Optional[str] = Field(None, min_length=2, max_length=60)
    district: Optional[str] = Field(None, min_length=2, max_length=60)
    area_type: Optional[AreaType] = None
    monthly_sales_rs: Optional[int] = Field(None, ge=0, le=100_000_000)
    sells_where: Optional[list[SellsWhere]] = None
    goals: Optional[list[Goal]] = None
    sells_outside_state: Optional[bool] = None
    has_pan: Optional[bool] = None
    has_aadhaar: Optional[bool] = None
    has_bank_account: Optional[bool] = None
    existing_registrations: Optional[list[Registration]] = None
    social_category: Optional[SocialCategory] = None
    name: Optional[str] = Field(None, max_length=80)
    business_name: Optional[str] = Field(None, max_length=100)

    @field_validator(*_ENUM_FIELDS, mode="before")
    @classmethod
    def _normalise_enums(cls, v: Any) -> Any:
        if isinstance(v, list):
            return list(dict.fromkeys(_enum_key(x) for x in v))  # also removes repeats
        return _enum_key(v)

    @field_validator("monthly_sales_rs", mode="before")
    @classmethod
    def _parse_rupees(cls, v: Any) -> Any:
        if isinstance(v, str):
            cleaned = v.lower().replace(",", "").replace("₹", "").replace("rs", "").strip()
            return cleaned or None
        if isinstance(v, float) and v.is_integer():
            return int(v)
        return v


# Fields needed before we can build the roadmap, most important first.
# The agent asks about them in this order.
REQUIRED_FIELDS: tuple[str, ...] = (
    "product", "category", "state", "district", "area_type", "sells_where",
    "monthly_sales_rs", "goals", "sells_outside_state",
    "has_aadhaar", "has_pan", "has_bank_account",
)

ALL_FIELDS = tuple(BusinessProfile.model_fields)

# Short notes for the LLM: what each field means and which values are allowed.
FIELD_GUIDE: dict[str, str] = {
    "product": "what she makes or sells, in a few words, in English (e.g. 'mango pickle')",
    "category": "food | cosmetics_soap | handicraft | textile | other. Usually obvious from "
                "the product: infer it, don't ask unless unclear",
    "state": "Indian state, in English (e.g. 'Karnataka')",
    "district": "district, in English (e.g. 'Dharwad'). Ask together with the state",
    "area_type": "rural (village) | urban (town/city)",
    "sells_where": "list, all that apply: neighbourhood (friends/neighbours) | shops | "
                   "instagram_whatsapp | marketplace (Amazon/Flipkart/Meesho) | exhibitions",
    "monthly_sales_rs": "approximate sales per month in rupees, a whole number. A rough guess "
                        "is fine; for a range use the middle",
    "goals": "list, all that apply: sell_online | get_loan | grow_production | export. "
             "Empty list if she has none right now",
    "sells_outside_state": "true/false: does she sell (or want to sell) to buyers in other states",
    "has_aadhaar": "true/false: does she have an Aadhaar card. NEVER ask for the number",
    "has_pan": "true/false: does she have a PAN card. NEVER ask for the number",
    "has_bank_account": "true/false: does she have a bank account in her name",
    "existing_registrations": "list of registrations she already has: udyam | fssai | gst | "
                              "trade_licence | other. Save if she mentions it; don't ask",
    "social_category": "general | obc | sc | st | minority | prefer_not_to_say. "
                       "Only save if she offers it; don't ask",
    "name": "her name, if she shares it",
    "business_name": "her business or brand name, if any",
}


def missing_fields(data: dict) -> list[str]:
    """Required fields we don't know yet, most important first."""
    return [f for f in REQUIRED_FIELDS if data.get(f) is None]


def is_complete(data: dict) -> bool:
    return not missing_fields(data)


def derived(data: dict) -> dict:
    """Values computed from the profile (not stored)."""
    out = {}
    if data.get("monthly_sales_rs") is not None:
        out["yearly_turnover_rs"] = data["monthly_sales_rs"] * 12
    return out


def apply_patch(data: dict, patch: Any) -> tuple[dict, dict]:
    """Merge `patch` into `data`.

    Returns (new_data, report). Each field is validated separately: good fields are
    saved, bad ones are listed in report["errors"] so the agent can ask again.
    Lists replace the old list (the agent sends the full list).
    `None` / empty values are ignored, so a field can't be wiped by accident.
    """
    new = dict(data)
    updated: list[str] = []
    errors: dict[str, str] = {}

    if not isinstance(patch, dict):
        return new, {"updated": [], "errors": {"patch": "must be an object"},
                     "missing_fields": missing_fields(new)}

    for key, value in patch.items():
        if key not in BusinessProfile.model_fields:
            errors[key] = "unknown field"
            continue
        if value is None or value == "":
            continue
        try:
            checked = BusinessProfile.model_validate({key: value})
        except ValidationError as e:
            errors[key] = "; ".join(err["msg"] for err in e.errors())
            continue
        new[key] = getattr(checked, key)
        updated.append(key)

    return new, {"updated": updated, "errors": errors, "missing_fields": missing_fields(new)}
