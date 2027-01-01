"""The "My Journey" web page's API (plan §6.11, Phase 8).

GET /api/journey/{token}                      her roadmap, documents and the page's text
GET /api/journey/{token}/datasheet/{rule_id}  the form datasheet PDF (made fresh)

The token is the private part of her journey link (`users.journey_token`): anyone with
the link can read the page, so it shows no phone number, no task notes and never an ID
number. A wrong token is a 404. Steps, docs and links come from the rules YAML (hard
rule 4); the page only shows them.
"""

from __future__ import annotations

import asyncio
import re
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app.config import get_settings
from app.db import User
from app.forms import service as forms
from app.i18n.strings import LANGUAGES, t
from app.profile import service as profile_service
from app.roadmap import service as roadmap
from app.rules import engine

router = APIRouter(prefix="/api/journey")

TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
# Private page: no caching by browsers or proxies, no search engines, no referrer.
PRIVATE_HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow",
                   "Referrer-Policy": "no-referrer"}

UI_KEYS = ("title", "next", "all_done", "not_ready", "no_steps", "legal", "practice",
           "docs", "due", "portal", "datasheet", "source", "unverified", "you_submit",
           "documents", "no_documents", "reminder", "continue", "chat", "listen", "no_voice")


async def _user(request: Request, token: str) -> User:
    user = None
    if TOKEN_RE.fullmatch(token):
        user = await request.app.state.store.get_user_by_journey_token(token)
    if user is None:
        raise HTTPException(status_code=404, detail="not found")
    return user


def _location(profile: dict) -> Optional[str]:
    parts = [profile.get("district"), profile.get("state")]
    return ", ".join(str(p) for p in parts if p) or None


def _stage_status(tasks: list[dict]) -> str:
    if not tasks:
        return "empty"
    if all(tk["status"] in ("done", "skipped") for tk in tasks):
        return "done"
    if any(tk["status"] in ("done", "in_progress") for tk in tasks):
        return "in_progress"
    return "todo"


def _datasheet_url(token: str, rule_id: str) -> str:
    base = get_settings().app_base_url.rstrip("/")
    return f"{base}/api/journey/{token}/datasheet/{rule_id}"


def _task(task: dict, token: str, lang: str) -> dict:
    rule = engine.get_rule(task["rule_id"])
    due = task["due_date"].isoformat() if task.get("due_date") else None
    out = {"rule_id": task["rule_id"], "status": task["status"],
           "status_label": t(f"status_{task['status']}", lang), "due_date": due}
    if rule is None:  # a finished step whose rule was later removed from the YAML
        return {**out, "title": task["rule_id"], "summary": None, "kind": None,
                "docs_needed": [], "portal_url": None, "source_url": None,
                "source_title": None, "verified": False}
    out.update(
        title=rule.title.get(lang),
        summary=rule.summary.get(lang),
        kind=rule.type,
        docs_needed=[t(f"doc_{d}", lang) for d in rule.docs_needed],
        portal_url=rule.portal_url,
        source_url=rule.source_url,
        source_title=rule.source_title,
        verified=rule.verified,
    )
    if forms.get_form(rule.id) and task["status"] != "skipped":
        out["datasheet_url"] = _datasheet_url(token, rule.id)
    return out


def journey(user: User, profile: dict, tasks: list[dict], documents: list[dict]) -> dict:
    """The page's data. Pure, so tests can call it directly."""
    lang = user.language if user.language in LANGUAGES else "en"
    p = roadmap.progress(tasks)
    stages = []
    for key in engine.STAGES:
        in_stage = [tk for tk in tasks if tk["stage"] == key]
        stages.append({"key": key, "title": t(f"stage_{key}", lang),
                       "status": _stage_status(in_stage),
                       "tasks": [_task(tk, user.journey_token, lang) for tk in in_stage]})
    upcoming = roadmap.open_tasks(tasks)
    next_step = upcoming[0]["rule_id"] if upcoming else None
    dated = sorted((tk for tk in upcoming if tk.get("due_date")), key=lambda tk: tk["due_date"])
    next_reminder = None
    if dated:
        rule = engine.get_rule(dated[0]["rule_id"])
        next_reminder = {"rule_id": dated[0]["rule_id"],
                         "title": rule.title.get(lang) if rule else dated[0]["rule_id"],
                         "due_date": dated[0]["due_date"].isoformat()}
    ui = {key: t(f"journey_{key}", lang) for key in UI_KEYS}
    ui["progress"] = t("journey_progress", lang, done=str(p["done"]), total=str(p["total"]))
    return {
        # Only what she told the bot about her business: never her phone number.
        "name": forms.scrub(profile.get("name")),
        "business_name": forms.scrub(profile.get("business_name")),
        "product": profile.get("product"),
        "location": _location(profile),
        "language": lang,
        "ready": bool(tasks),
        "progress": p,
        "progress_pct": p["percent"],
        "next_step": next_step,
        "stages": stages,
        "documents": [{"kind": d["kind"], "title": d["title"], "url": d["url"],
                       "created_at": d["created_at"].isoformat() if d.get("created_at")
                       else None} for d in documents],
        "next_reminder": next_reminder,
        "ui": ui,
    }


@router.get("/{token}")
async def get_journey(request: Request, token: str):
    user = await _user(request, token)
    store = request.app.state.store
    profile = await store.get_profile(user.id)
    data = journey(user, profile, await store.list_tasks(user.id),
                   await store.list_documents(user.id))
    return JSONResponse(data, headers=PRIVATE_HEADERS)


@router.get("/{token}/datasheet/{rule_id}")
async def get_datasheet(request: Request, token: str, rule_id: str):
    user = await _user(request, token)
    form = forms.get_form(rule_id)
    store = request.app.state.store
    tasks = await store.list_tasks(user.id)
    if form is None or not any(tk["rule_id"] == rule_id for tk in tasks):
        raise HTTPException(status_code=404, detail="not found")
    profile = await store.get_profile(user.id)
    if not profile_service.is_complete(profile):
        raise HTTPException(status_code=404, detail="not found")
    rendered = await asyncio.to_thread(forms.render, form, profile, user.language)
    headers = {**PRIVATE_HEADERS,
               "Content-Disposition": f'inline; filename="{forms.filename(form)}"'}
    return Response(rendered.pdf, media_type="application/pdf", headers=headers)
