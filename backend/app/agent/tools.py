"""Tools the agent can call (plan §6.6): profile, questions, roadmap, knowledge base,
labels and listings, form datasheets and schemes.

Every tool returns a dict and never raises. A result may include:
- "attachments": things for the pipeline to send (buttons, lists, images, documents, text)
- "ends_turn": True when the tool already showed the user a question, so the agent
  stops and waits for her answer (this also saves an LLM call)
Both keys are removed before the result goes back to the LLM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Optional, get_args, get_origin

import httpx

from app.agent.llm import LLMUnavailable
from app.config import Settings
from app.content import label as label_mod
from app.content import listing as listing_mod
from app.content import vision
from app.db import Store, User
from app.forms import service as forms
from app.i18n.strings import t
from app.log import get_logger
from app.profile import service as profile_service
from app.rag import search as rag_search
from app.rag.embed import EmbedderError
from app.roadmap import service as roadmap
from app.rules import engine
from app.rules import schemes as schemes_mod
from app.whatsapp import media
from app.whatsapp.sender import BUTTON_TITLE_MAX, LIST_MAX_ROWS, MAX_BUTTONS, ROW_TITLE_MAX

log = get_logger(__name__)

OPTION_ID_PREFIX = "opt:"


@dataclass
class ToolContext:
    user: User
    store: Store
    settings: Settings
    profile: dict  # current profile data; update_profile keeps it up to date
    llm: Any = None       # for translating search queries (optional)
    embedder: Any = None  # for search_knowledge; None = knowledge base not set up
    # search_knowledge results seen in this turn (used to decide if the answer is cached)
    knowledge_results: list[dict] = field(default_factory=list)
    image: Optional[tuple[bytes, str]] = None  # a photo she sent in this message


# ---------------------------------------------------------------- schemas

def _schema_for(tp: Any) -> dict:
    origin = get_origin(tp)
    if origin is Literal:
        return {"type": "string", "enum": list(get_args(tp))}
    if origin is list:
        return {"type": "array", "items": _schema_for(get_args(tp)[0])}
    return {str: {"type": "string"}, int: {"type": "integer"},
            bool: {"type": "boolean"}}.get(tp, {"type": "string"})


def _profile_properties() -> dict:
    props = {}
    for name, f in profile_service.BusinessProfile.model_fields.items():
        inner = next(a for a in get_args(f.annotation) if a is not type(None))
        props[name] = {**_schema_for(inner), "description": profile_service.FIELD_GUIDE[name]}
    return props


_OPTION_SCHEMA = {
    "type": "object",
    "properties": {
        "value": {"type": "string",
                  "description": "short English value, e.g. a field value like 'food' or 'yes'"},
        "title": {"type": "string",
                  "description": "what she sees, in her language, max 20 characters"},
    },
    "required": ["value", "title"],
}

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "update_profile",
        "description": (
            "Save facts she told you about her business. Send only fields you learned or "
            "that changed. For list fields send the full updated list. Whenever you send "
            "`product`, always send `category` too (work it out from the product). Returns the fields "
            "still missing and any values that were rejected."
        ),
        "parameters": {"type": "object", "properties": _profile_properties()},
    },
    {
        "name": "ask_with_buttons",
        "description": (
            "Ask her ONE question with up to 3 tap-able buttons. Use it when the answer is a "
            "choice (yes/no, rural/urban, ...). The question is sent as the message, so don't "
            "repeat it in your text. After this, wait for her answer."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "the question, in her language"},
                "options": {"type": "array", "items": _OPTION_SCHEMA,
                            "description": "1 to 3 options"},
            },
            "required": ["question", "options"],
        },
    },
    {
        "name": "ask_with_list",
        "description": (
            "Ask her ONE question with a list of 4 to 10 options she can pick from. The "
            "question is sent as the message, so don't repeat it in your text. After this, "
            "wait for her answer."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "the question, in her language"},
                "button_text": {"type": "string",
                                "description": "label of the button that opens the list, "
                                               "in her language, max 20 characters"},
                "options": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "value": _OPTION_SCHEMA["properties"]["value"],
                            "title": {"type": "string",
                                      "description": "in her language, max 24 characters"},
                            "description": {"type": "string",
                                            "description": "optional, max 72 characters"},
                        },
                        "required": ["value", "title"],
                    },
                    "description": "up to 10 options",
                },
            },
            "required": ["question", "options"],
        },
    },
]

_RULE_ID_SCHEMA = {"type": "string",
                   "description": "the step's rule_id, e.g. 'udyam' (from the roadmap)"}

TOOL_SCHEMAS += [
    {
        "name": "build_roadmap",
        "description": (
            "Create or refresh her personal roadmap once the profile is complete (and again "
            "if her profile changes). The rules engine decides which steps apply; existing "
            "progress is kept. Shows her the list of next steps. Returns the steps in order."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_roadmap",
        "description": (
            "Show her the roadmap list again (when she asks what's next or to see her plan). "
            "Returns her steps with status and progress %."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_task_details",
        "description": (
            "Facts about one step: what it is and why, documents needed, official portal, "
            "source, whether our team has verified it, and when its official sources were "
            "last checked or changed. Use this before explaining any step or answering a "
            "question about it."
        ),
        "parameters": {"type": "object", "properties": {"rule_id": _RULE_ID_SCHEMA},
                       "required": ["rule_id"]},
    },
    {
        "name": "mark_task",
        "description": (
            "Update a step when she says she started, finished or wants to skip it. Notes "
            "can save details like a registration number she received (e.g. "
            "{\"udyam_number\": \"UDYAM-KR-00-0000000\"}). NEVER save Aadhaar or PAN numbers."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "rule_id": _RULE_ID_SCHEMA,
                "status": {"type": "string", "enum": list(roadmap.STATUSES)},
                "notes": {"type": "object", "description": "optional short facts to save"},
            },
            "required": ["rule_id", "status"],
        },
    },
]

TOOL_SCHEMAS += [
    {
        "name": "search_knowledge",
        "description": (
            "Search the official documents (FSSAI, Udyam, GST, Legal Metrology, MUDRA, "
            "PMEGP, Stand-Up India, ...) for facts about rules, licences, labels and "
            "schemes. Use it for any legal or regulatory question that get_task_details "
            "doesn't answer. Returns up to 4 passages with their source, checked_on date, "
            "review_status and stale flag. It explains rules; it never decides which steps "
            "apply to her (the roadmap does)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string",
                          "description": "a short search question IN ENGLISH, e.g. "
                                         "'what is FSSAI registration'"},
            },
            "required": ["query"],
        },
    },
]

_LABEL_FIELDS_SCHEMA = {
    "type": "object",
    "description": "label values she told you or confirmed (only these). Fields: "
                   + "; ".join(f"{k}: {v}" for k, v in label_mod.FIELD_GUIDE.items()),
    "properties": {k: ({"type": "array", "items": {"type": "string"}} if k == "ingredients"
                       else {"type": "number"} if k in ("net_quantity", "mrp_rs")
                       else {"type": "string", "description": v})
                   for k, v in label_mod.FIELD_GUIDE.items()},
}

TOOL_SCHEMAS += [
    {
        "name": "start_label",
        "description": (
            "Start her product label from the product photo she sent (this message or an "
            "earlier one). Reads the photo, saves what it suggests, and returns `from_photo` "
            "(tell her briefly what you read and ask her to confirm), `draft` and "
            "`missing_fields` (the mandatory fields still needed, decided by the rules). "
            "Only for the label step of her roadmap. Don't call it if the message already "
            "has its result."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "generate_label",
        "description": (
            "Save label values she gave or confirmed, and when nothing mandatory is missing, "
            "make the draft label and send it to her as a picture and a PDF. Call it after "
            "each answer: it returns `missing_fields` until the label is complete. NEVER "
            "invent values (price, dates, FSSAI number, address, contact)."
        ),
        "parameters": {"type": "object", "properties": {"fields": _LABEL_FIELDS_SCHEMA}},
    },
    {
        "name": "generate_listing",
        "description": (
            "Write an online listing (title, 5 bullet points, description, 10 keywords; in "
            "English and her language) for her product from her profile and label, and send "
            "it to her. Best after the label is made."
        ),
        "parameters": {
            "type": "object",
            "properties": {"marketplace": {
                "type": "string",
                "description": "e.g. 'Amazon', 'Flipkart', 'Meesho', 'ONDC', 'Instagram'; "
                               "default 'Amazon'"}},
        },
    },
]

TOOL_SCHEMAS += [
    {
        "name": "send_datasheet",
        "description": (
            "When she asks how to apply for a step that has a form (get_task_details says "
            "`datasheet_available`: Udyam, FSSAI Basic): sends her a PDF datasheet with "
            "each portal field filled from her profile (or what she will need) and tips, "
            "plus a message with the numbered steps and the portal link. Returns the steps. "
            "She fills in and submits the form herself."
        ),
        "parameters": {"type": "object", "properties": {"rule_id": _RULE_ID_SCHEMA},
                       "required": ["rule_id"]},
    },
    {
        "name": "match_schemes",
        "description": (
            "Government schemes (loans, subsidies) she MAY be eligible for. The rules "
            "decide which ones fit her profile; returns each scheme's facts (benefit, who "
            "can apply, documents, portal, source). Use it for any question about loans or "
            "schemes for her business."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "send_journey_link",
        "description": (
            "Send her the private link to her journey web page (her roadmap with "
            "progress, step details and documents). Only when she asks for a web page or "
            "a way to see her whole plan."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
]

TOOL_NAMES = {s["name"] for s in TOOL_SCHEMAS}
QUESTION_TOOLS = {"ask_with_buttons", "ask_with_list"}


# ---------------------------------------------------------------- helpers

def option_id(value: str, index: int) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", str(value).strip().lower()).strip("_")[:60]
    return OPTION_ID_PREFIX + (slug or str(index + 1))


def option_value(interactive_id: str) -> str | None:
    """'opt:food' → 'food'; anything else → None."""
    if interactive_id and interactive_id.startswith(OPTION_ID_PREFIX):
        return interactive_id[len(OPTION_ID_PREFIX):]
    return None


def _options_from_text(text: str) -> list[dict]:
    """Some models send options as code-like text: '{title: "Food", value: "food"}, {...}'.
    Read the titles and values out of it, so she never sees the code."""
    out = []
    for part in text.split("}"):
        found = dict(re.findall(r"""\b(title|value|description)[\\"']*\s*:\s*[\\"']*([^\\"'}]+)""",
                                part))
        if found.get("title", "").strip(" ,"):
            out.append({k: v.strip(" ,") for k, v in found.items()})
    return out


def _clean_options(options: Any) -> list[dict]:
    if isinstance(options, str):
        options = [options]
    if not isinstance(options, list):
        return []
    flat: list[Any] = []
    for o in options:
        if isinstance(o, str) and re.search(r"[{}]|\btitle\W*:", o):
            flat += _options_from_text(o)  # nothing readable = dropped, and the LLM is told
        else:
            flat.append(o)
    out = []
    for o in flat:
        if isinstance(o, str):
            o = {"value": o, "title": o}
        if isinstance(o, dict) and str(o.get("title") or "").strip():
            out.append({"value": str(o.get("value") or o["title"]),
                        "title": str(o["title"]).strip(),
                        "description": str(o.get("description") or "").strip()})
    return out


def _too_long(options: list[dict], limit: int) -> list[str]:
    return [o["title"] for o in options if len(o["title"]) > limit]


# ---------------------------------------------------------------- tools

async def _update_profile(ctx: ToolContext, args: dict) -> dict:
    patch = args.get("patch", args) if isinstance(args, dict) else args  # accept both shapes
    new_data, report = profile_service.apply_patch(ctx.profile, patch)
    complete = profile_service.is_complete(new_data)
    if report["updated"]:
        await ctx.store.save_profile(ctx.user.id, new_data, complete)
        ctx.profile.clear()
        ctx.profile.update(new_data)
    missing = report["missing_fields"]
    hint = {}
    if "category" in missing and new_data.get("product"):
        hint = {"do_now": "work out `category` from the product and call update_profile with it. "
                          "Ask her only if the product really doesn't tell you."}
    return {
        **hint,
        "ok": not report["errors"],
        "saved": report["updated"],
        "rejected": report["errors"],
        "missing_fields": missing,
        "profile_complete": complete,
    }


async def _ask_with_buttons(ctx: ToolContext, args: dict) -> dict:
    question = str(args.get("question") or "").strip()
    options = _clean_options(args.get("options"))
    if not question or not options:
        return {"error": "need a question and at least one option"}
    if len(options) > MAX_BUTTONS:
        # More than 3 choices: show a list instead of failing.
        return await _ask_with_list(ctx, {"question": question, "options": options})
    buttons = [(option_id(o["value"], i), o["title"]) for i, o in enumerate(options)]
    result: dict = {"ok": True, "shown_to_user": True, "ends_turn": True,
                    "attachments": [{"type": "buttons", "body": question, "buttons": buttons}]}
    if long := _too_long(options, BUTTON_TITLE_MAX):
        result["note"] = f"titles were cut to {BUTTON_TITLE_MAX} characters: {long}"
    return result


async def _ask_with_list(ctx: ToolContext, args: dict) -> dict:
    question = str(args.get("question") or "").strip()
    options = _clean_options(args.get("options"))
    if not question or not options:
        return {"error": "need a question and at least one option"}
    note = []
    if len(options) > LIST_MAX_ROWS:
        note.append(f"only the first {LIST_MAX_ROWS} options were shown")
        options = options[:LIST_MAX_ROWS]
    if long := _too_long(options, ROW_TITLE_MAX):
        note.append(f"titles were cut to {ROW_TITLE_MAX} characters: {long}")
    rows = [{"id": option_id(o["value"], i), "title": o["title"],
             "description": o["description"]} for i, o in enumerate(options)]
    button_text = str(args.get("button_text") or "").strip() or t("choose", ctx.user.language)
    result: dict = {"ok": True, "shown_to_user": True, "ends_turn": True,
                    "attachments": [{"type": "list", "body": question,
                                     "button_text": button_text, "rows": rows}]}
    if note:
        result["note"] = "; ".join(note)
    return result


def _clean_rule_id(value: Any) -> str:
    """Accept 'udyam', 'task_udyam' or 'opt:task_udyam'."""
    rule_id = str(value or "").strip().lower()
    rule_id = option_value(rule_id) or rule_id
    return rule_id.removeprefix(roadmap.LIST_ID_PREFIX)


def _roadmap_result(ctx: ToolContext, tasks: list[dict]) -> dict:
    lang = ctx.user.language
    result: dict = {
        "ok": True,
        "progress": roadmap.progress(tasks),
        "steps": [roadmap.task_view(tk, lang) for tk in tasks],
        "next_step": next((roadmap.task_view(tk, lang) for tk in roadmap.open_tasks(tasks)),
                          None),
    }
    if att := roadmap.list_attachment(tasks, lang, LIST_MAX_ROWS):
        result["attachments"] = [att]
        result["shown_to_user"] = "a list of her next steps with the progress line"
    return result


async def _build_roadmap(ctx: ToolContext, args: dict) -> dict:
    missing = profile_service.missing_fields(ctx.profile)
    if missing:
        return {"error": "the profile is not complete yet", "missing_fields": missing}
    tasks = await roadmap.build(ctx.store, ctx.user.id, ctx.profile)
    return _roadmap_result(ctx, tasks)


async def _get_roadmap(ctx: ToolContext, args: dict) -> dict:
    tasks = await ctx.store.list_tasks(ctx.user.id)
    if not tasks:
        return {"error": "no roadmap yet: build_roadmap first (needs a complete profile)",
                "missing_fields": profile_service.missing_fields(ctx.profile)}
    return _roadmap_result(ctx, tasks)


async def _get_task_details(ctx: ToolContext, args: dict) -> dict:
    rule_id = _clean_rule_id(args.get("rule_id"))
    rule = engine.get_rule(rule_id)
    if rule is None:
        return {"error": f"unknown step '{rule_id}'",
                "known_steps": [r.id for r in engine.get_rules()]}
    tasks = await ctx.store.list_tasks(ctx.user.id)
    task = next((tk for tk in tasks if tk["rule_id"] == rule_id), None)
    result = {"ok": True, **roadmap.details(rule, task, tasks, ctx.user.language)}
    if forms.get_form(rule_id):
        result["datasheet_available"] = True  # send_datasheet when she asks how to apply
    if rule.source_ids:
        result["official_sources"] = await _source_freshness(ctx, rule.source_ids)
        result["recently_updated"] = any(s.get("review_status") == "needs_review"
                                         for s in result["official_sources"])
    return result


async def _source_freshness(ctx: ToolContext, source_ids: list[str]) -> list[dict]:
    """When our watcher last checked each source, and whether it changed (Phase 5b)."""
    stored = {s["id"]: s for s in await ctx.store.list_sources()}
    out = []
    for sid in source_ids:
        row = stored.get(sid)
        if row is None:
            out.append({"source_id": sid, "in_knowledge_base": False})
            continue
        checked = row["last_checked_at"]
        out.append({
            "source_id": sid,
            "title": row["title"],
            "last_checked_at": checked.date().isoformat() if checked else None,
            "review_status": row["review_status"],
            "stale": rag_search.is_stale(checked, ctx.settings.source_stale_days),
        })
    return out


# Hard rule 6: never store full Aadhaar (12 digits) or PAN (ABCDE1234F) numbers.
_AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")
_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)
NOTE_MAX_CHARS = 200


def _clean_notes(notes: Any) -> tuple[dict, str | None]:
    if notes in (None, "", {}):
        return {}, None
    if not isinstance(notes, dict):
        return {}, "notes must be an object"
    clean = {}
    for key, value in notes.items():
        if not isinstance(value, (str, int, float, bool)):
            return {}, f"note '{key}' must be text or a number"
        text = str(value)
        if _AADHAAR_RE.search(text) or _PAN_RE.search(text):
            return {}, ("notes look like they contain an Aadhaar or PAN number; never save "
                        "those. Tell her not to share them here.")
        clean[str(key)[:40]] = value if not isinstance(value, str) else text[:NOTE_MAX_CHARS]
    return clean, None


async def _mark_task(ctx: ToolContext, args: dict) -> dict:
    rule_id = _clean_rule_id(args.get("rule_id"))
    status = str(args.get("status") or "").strip().lower()
    if status not in roadmap.STATUSES:
        return {"error": f"status must be one of {list(roadmap.STATUSES)}"}
    notes, problem = _clean_notes(args.get("notes"))
    if problem:
        return {"error": problem}
    task = await ctx.store.update_task(ctx.user.id, rule_id, status, notes)
    if task is None:
        return {"error": f"'{rule_id}' is not in her roadmap",
                "her_steps": [tk["rule_id"] for tk in await ctx.store.list_tasks(ctx.user.id)]}
    tasks = await ctx.store.list_tasks(ctx.user.id)
    lang = ctx.user.language
    return {"ok": True, "task": roadmap.task_view(task, lang), "notes": task["notes"],
            "progress": roadmap.progress(tasks),
            "next_step": next((roadmap.task_view(tk, lang)
                               for tk in roadmap.open_tasks(tasks)), None)}


QUERY_MAX_CHARS = 300


async def _search_knowledge(ctx: ToolContext, args: dict) -> dict:
    query = str(args.get("query") or "").strip()[:QUERY_MAX_CHARS]
    if not query:
        return {"error": "need a query"}
    no_kb = ("Answer only from get_task_details, or say you are not sure and point her "
             "to the official website.")
    if ctx.embedder is None:
        return {"error": "the knowledge base is not set up", "what_to_do": no_kb}
    try:
        found = await rag_search.search(query, ctx.store, ctx.embedder, ctx.settings,
                                        llm=ctx.llm)
    except EmbedderError as e:
        log.warning("search_knowledge failed: %s", e)
        return {"error": "the knowledge base is busy right now", "what_to_do": no_kb}
    results = found["results"]
    ctx.knowledge_results.extend(results)
    result: dict = {"ok": True, "query_used": found["query_used"], "results": results}
    if not results:
        result["note"] = "nothing found. " + no_kb
    return result


# ---------------------------------------------------------------- labels + listings

PHOTO_TIMEOUT_SECONDS = 20.0


async def _label_task(ctx: ToolContext) -> Optional[dict]:
    tasks = await ctx.store.list_tasks(ctx.user.id)
    return next((tk for tk in tasks if tk["rule_id"] == label_mod.LABEL_RULE_ID), None)


def _no_label_step(ctx: ToolContext) -> dict:
    if not profile_service.is_complete(ctx.profile):
        return {"error": "finish her profile and roadmap first; labels are a roadmap step",
                "missing_fields": profile_service.missing_fields(ctx.profile)}
    return {"error": "the label step is not in her roadmap (the rules decide which steps "
                     "apply), so don't make a label. Tell her kindly."}


async def _saved_photo(ctx: ToolContext, task: dict) -> Optional[tuple[bytes, str]]:
    """The last photo she sent, if it was saved to storage (see pipeline)."""
    url = (task.get("notes") or {}).get("label_photo_url")
    base = (ctx.settings.supabase_url or "").rstrip("/")
    if not url or not base or not url.startswith(base + "/"):
        return None
    try:
        async with httpx.AsyncClient(timeout=PHOTO_TIMEOUT_SECONDS) as client:
            resp = await client.get(url)
        resp.raise_for_status()
    except httpx.HTTPError as e:
        log.warning("Could not download the saved photo: %s", e)
        return None
    return resp.content, resp.headers.get("content-type", "image/jpeg").split(";")[0]


def _label_status(draft: dict, category: Optional[str]) -> dict:
    data = label_mod.from_draft(draft)
    missing = label_mod.check(data, category)
    return {"draft": data.model_dump(exclude_none=True), "missing_fields": missing,
            "how_to_ask": {f: label_mod.FIELD_GUIDE[f] for f in missing[:2]}}


async def _start_label(ctx: ToolContext, args: dict) -> dict:
    task = await _label_task(ctx)
    if task is None:
        return _no_label_step(ctx)
    image = ctx.image or await _saved_photo(ctx, task)
    if image is None:
        return {"error": "no photo", "what_to_do": "ask her to send a clear photo of the "
                "product (the front, with any old label)"}
    if ctx.llm is None:
        return {"error": "can't read photos right now"}
    try:
        found = await vision.extract(image[0], image[1], ctx.llm)
    except (vision.VisionError, LLMUnavailable) as e:
        log.warning("Photo could not be read: %s", e)
        return {"error": "the photo could not be read", "what_to_do": "ask her to send "
                "another clear photo, or just tell you the details"}
    draft = dict((task.get("notes") or {}).get("label") or {})
    suggested = {k: v for k, v in vision.suggested_fields(found).items() if not draft.get(k)}
    draft, rejected = label_mod.apply_patch(draft, suggested)
    status = "in_progress" if task["status"] == "todo" else None
    await ctx.store.update_task(ctx.user.id, task["rule_id"], status, {"label": draft})
    return {"ok": True, "from_photo": found,
            "saved_from_photo": [k for k in suggested if k not in rejected],
            "note": "values from the photo are guesses: confirm them with her",
            **_label_status(draft, ctx.profile.get("category"))}


async def _store_file(ctx: ToolContext, kind: str, title: str, filename: str,
                      data: bytes, mime: str) -> Optional[str]:
    """Upload to storage and add a `documents` row. None if storage isn't set up.

    In DRY_RUN without storage, the file is kept on this computer (see chat_page.py)."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    try:
        url = await media.upload_to_storage(f"documents/{ctx.user.id}/{stamp}-{filename}",
                                            data, mime, ctx.settings)
    except media.MediaError as e:
        log.warning("Could not save %s: %s", filename, e)
        return None
    if url is None and ctx.settings.dry_run:
        url = media.save_dry_run_document(data, filename, ctx.settings)
    if url:
        await ctx.store.add_document(ctx.user.id, kind, title, url)
    return url


async def _generate_label(ctx: ToolContext, args: dict) -> dict:
    task = await _label_task(ctx)
    if task is None:
        return _no_label_step(ctx)
    fields = args.get("fields", {}) if isinstance(args, dict) else {}
    draft = dict((task.get("notes") or {}).get("label") or {})
    draft, rejected = label_mod.apply_patch(draft, fields or {})
    status = "in_progress" if task["status"] == "todo" else None
    await ctx.store.update_task(ctx.user.id, task["rule_id"], status, {"label": draft})
    state = _label_status(draft, ctx.profile.get("category"))
    if rejected or state["missing_fields"]:
        return {"ok": False, "label_made": False, "rejected": rejected, **state}

    data = label_mod.from_draft(draft)
    rendered = label_mod.render(data, ctx.user.language)
    lang = ctx.user.language
    name = re.sub(r"[^a-z0-9]+", "-", (data.product_name or "label").lower()).strip("-")
    title = t("saved_label", lang, title=data.product_name)
    await _store_file(ctx, "label_png", title, f"{name}-label.png", rendered.png, "image/png")
    await _store_file(ctx, "label_pdf", title, f"{name}-label.pdf", rendered.pdf,
                      "application/pdf")
    rule = engine.get_rule(label_mod.LABEL_RULE_ID)
    return {
        "ok": True, "label_made": True,
        "shown_to_user": "the draft label as a picture and as a PDF",
        "label": state["draft"],
        "tell_her": "it's a draft: check every detail before printing"
                    + ("" if rule and rule.verified else
                       "; our team hasn't verified the label rules yet, so check them on "
                       "the official site"),
        "next": "offer to write an online listing (generate_listing)",
        "attachments": [
            {"type": "image", "data": rendered.png, "mime": "image/png",
             "filename": f"{name}-label.png", "caption": t("label_image_caption", lang)},
            {"type": "document", "data": rendered.pdf, "mime": "application/pdf",
             "filename": f"{name}-label.pdf", "caption": t("label_pdf_caption", lang)},
        ],
    }


async def _generate_listing(ctx: ToolContext, args: dict) -> dict:
    marketplace = str(args.get("marketplace") or "Amazon").strip()[:30] or "Amazon"
    if ctx.llm is None:
        return {"error": "can't write a listing right now"}
    task = await _label_task(ctx)
    draft = dict(((task or {}).get("notes") or {}).get("label") or {})
    try:
        result = await listing_mod.generate(ctx.profile, draft, marketplace,
                                            ctx.user.language, ctx.llm)
    except listing_mod.ListingError as e:
        return {"error": str(e), "what_to_do": "ask her what the product is called"}
    except LLMUnavailable:
        return {"error": "can't write a listing right now; try again later"}
    text = listing_mod.as_text(result, marketplace, ctx.user.language)
    await _store_file(ctx, "listing", t("saved_listing", ctx.user.language, title=result.title[:60]), "listing.txt",
                      text.encode("utf-8"), "text/plain")
    return {"ok": True, "shown_to_user": "the full listing as a message",
            "listing": result.model_dump(), "tell_her": "she can copy it into the seller app",
            "attachments": [{"type": "text", "body": text}]}


# ---------------------------------------------------------------- forms + schemes

async def _send_datasheet(ctx: ToolContext, args: dict) -> dict:
    rule_id = _clean_rule_id(args.get("rule_id"))
    form = forms.get_form(rule_id)
    if form is None:
        return {"error": f"there is no datasheet for '{rule_id}'",
                "datasheets": [f.rule_id for f in forms.get_forms()],
                "what_to_do": "explain the step with get_task_details instead"}
    tasks = await ctx.store.list_tasks(ctx.user.id)
    task = next((tk for tk in tasks if tk["rule_id"] == rule_id), None)
    if task is None:
        if not profile_service.is_complete(ctx.profile):
            return {"error": "finish her profile and roadmap first",
                    "missing_fields": profile_service.missing_fields(ctx.profile)}
        return {"error": f"'{rule_id}' is not in her roadmap (the rules decide which "
                         "steps apply), so don't send this form. Tell her kindly.",
                "her_steps": [tk["rule_id"] for tk in tasks]}
    lang = ctx.user.language
    rendered = forms.render(form, ctx.profile, lang)
    fname = forms.filename(form)
    title = form.title.get(lang)
    await _store_file(ctx, "datasheet", t("saved_datasheet", lang, title=title), fname,
                      rendered.pdf, "application/pdf")
    if task["status"] == "todo":
        await ctx.store.update_task(ctx.user.id, rule_id, "in_progress", {})
    rows = forms.rows_for(form, ctx.profile, lang)
    return {
        "ok": True,
        "shown_to_user": "a message with the numbered steps and the portal link, and the "
                         "datasheet PDF: don't repeat the steps",
        "steps": forms.steps_for(form, lang),
        "portal_url": form.portal_url,
        "still_needed": [r.label for r in rows if not r.value and not r.private][:6],
        "verified": form.verified,
        "source_title": form.source_title,
        "checked_on": form.checked_on.isoformat() if form.checked_on else None,
        "official_sources": await _source_freshness(ctx, form.source_ids),
        "tell_her": "she fills in and submits the form herself on the portal; ID numbers "
                    "(Aadhaar, PAN, bank) she types only on the portal, never here",
        "attachments": [
            {"type": "text", "body": forms.steps_text(form, lang)},
            {"type": "document", "data": rendered.pdf, "mime": "application/pdf",
             "filename": fname, "caption": t("datasheet_caption", lang, title=title)},
        ],
    }


async def _match_schemes(ctx: ToolContext, args: dict) -> dict:
    if not profile_service.is_complete(ctx.profile):
        return {"error": "finish her profile first; then the rules can check schemes",
                "missing_fields": profile_service.missing_fields(ctx.profile)}
    lang = ctx.user.language
    found = schemes_mod.match(ctx.profile)
    tasks = await ctx.store.list_tasks(ctx.user.id)
    udyam_done = ("udyam" in (ctx.profile.get("existing_registrations") or [])
                  or any(tk["rule_id"] == "udyam" and tk["status"] == "done" for tk in tasks))
    out = []
    for s in found:
        out.append({
            "id": s.id, "title": s.title.get(lang), "summary": s.summary.get(lang),
            "benefit": s.benefit.get(lang), "who_can_apply": s.who_can_apply.get(lang),
            "documents": [t(f"doc_{d}", lang) for d in s.docs_needed],
            "portal_url": s.portal_url, "source_title": s.source_title,
            "verified": s.verified,
            "checked_on": s.checked_on.isoformat() if s.checked_on else None,
            "official_sources": await _source_freshness(ctx, s.source_ids),
        })
    return {
        "ok": True, "schemes": out, "udyam_done": udyam_done,
        "note": "these are schemes she MAY be eligible for: the bank or agency decides. "
                "Explain at most 3, best fit first, and ask her to check `who_can_apply`."
                + ("" if udyam_done else " Most loans are easier with Udyam registration "
                   "first: suggest it."),
    }


async def _send_journey_link(ctx: ToolContext, args: dict) -> dict:
    if not await ctx.store.list_tasks(ctx.user.id):
        return {"error": "she has no roadmap yet, so the page would be empty",
                "what_to_do": "finish her profile and build_roadmap first"}
    link = roadmap.journey_link(ctx.settings.web_base_url, ctx.user.journey_token)
    return {
        "ok": True,
        "shown_to_user": "a message with the link: don't repeat the link",
        "tell_her": "the page shows her plan and progress; the link is private",
        "attachments": [{"type": "text",
                         "body": t("journey_link_message", ctx.user.language, link=link)}],
    }


_HANDLERS = {
    "update_profile": _update_profile,
    "ask_with_buttons": _ask_with_buttons,
    "ask_with_list": _ask_with_list,
    "build_roadmap": _build_roadmap,
    "get_roadmap": _get_roadmap,
    "get_task_details": _get_task_details,
    "mark_task": _mark_task,
    "search_knowledge": _search_knowledge,
    "start_label": _start_label,
    "generate_label": _generate_label,
    "generate_listing": _generate_listing,
    "send_datasheet": _send_datasheet,
    "match_schemes": _match_schemes,
    "send_journey_link": _send_journey_link,
}


async def dispatch(ctx: ToolContext, name: str, args: Any) -> dict:
    """Run a tool. Never raises: problems come back as {"error": ...} for the LLM."""
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"error": f"unknown tool '{name}'"}
    if not isinstance(args, dict):
        return {"error": "arguments must be an object"}
    try:
        return await handler(ctx, args)
    except Exception as e:  # a tool bug must not kill the conversation
        log.exception("Tool %s failed", name)
        return {"error": f"tool failed: {type(e).__name__}"}
