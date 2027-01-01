"""The made-up demo user "Lakshmi, mango pickle, Mysuru" (hard rule 6: no real data).

Used by `scripts/seed_demo.py` (for the live demo) and the DRY_RUN `/dev/demo_*` helpers.
"""

from __future__ import annotations

from app.db import Store, User
from app.roadmap import service as roadmap

DEMO_PROFILE = {
    "name": "Demo Lakshmi", "business_name": "Demo Home Foods", "product": "mango pickle",
    "category": "food", "state": "Karnataka", "district": "Mysuru", "area_type": "urban",
    "sells_where": ["neighbourhood", "instagram_whatsapp"], "monthly_sales_rs": 15000, "goals": [],
    "sells_outside_state": False, "has_aadhaar": True, "has_pan": True,
    "has_bank_account": True,
}
# Steps that look finished / started in the demo.
DEMO_DONE = ("udyam",)
DEMO_IN_PROGRESS = ("fssai_basic",)


async def seed(store: Store, user: User, language: str) -> list[dict]:
    """Give her the demo profile and roadmap with some steps done. Returns her tasks."""
    await store.set_language(user.id, language)
    user.language = language
    await store.save_profile(user.id, DEMO_PROFILE, True)
    await roadmap.build(store, user.id, DEMO_PROFILE)
    for rule_id in DEMO_DONE:
        await store.update_task(user.id, rule_id, "done", {})
    for rule_id in DEMO_IN_PROGRESS:
        await store.update_task(user.id, rule_id, "in_progress", {})
    return await store.list_tasks(user.id)
