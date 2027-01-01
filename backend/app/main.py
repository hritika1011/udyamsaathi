"""FastAPI app entry point: `uvicorn app.main:app --reload --port 8000` (from backend/)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.agent.llm import create_llm
from app import demo
from app.config import get_settings
from app.db import create_store
from app.forms import service as forms
from app.journey.api import router as journey_router
from app.log import get_logger, setup_logging
from app.rag.embed import create_embedder
from app.rag.sources import get_sources
from app.reminders.api import router as reminders_router
from app.roadmap import service as roadmap
from app.rules import engine, schemes
from app.voice.chat_page import router as voice_chat_router
from app.whatsapp.sender import WhatsAppSender
from app.whatsapp.webhook import router as webhook_router

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    s = get_settings()
    rules = engine.get_rules()  # a bad requirements.yaml stops startup with a clear error
    source_ids = {src.id for src in get_sources()}  # ...and so does a bad sources.yaml
    # ...or a bad schemes.yaml / forms.yaml, or one pointing to an unknown source.
    for item in (*schemes.get_schemes(), *forms.get_forms()):
        if unknown := set(item.source_ids) - source_ids:
            raise engine.RulesError(f"{getattr(item, 'id', None) or item.rule_id}: "
                                    f"unknown source_ids {sorted(unknown)}")
    store = create_store(s.database_url, s.knowledge_local_path)
    await store.open()
    app.state.store = store
    app.state.sender = WhatsAppSender(s, store)
    app.state.llm = create_llm(s)
    app.state.embedder = create_embedder(s)
    kb = await store.knowledge_stats()
    if app.state.embedder is None:
        log.warning("GEMINI_EMBED_MODEL not set: search_knowledge is off")
    elif not kb["chunks"]:
        log.warning("The knowledge base is empty: run `python -m app.rag.ingest`")
    log.info("UdyamSaathi started (DRY_RUN=%s, %d rules, knowledge base: %d sources, "
             "%d chunks)", s.dry_run, len(rules), kb["sources"], kb["chunks"])
    try:
        yield
    finally:
        await store.close()


app = FastAPI(title="UdyamSaathi", lifespan=lifespan)
app.include_router(webhook_router)
app.include_router(journey_router)
app.include_router(reminders_router)
app.include_router(voice_chat_router)  # DRY_RUN only
# The journey page (WEB_BASE_URL) may read the journey API from the browser; nobody else.
app.add_middleware(CORSMiddleware, allow_origins=[get_settings().web_base_url.rstrip("/")],
                   allow_methods=["GET"], allow_headers=[])


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """A bug must never show a stack trace (or any data) to the caller."""
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500,
                        content={"error": "Something went wrong. Please try again."})


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/dev/outbox")
async def dev_outbox(request: Request, wa_id: Optional[str] = None, after_id: int = 0):
    """DRY_RUN only: messages the bot would have sent. Used by scripts/simulate.py."""
    if not get_settings().dry_run:
        raise HTTPException(status_code=404)
    return await request.app.state.store.list_outbox(wa_id=wa_id, after_id=after_id)


# Made-up demo data only (hard rule 6).
DEMO_WA_IDS = {"kn": "910000000091", "hi": "910000000092", "en": "910000000093"}


@app.post("/dev/demo_journey")
async def dev_demo_journey(request: Request, language: str = "kn"):
    """DRY_RUN only: a made-up user with a roadmap (Udyam done, FSSAI started), so the
    journey page can be checked without LLM keys. Returns the page link."""
    if not get_settings().dry_run:
        raise HTTPException(status_code=404)
    if language not in DEMO_WA_IDS:
        raise HTTPException(status_code=400, detail="language must be kn, hi or en")
    store = request.app.state.store
    user = await store.get_or_create_user(DEMO_WA_IDS[language], "Demo")
    await demo.seed(store, user, language)
    token = user.journey_token
    return {"journey_link": roadmap.journey_link(get_settings().web_base_url, token),
            "api": f"{get_settings().app_base_url.rstrip('/')}/api/journey/{token}"}


# Made-up users for trying POST /cron/reminders: (wa_id, language, hours since her last
# message, the step given a due date, days until it's due).
DEMO_REMINDER_USERS = [
    ("910000000094", "kn", 1, "fssai_basic", 1),      # in the window: free text
    ("910000000095", "hi", 24 * 5, None, None),       # quiet for 5 days: template / skip
    ("910000000096", "en", 30, "create_label", -2),   # overdue, outside the window
]


@app.post("/dev/demo_reminders")
async def dev_demo_reminders(request: Request):
    """DRY_RUN only: three made-up users set up for the reminder job (and their reminder
    history cleared, so it can be run again). Then call POST /cron/reminders."""
    if not get_settings().dry_run:
        raise HTTPException(status_code=404)
    store = request.app.state.store
    now = datetime.now(timezone.utc)
    users = []
    for wa_id, language, hours_ago, rule_id, due_in in DEMO_REMINDER_USERS:
        user = await store.get_or_create_user(wa_id, "Demo")
        await store.set_language(user.id, language)
        await store.save_profile(user.id, demo.DEMO_PROFILE, True)
        tasks = await roadmap.build(store, user.id, demo.DEMO_PROFILE)
        for tk in tasks:
            await store.set_reminder_sent(user.id, tk["rule_id"], None)
            await store.set_due_date(user.id, tk["rule_id"], None)
        if rule_id:
            await store.set_due_date(user.id, rule_id, date.today() + timedelta(days=due_in))
        await store.touch_inbound(user.id, now - timedelta(hours=hours_ago))
        users.append({"wa_id": wa_id, "language": language, "last_message_hours_ago": hours_ago,
                      "due_step": rule_id, "due_in_days": due_in})
    return {"users": users}


@app.post("/dev/demo_change")
async def dev_demo_change(request: Request, source_id: str = "fssai_licensing_regs"):
    """DRY_RUN only: pretend an official source changed (a `source_changes` row with its
    affected steps, like `freshness.watch` makes), to try the "a rule changed" notices
    without downloads or LLM keys. Then call POST /cron/reminders."""
    if not get_settings().dry_run:
        raise HTTPException(status_code=404)
    from app.freshness.watch import affected_rules

    if source_id not in {src.id for src in get_sources()}:
        raise HTTPException(status_code=400, detail="unknown source_id")
    rules = affected_rules(source_id)
    change_id = await request.app.state.store.add_source_change(
        source_id, "changed", summary="(demo) simulated change", affected_rule_ids=rules)
    return {"change_id": change_id, "affected_rule_ids": rules}


@app.get("/dev/state")
async def dev_state(request: Request, wa_id: str):
    """DRY_RUN only: what the bot knows about a (fake) user. Used by scripts/chat.py."""
    if not get_settings().dry_run:
        raise HTTPException(status_code=404)
    from app.profile import service as profile_service

    store = request.app.state.store
    user = await store.get_or_create_user(wa_id)
    profile = await store.get_profile(user.id)
    return {
        "language": user.language,
        "profile": profile,
        "missing_fields": profile_service.missing_fields(profile),
        "profile_complete": profile_service.is_complete(profile),
        "tasks": [{"rule_id": tk["rule_id"], "status": tk["status"]}
                  for tk in await store.list_tasks(user.id)],
        "journey_link": roadmap.journey_link(get_settings().web_base_url, user.journey_token),
        "llm_providers": [p.name for p in getattr(request.app.state.llm, "providers", [])],
        "knowledge_base": {**await store.knowledge_stats(),
                           "search_on": request.app.state.embedder is not None},
    }
