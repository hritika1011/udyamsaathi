"""Her roadmap: the rules that apply to her, saved as tasks she can tick off.

- `build` runs the rules engine and saves one task per rule. Running it again is safe:
  existing tasks keep their status and notes; tasks that no longer apply are removed,
  unless she already finished them.
- Progress % = done ÷ (all tasks − skipped).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from app.db import Store
from app.i18n.strings import t
from app.rules import engine

STATUSES = ("todo", "in_progress", "done", "skipped")
OPEN = ("todo", "in_progress")
LIST_ID_PREFIX = "task_"  # list row value: task_<rule_id>


async def build(store: Store, user_id: str, profile: dict,
                today: Optional[date] = None) -> list[dict]:
    """Create or refresh her tasks. Returns them in order ([] if the profile is incomplete)."""
    rules = engine.evaluate(profile)
    if not rules:
        return []
    today = today or date.today()
    applicable = {r.id: r for r in rules}
    existing = {tk["rule_id"]: tk for tk in await store.list_tasks(user_id)}

    stale = [rid for rid, tk in existing.items()
             if rid not in applicable and tk["status"] != "done"]
    await store.delete_tasks(user_id, stale)
    kept_done = [rid for rid, tk in existing.items()
                 if rid not in applicable and tk["status"] == "done"]

    def sort_key(rule_id: str) -> tuple:
        rule = applicable.get(rule_id) or engine.get_rule(rule_id)
        return rule.sort_key if rule else (len(engine.STAGES), 0, rule_id)  # removed from YAML

    # Number everything again, so finished steps stay in their natural place.
    for position, rule_id in enumerate(sorted([*applicable, *kept_done], key=sort_key), 1):
        rule = applicable.get(rule_id)
        if rule is None:
            await store.upsert_task(user_id, rule_id, existing[rule_id]["stage"], position)
            continue
        due = today + timedelta(days=rule.due_in_days) if rule.due_in_days else None
        await store.upsert_task(user_id, rule.id, rule.stage, position, due)
    return await store.list_tasks(user_id)


def progress(tasks: list[dict]) -> dict:
    counted = [tk for tk in tasks if tk["status"] != "skipped"]
    done = sum(tk["status"] == "done" for tk in counted)
    pct = round(100 * done / len(counted)) if counted else 0
    return {"done": done, "total": len(counted), "percent": pct}


def open_tasks(tasks: list[dict]) -> list[dict]:
    return [tk for tk in tasks if tk["status"] in OPEN]


def waiting_for(rule: engine.Rule, tasks: list[dict]) -> list[str]:
    """Steps this one depends on that are still open in her roadmap."""
    status = {tk["rule_id"]: tk["status"] for tk in tasks}
    return [d for d in rule.depends_on if status.get(d) in OPEN]


def task_view(task: dict, language: Optional[str]) -> dict:
    """A short task summary for the LLM."""
    rule = engine.get_rule(task["rule_id"])
    return {
        "rule_id": task["rule_id"],
        "title": rule.title.get(language) if rule else task["rule_id"],
        "stage": task["stage"],
        "status": task["status"],
        "due_date": task["due_date"].isoformat() if task.get("due_date") else None,
    }


def details(rule: engine.Rule, task: Optional[dict], tasks: list[dict],
            language: Optional[str]) -> dict:
    """Everything about one step: what, why, docs, portal, source, verified."""
    return {
        "rule_id": rule.id,
        "title": rule.title.get(language),
        "what_and_why": rule.summary.get(language),
        "kind": "legal requirement" if rule.type == "legal" else "good practice (not a law)",
        "stage": rule.stage,
        "docs_needed": [t(f"doc_{d}", language) for d in rule.docs_needed],
        "portal_url": rule.portal_url,
        "source_title": rule.source_title,
        "source_url": rule.source_url,
        "verified": rule.verified,
        "checked_on": rule.checked_on.isoformat() if rule.checked_on else None,
        "in_her_roadmap": task is not None,
        "status": task["status"] if task else None,
        "due_date": task["due_date"].isoformat() if task and task.get("due_date") else None,
        "notes": task["notes"] if task else {},
        "do_first": waiting_for(rule, tasks),
    }


def list_attachment(tasks: list[dict], language: Optional[str],
                    max_rows: int) -> Optional[dict]:
    """The WhatsApp list message: progress line + her next open steps. None if all done."""
    upcoming = open_tasks(tasks)[:max_rows]
    if not upcoming:
        return None
    p = progress(tasks)
    rows = []
    for tk in upcoming:
        rule = engine.get_rule(tk["rule_id"])
        title = rule.title.get(language) if rule else tk["rule_id"]
        rows.append({
            "id": f"opt:{LIST_ID_PREFIX}{tk['rule_id']}",
            "title": title,
            "description": (f"{t('stage_' + tk['stage'], language)} · "
                            f"{t('status_' + tk['status'], language)}"),
        })
    return {"type": "list",
            "body": t("roadmap_body", language, done=str(p["done"]), total=str(p["total"]),
                      pct=str(p["percent"])),
            "button_text": t("roadmap_button", language),
            "rows": rows}


def summary_for_prompt(tasks: list[dict]) -> str:
    """One compact line per open task, for the system prompt."""
    if not tasks:
        return ""
    p = progress(tasks)
    lines = [f"Progress: {p['done']} of {p['total']} done ({p['percent']}%)."]
    upcoming = open_tasks(tasks)
    lines.append("Open steps in order: " + (", ".join(
        f"{tk['rule_id']} ({tk['status']})" for tk in upcoming) or "none, all done!"))
    finished = [tk["rule_id"] for tk in tasks if tk["status"] in ("done", "skipped")]
    if finished:
        lines.append("Done or skipped: " + ", ".join(finished))
    return "\n".join(lines)


def journey_link(web_base_url: str, journey_token: str) -> str:
    return f"{web_base_url.rstrip('/')}/j/{journey_token}"
