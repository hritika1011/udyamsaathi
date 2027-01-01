"""Phase 9: reminders and "a rule changed" notices. Time is frozen: every run gets `now`."""

from datetime import date, datetime, timedelta, timezone

import json
import logging

import httpx
import pytest
import respx

from app.config import get_settings
from app.db import MemoryStore
from app.log import mask_phone
from app.demo import DEMO_PROFILE
from app.reminders import service
from app.roadmap import service as roadmap
from app.whatsapp.sender import WhatsAppSender, build_template_payload

pytestmark = pytest.mark.anyio

NOW = datetime(2027, 3, 10, 4, 0, tzinfo=timezone.utc)  # 09:30 IST
TODAY = date(2027, 3, 10)
WA = "910000000071"  # made-up numbers only (hard rule 6)


async def make_user(store, wa_id=WA, *, language="en", hours_ago=None, due=None):
    """A user with the demo roadmap. `due` = {rule_id: days from TODAY}; other steps have no
    due date. `hours_ago` = when she last wrote (None = never)."""
    user = await store.get_or_create_user(wa_id, "Demo")
    await store.set_language(user.id, language)
    await store.save_profile(user.id, DEMO_PROFILE, True)
    for tk in await roadmap.build(store, user.id, DEMO_PROFILE, today=TODAY):
        await store.set_due_date(user.id, tk["rule_id"], None)
    for rule_id, days in (due or {}).items():
        await store.set_due_date(user.id, rule_id, TODAY + timedelta(days=days))
    if hours_ago is not None:
        await store.touch_inbound(user.id, NOW - timedelta(hours=hours_ago))
    return user


def run(store, now=NOW):
    s = get_settings()  # change settings with the set_env fixture first
    return service.run(store, WhatsAppSender(s, store), s, now=now)


def sent(store, wa_id=WA):
    return [r["payload"] for r in store.outbox if r["wa_id"] == wa_id]


# ------------------------------------------------------------------ reminders

async def test_inside_window_sends_free_text():
    store = MemoryStore()
    user = await make_user(store, hours_ago=2, due={"fssai_basic": 2})
    report = await run(store)
    assert report["reminders"] == {"text": 1}
    [msg] = sent(store)
    assert msg["type"] == "text"
    assert "FSSAI" in msg["text"]["body"] and "12-03-2027" in msg["text"]["body"]
    task = next(tk for tk in await store.list_tasks(user.id) if tk["rule_id"] == "fssai_basic")
    assert task["reminder_sent_at"] == NOW
    # Saved in her history, so the agent knows what she's replying to.
    assert store.messages[-1]["role"] == "assistant"
    assert store.messages[-1]["meta"] == {"kind": "reminder", "via": "text"}


async def test_in_her_language_and_overdue():
    store = MemoryStore()
    await make_user(store, language="kn", hours_ago=1, due={"udyam": -3})
    await run(store)
    body = sent(store)[0]["text"]["body"]
    assert "ಕೊನೆಯ ದಿನಾಂಕ 07-03-2027 ಆಗಿತ್ತು" in body


async def test_outside_window_without_template_is_skipped(caplog):
    caplog.set_level(logging.INFO, logger="app.reminders.service")
    store = MemoryStore()
    user = await make_user(store, hours_ago=30, due={"fssai_basic": 1})
    report = await run(store)
    assert report["reminders"] == {"no_template": 1}
    assert sent(store) == []
    assert all(tk["reminder_sent_at"] is None for tk in await store.list_tasks(user.id))
    lines = [mask_phone(r.getMessage()) for r in caplog.records]  # as MaskingFormatter does
    assert any("WA_REMINDER_TEMPLATE" in line and "91XXXXXX0071" in line for line in lines)


async def test_outside_window_with_template(set_env):
    store = MemoryStore()
    await make_user(store, language="hi", hours_ago=30, due={"fssai_basic": 1})
    set_env(WA_REMINDER_TEMPLATE="udyam_reminder")
    report = await run(store)
    assert report["reminders"] == {"template": 1}
    [msg] = sent(store)
    assert msg["type"] == "template"
    assert msg["template"]["name"] == "udyam_reminder"
    assert msg["template"]["language"] == {"code": "hi"}
    [param] = msg["template"]["components"][0]["parameters"]
    assert "11-03-2027" in param["text"] and "\n" not in param["text"]


async def test_window_has_a_safety_margin():
    store = MemoryStore()
    await make_user(store, hours_ago=23.8, due={"fssai_basic": 1})
    assert (await run(store))["reminders"] == {"no_template": 1}


async def test_second_run_within_24_hours_sends_nothing():
    store = MemoryStore()
    await make_user(store, hours_ago=1, due={"fssai_basic": 1, "udyam": 2})
    assert (await run(store))["reminders"] == {"text": 1}
    report = await run(store, now=NOW + timedelta(hours=20))
    assert report["reminders"] == {"recent": 1}
    assert len(sent(store)) == 1


async def test_next_day_reminds_the_other_step_and_repeats_later():
    store = MemoryStore()
    user = await make_user(store, hours_ago=1, due={"udyam": 1, "fssai_basic": 2})
    await run(store)
    await store.touch_inbound(user.id, NOW + timedelta(hours=24))
    await run(store, now=NOW + timedelta(hours=25))
    bodies = [m["text"]["body"] for m in sent(store)]
    assert "Udyam" in bodies[0] and "FSSAI" in bodies[1]
    # Both reminded recently: nothing on day 3; udyam again after REMINDER_REPEAT_DAYS.
    await store.touch_inbound(user.id, NOW + timedelta(hours=48))
    assert (await run(store, now=NOW + timedelta(hours=49)))["reminders"] == {"nothing_due": 1}
    await store.touch_inbound(user.id, NOW + timedelta(days=3, hours=1))
    await run(store, now=NOW + timedelta(days=3, hours=2))
    assert "Udyam" in sent(store)[-1]["text"]["body"]


async def test_inactive_user_gets_next_step_nudge(set_env):
    store = MemoryStore()
    user = await make_user(store, hours_ago=24 * 5)
    await store.update_task(user.id, "udyam", "done")
    set_env(WA_REMINDER_TEMPLATE="udyam_reminder")
    report = await run(store)
    assert report["reminders"] == {"template": 1}
    param = sent(store)[0]["template"]["components"][0]["parameters"][0]["text"]
    assert "FSSAI" in param  # her first open step


async def test_nothing_due_and_active_means_no_message():
    store = MemoryStore()
    await make_user(store, hours_ago=5, due={"fssai_basic": 20})
    assert (await run(store))["reminders"] == {"nothing_due": 1}
    assert sent(store) == []


async def test_done_and_skipped_steps_and_finished_users_get_nothing():
    store = MemoryStore()
    user = await make_user(store, hours_ago=1, due={"udyam": 1, "fssai_basic": 1})
    await store.update_task(user.id, "udyam", "done")
    await store.update_task(user.id, "fssai_basic", "skipped")
    assert (await run(store))["reminders"] == {"nothing_due": 1}
    for tk in await store.list_tasks(user.id):
        await store.update_task(user.id, tk["rule_id"], "done")
    assert (await run(store))["reminders"] == {}


async def test_failed_send_is_counted_and_retried_next_time(monkeypatch):
    store = MemoryStore()
    user = await make_user(store, hours_ago=1, due={"fssai_basic": 1})

    async def boom(self, to, body):
        raise RuntimeError("network down")

    monkeypatch.setattr(WhatsAppSender, "send_text", boom)
    assert (await run(store))["reminders"] == {"failed": 1}
    assert all(tk["reminder_sent_at"] is None for tk in await store.list_tasks(user.id))


async def test_real_template_send_goes_to_graph_api(set_env):
    store = MemoryStore()
    await make_user(store, hours_ago=30, due={"fssai_basic": 1})
    set_env(DRY_RUN="false", WA_REMINDER_TEMPLATE="udyam_reminder")
    with respx.mock(assert_all_called=True) as mock:
        route = mock.post("https://graph.facebook.com/v21.0/123456789/messages").mock(
            return_value=httpx.Response(200, json={"messages": [{"id": "wamid.X"}]}))
        report = await run(store)
    assert report["reminders"] == {"template": 1}
    body = json.loads(route.calls[0].request.content)
    assert body["type"] == "template" and body["to"] == WA


def test_template_payload_cleans_params():
    p = build_template_payload("910000000071", "x", "en", ["a\n\nb\t  c     d"])
    assert p["template"]["components"][0]["parameters"][0]["text"] == "a b c d"
    assert "components" not in build_template_payload("910000000071", "x", "en", [])["template"]


# ------------------------------------------------------------------ rule-change notices

async def add_change(store, rules, kind="changed", created=NOW):
    cid = await store.add_source_change("fssai_licensing_regs", kind, affected_rule_ids=rules)
    store.changes[-1]["created_at"] = created
    return cid


async def test_rule_change_notice_once_per_user():
    store = MemoryStore()
    await make_user(store, hours_ago=1)  # nothing due: only the notice
    other = await make_user(store, "910000000072", hours_ago=1)
    await store.delete_tasks(other.id, ["fssai_basic"])  # not affected
    cid = await add_change(store, ["fssai_basic", "scheme:pmfme"])
    report = await run(store)
    assert report["notices"] == {"text": 1, "changes_closed": 1}
    body = sent(store)[0]["text"]["body"]
    assert body.startswith("📢") and "FSSAI" in body
    assert sent(store, "910000000072") == []
    assert store.changes[-1]["users_notified_at"] is not None
    assert await store.notified_user_ids(cid) == {store.users[WA].id}
    assert (await run(store, now=NOW + timedelta(days=2)))["notices"] == {}
    assert len(sent(store)) == 1


async def test_notice_waits_for_users_outside_the_window():
    store = MemoryStore()
    user = await make_user(store, hours_ago=30)
    await add_change(store, ["fssai_basic"])
    assert (await run(store))["notices"] == {"no_template": 1}
    assert store.changes[-1]["users_notified_at"] is None
    # She writes again: the next run tells her, and the change is closed.
    await store.touch_inbound(user.id, NOW + timedelta(days=1))
    report = await run(store, now=NOW + timedelta(days=1, hours=1))
    assert report["notices"] == {"text": 1, "changes_closed": 1}


async def test_notice_gives_up_after_rule_notice_days():
    store = MemoryStore()
    await make_user(store, hours_ago=30)
    await add_change(store, ["fssai_basic"], created=NOW - timedelta(days=15))
    assert (await run(store))["notices"] == {"no_template": 1, "changes_closed": 1}
    assert store.changes[-1]["users_notified_at"] is not None


async def test_notice_offers_a_new_label_and_matches_forms():
    store = MemoryStore()
    user = await make_user(store, language="hi", hours_ago=1)
    await store.update_task(user.id, "create_label", "done", {"label": {"product_name": "X"}})
    await store.delete_tasks(user.id, ["fssai_basic"])
    await add_change(store, ["create_label"])
    await run(store)
    body = sent(store)[0]["text"]["body"]
    assert "नया लेबल" in body
    # A datasheet change ("form:<rule_id>") reaches users with that step.
    other = await make_user(store, "910000000073", hours_ago=1)
    await add_change(store, ["form:udyam"])
    await run(store)
    assert "Udyam" in sent(store, "910000000073")[0]["text"]["body"]
    assert other.id in await store.notified_user_ids(store.changes[-1]["id"])


async def test_other_change_kinds_and_skipped_steps_are_ignored():
    store = MemoryStore()
    user = await make_user(store, hours_ago=1)
    await store.update_task(user.id, "fssai_basic", "skipped")
    await add_change(store, ["udyam"], kind="unreachable")
    await add_change(store, ["fssai_basic"])
    report = await run(store)
    assert report["notices"] == {"changes_closed": 1}
    assert sent(store) == []


# ------------------------------------------------------------------ the endpoint

def test_cron_endpoint_secret(client, set_env):
    set_env(CRON_SECRET="")
    assert client.post("/cron/reminders").status_code == 401
    assert client.post("/cron/reminders", headers={"X-Cron-Secret": ""}).status_code == 401
    set_env(CRON_SECRET="change-me")
    assert client.post("/cron/reminders",
                       headers={"X-Cron-Secret": "change-me"}).status_code == 401
    set_env(CRON_SECRET="test-cron-secret")
    assert client.post("/cron/reminders").status_code == 401
    assert client.post("/cron/reminders",
                       headers={"X-Cron-Secret": "wrong"}).status_code == 401
    ok = client.post("/cron/reminders", headers={"X-Cron-Secret": "test-cron-secret"})
    assert ok.status_code == 200
    assert ok.json() == {"reminders": {}, "notices": {}}


def test_demo_reminders_then_cron(client, set_env):
    set_env(CRON_SECRET="test-cron-secret")
    headers = {"X-Cron-Secret": "test-cron-secret"}
    assert len(client.post("/dev/demo_reminders").json()["users"]) == 3
    first = client.post("/cron/reminders", headers=headers).json()
    assert first["reminders"] == {"text": 1, "no_template": 2}
    out = client.get("/dev/outbox", params={"wa_id": "910000000094"}).json()
    assert out[-1]["payload"]["type"] == "text"
    assert client.post("/cron/reminders", headers=headers).json()["reminders"] == {
        "recent": 1, "no_template": 2}
    # The demo can be run again from the start.
    client.post("/dev/demo_reminders")
    assert client.post("/cron/reminders", headers=headers).json()["reminders"]["text"] == 1


def test_demo_reminders_only_in_dry_run(client, set_env):
    set_env(DRY_RUN="false")
    assert client.post("/dev/demo_reminders").status_code == 404


def test_demo_change_sends_notices(client, set_env):
    set_env(CRON_SECRET="test-cron-secret")
    headers = {"X-Cron-Secret": "test-cron-secret"}
    client.post("/dev/demo_reminders")
    change = client.post("/dev/demo_change", params={"source_id": "fssai_licensing_regs"})
    assert "fssai_basic" in change.json()["affected_rule_ids"]
    notices = client.post("/cron/reminders", headers=headers).json()["notices"]
    assert notices == {"text": 1, "no_template": 2}  # only one demo user is in the window
    body = client.get("/dev/outbox", params={"wa_id": "910000000094"}).json()[-1]
    assert body["payload"]["text"]["body"].startswith("📢")
    assert client.post("/dev/demo_change", params={"source_id": "nope"}).status_code == 400
