"""Phase 4: the roadmap service, the roadmap tools and the roadmap list message."""

from datetime import date, timedelta

import pytest

from app.agent import prompts, tools
from app.agent.loop import run_agent
from app.config import get_settings
from app.db import MemoryStore
from app.roadmap import service as roadmap
from app.rules import engine
from tests.conftest import load_payload
from tests.fakes import FakeLLM, calls
from tests.test_rules import BASE, CASES
from tests.test_webhook import choose_kannada, outbox, post, text_payload

pytestmark = pytest.mark.anyio

PICKLE_IDS = CASES["small pickle seller"][1]


async def make_ctx(profile=None, language="en"):
    store = MemoryStore()
    user = await store.get_or_create_user("910000000001", "Test User")
    user.language = language
    profile = dict(BASE if profile is None else profile)
    await store.save_profile(user.id, profile, True)
    ctx = tools.ToolContext(user=user, store=store, settings=get_settings(), profile=profile)
    return ctx, store, user


def ids(tasks):
    return [tk["rule_id"] for tk in tasks]


# ---------------------------------------------------------------- service

async def test_build_saves_tasks_in_order():
    ctx, store, user = await make_ctx()
    tasks = await roadmap.build(store, user.id, BASE, today=date(2026, 1, 1))
    assert ids(tasks) == PICKLE_IDS == ids(await store.list_tasks(user.id))
    assert [tk["position"] for tk in tasks] == list(range(1, len(tasks) + 1))
    assert all(tk["status"] == "todo" for tk in tasks)
    udyam = next(tk for tk in tasks if tk["rule_id"] == "udyam")
    days = engine.get_rule("udyam").due_in_days
    assert udyam["due_date"] == date(2026, 1, 1) + timedelta(days=days)
    assert next(tk for tk in tasks if tk["rule_id"] == "bookkeeping_basics")["due_date"] is None


async def test_build_twice_keeps_statuses_and_does_not_duplicate():
    ctx, store, user = await make_ctx()
    await roadmap.build(store, user.id, BASE, today=date(2026, 1, 1))
    await store.update_task(user.id, "udyam", "done", {"udyam_number": "UDYAM-XX-00-0000000"})
    await store.update_task(user.id, "fssai_basic", "in_progress")

    tasks = await roadmap.build(store, user.id, BASE, today=date(2026, 3, 1))

    assert ids(tasks) == PICKLE_IDS  # same tasks, no duplicates
    by_id = {tk["rule_id"]: tk for tk in tasks}
    assert by_id["udyam"]["status"] == "done"
    assert by_id["udyam"]["notes"] == {"udyam_number": "UDYAM-XX-00-0000000"}
    assert by_id["fssai_basic"]["status"] == "in_progress"
    assert by_id["fssai_basic"]["due_date"].month == 1  # first due date is kept


async def test_rebuild_removes_steps_that_no_longer_apply_unless_done():
    ctx, store, user = await make_ctx()
    await roadmap.build(store, user.id, BASE)
    await store.update_task(user.id, "fssai_basic", "done")

    # Sales grew: she needs the State Licence now.
    bigger = {**BASE, "monthly_sales_rs": 150000}
    tasks = await roadmap.build(store, user.id, bigger)
    assert "fssai_state" in ids(tasks)
    assert "fssai_basic" in ids(tasks)  # finished: stays in her history

    # She tells us she has Udyam now: the open udyam task goes away.
    has_udyam = {**bigger, "existing_registrations": ["udyam"]}
    tasks = await roadmap.build(store, user.id, has_udyam)
    assert "udyam" not in ids(tasks) and "udyam" not in ids(await store.list_tasks(user.id))


async def test_finished_step_that_no_longer_applies_keeps_its_place():
    ctx, store, user = await make_ctx()
    await roadmap.build(store, user.id, BASE)
    await store.update_task(user.id, "udyam", "done")

    tasks = await roadmap.build(store, user.id, {**BASE, "existing_registrations": ["udyam"]})

    assert ids(tasks) == PICKLE_IDS  # udyam still first, as it was
    assert [tk["position"] for tk in tasks] == list(range(1, len(tasks) + 1))


async def test_incomplete_profile_builds_nothing():
    ctx, store, user = await make_ctx()
    assert await roadmap.build(store, user.id, {"product": "soap"}) == []
    assert await store.list_tasks(user.id) == []


def test_progress_ignores_skipped():
    tasks = [{"status": s} for s in ("done", "done", "todo", "skipped", "in_progress")]
    assert roadmap.progress(tasks) == {"done": 2, "total": 4, "percent": 50}
    assert roadmap.progress([]) == {"done": 0, "total": 0, "percent": 0}


async def test_list_attachment_shows_next_open_steps_with_progress():
    ctx, store, user = await make_ctx(language="kn")
    await roadmap.build(store, user.id, BASE)
    await store.update_task(user.id, "udyam", "done")
    tasks = await store.list_tasks(user.id)

    att = roadmap.list_attachment(tasks, "kn", max_rows=10)

    assert att["type"] == "list"
    assert att["body"].startswith("📋 ನಿಮ್ಮ ಹಂತಗಳ ಯೋಜನೆ: 7 ರಲ್ಲಿ 1 ಹಂತ ಮುಗಿದಿದೆ (14%)")
    assert [r["id"] for r in att["rows"]] == [f"opt:task_{i}" for i in PICKLE_IDS[1:]]
    first = att["rows"][0]
    assert first["title"] == engine.get_rule("fssai_basic").title.kn
    assert first["description"] == "ನಿಯಮಗಳು · ಮಾಡಬೇಕು"


async def test_list_attachment_none_when_all_done():
    ctx, store, user = await make_ctx()
    await roadmap.build(store, user.id, BASE)
    for rid in PICKLE_IDS:
        await store.update_task(user.id, rid, "done")
    assert roadmap.list_attachment(await store.list_tasks(user.id), "en", 10) is None


# ---------------------------------------------------------------- tools

async def test_build_roadmap_tool_needs_complete_profile():
    ctx, *_ = await make_ctx(profile={"product": "soap"})
    result = await tools.dispatch(ctx, "build_roadmap", {})
    assert "not complete" in result["error"] and result["missing_fields"][0] == "category"


async def test_build_roadmap_tool_returns_steps_and_list():
    ctx, store, user = await make_ctx()
    result = await tools.dispatch(ctx, "build_roadmap", {})

    assert result["ok"] and [s["rule_id"] for s in result["steps"]] == PICKLE_IDS
    assert result["next_step"]["rule_id"] == "udyam"
    assert result["progress"] == {"done": 0, "total": 7, "percent": 0}
    assert "journey_link" not in result  # sent by send_journey_link (Phase 8)
    [att] = result["attachments"]
    assert att["type"] == "list" and att["rows"][0]["id"] == "opt:task_udyam"
    assert "ends_turn" not in result  # the agent still writes "your next step is ..."


async def test_get_roadmap_before_build_is_an_error():
    ctx, *_ = await make_ctx()
    assert "build_roadmap first" in (await tools.dispatch(ctx, "get_roadmap", {}))["error"]


@pytest.mark.parametrize("given", ["udyam", "task_udyam", "opt:task_udyam", " Udyam "])
async def test_get_task_details(given):
    ctx, *_ = await make_ctx(language="hi")
    await tools.dispatch(ctx, "build_roadmap", {})
    d = await tools.dispatch(ctx, "get_task_details", {"rule_id": given})

    rule = engine.get_rule("udyam")
    assert d["ok"] and d["rule_id"] == "udyam"
    assert d["title"] == rule.title.hi and d["what_and_why"] == rule.summary.hi
    assert d["docs_needed"][0] == "आधार कार्ड"
    assert d["portal_url"] == rule.portal_url and d["source_url"] == rule.source_url
    assert d["verified"] is False and d["kind"] == "legal requirement"
    assert d["in_her_roadmap"] and d["status"] == "todo"


async def test_task_details_lists_open_dependencies():
    profile = {**BASE, "has_pan": False}
    ctx, *_ = await make_ctx(profile=profile)
    await tools.dispatch(ctx, "build_roadmap", {})
    d = await tools.dispatch(ctx, "get_task_details", {"rule_id": "udyam"})
    assert d["do_first"] == ["pan"]
    await tools.dispatch(ctx, "mark_task", {"rule_id": "pan", "status": "done"})
    d = await tools.dispatch(ctx, "get_task_details", {"rule_id": "udyam"})
    assert d["do_first"] == []


async def test_unknown_task_details():
    ctx, *_ = await make_ctx()
    d = await tools.dispatch(ctx, "get_task_details", {"rule_id": "trade_licence_xyz"})
    assert "unknown step" in d["error"] and "udyam" in d["known_steps"]


async def test_mark_task_done_with_notes_updates_progress():
    ctx, store, user = await make_ctx()
    await tools.dispatch(ctx, "build_roadmap", {})
    r = await tools.dispatch(ctx, "mark_task", {
        "rule_id": "udyam", "status": "done",
        "notes": {"udyam_number": "UDYAM-XX-00-0000000"}})
    assert r["ok"] and r["task"]["status"] == "done"
    assert r["progress"]["done"] == 1 and r["next_step"]["rule_id"] == "fssai_basic"
    [task] = [tk for tk in await store.list_tasks(user.id) if tk["rule_id"] == "udyam"]
    assert task["notes"] == {"udyam_number": "UDYAM-XX-00-0000000"}


@pytest.mark.parametrize("notes", [
    {"aadhaar": "0000 0000 0000"},     # an Aadhaar-shaped number (fake digits)
    {"x": "my number is 000000000000"},
    {"pan": "AAAAA0000A"},             # a PAN-shaped value (fake)
])
async def test_mark_task_refuses_aadhaar_and_pan_numbers(notes):
    ctx, store, user = await make_ctx()
    await tools.dispatch(ctx, "build_roadmap", {})
    r = await tools.dispatch(ctx, "mark_task", {"rule_id": "udyam", "status": "done",
                                                "notes": notes})
    assert "Aadhaar or PAN" in r["error"]
    [task] = [tk for tk in await store.list_tasks(user.id) if tk["rule_id"] == "udyam"]
    assert task["status"] == "todo" and task["notes"] == {}


async def test_mark_task_allows_a_14_digit_fssai_number():
    ctx, *_ = await make_ctx()
    await tools.dispatch(ctx, "build_roadmap", {})
    r = await tools.dispatch(ctx, "mark_task", {"rule_id": "fssai_basic", "status": "done",
                                                "notes": {"fssai_number": "00000000000000"}})
    assert r["ok"] and r["notes"] == {"fssai_number": "00000000000000"}


@pytest.mark.parametrize("args,error", [
    ({"rule_id": "udyam", "status": "finished"}, "status must be one of"),
    ({"rule_id": "gst_check", "status": "done"}, "not in her roadmap"),
    ({"rule_id": "udyam", "status": "done", "notes": "text"}, "notes must be an object"),
])
async def test_mark_task_bad_args(args, error):
    ctx, *_ = await make_ctx()
    await tools.dispatch(ctx, "build_roadmap", {})
    assert error in (await tools.dispatch(ctx, "mark_task", args))["error"]


# ---------------------------------------------------------------- prompt + agent loop

async def test_prompt_asks_for_roadmap_then_shows_it():
    ctx, store, user = await make_ctx()
    assert "not built yet. Call build_roadmap" in prompts.build(user, BASE)
    tasks = await roadmap.build(store, user.id, BASE)
    system = prompts.build(user, BASE, roadmap_summary=roadmap.summary_for_prompt(tasks))
    assert "HER ROADMAP (already built)" in system
    assert "Open steps in order: udyam (todo), fssai_basic (todo)" in system
    # Hard rule 4: no thresholds or fees in the prompt.
    assert "1200000" not in system and "₹" not in system and "lakh" not in system


async def test_agent_builds_roadmap_and_then_replies():
    ctx, store, user = await make_ctx()
    llm = FakeLLM(calls(("build_roadmap", {})), "Your first step is Udyam registration.")

    result = await run_agent(ctx, "that's all", [], llm)

    assert result.text == "Your first step is Udyam registration."
    assert result.tools_used == ["build_roadmap"]
    assert [a["type"] for a in result.attachments] == ["list"]
    # The tool result reached the LLM without the attachment, and the next prompt has
    # the roadmap summary.
    tool_msg = llm.calls[1]["messages"][-1]["content"]
    assert "attachments" not in tool_msg and tool_msg["next_step"]["rule_id"] == "udyam"
    assert "HER ROADMAP (already built)" in llm.calls[1]["system"]


# ---------------------------------------------------------------- through the webhook

def complete_profile(client, profile=BASE):
    store = client.app.state.store
    user = store.users["910000000001"]
    store.profiles[user.id] = {"data": dict(profile), "is_complete": True}
    return user


def test_roadmap_is_sent_as_text_then_list(client, fake_llm):
    choose_kannada(client)
    complete_profile(client)
    fake_llm.script += [calls(("build_roadmap", {})), "ನಿಮ್ಮ ಮೊದಲ ಹಂತ: ಉದ್ಯಮ್ ನೋಂದಣಿ."]
    before = len(outbox(client))

    post(client, text_payload("ಅಷ್ಟೇ", "r-1"))

    new = outbox(client)[before:]
    assert [m["type"] for m in new] == ["text", "interactive"]
    assert new[0]["text"]["body"] == "ನಿಮ್ಮ ಮೊದಲ ಹಂತ: ಉದ್ಯಮ್ ನೋಂದಣಿ."
    lst = new[1]["interactive"]
    assert lst["type"] == "list" and lst["body"]["text"].startswith("📋 ನಿಮ್ಮ ಹಂತಗಳ ಯೋಜನೆ")
    rows = lst["action"]["sections"][0]["rows"]
    assert rows[0]["id"] == "opt:task_udyam" and len(rows) == len(PICKLE_IDS)
    state = client.get("/dev/state", params={"wa_id": "910000000001"}).json()
    assert [tk["rule_id"] for tk in state["tasks"]] == PICKLE_IDS


def test_tapping_a_roadmap_step_reaches_the_agent(client, fake_llm):
    choose_kannada(client)
    complete_profile(client)
    p = load_payload("button_reply")
    m = p["entry"][0]["changes"][0]["value"]["messages"][0]
    m["id"] = "r-tap"
    m["interactive"] = {"type": "list_reply",
                        "list_reply": {"id": "opt:task_udyam", "title": "ಉದ್ಯಮ್ ನೋಂದಣಿ"}}
    post(client, p)
    assert fake_llm.calls[-1]["messages"][-1]["content"] == \
        "ಉದ್ಯಮ್ ನೋಂದಣಿ [tapped option: task_udyam]"
