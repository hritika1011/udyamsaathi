"""Phase 10: one message at a time per user, time limits, friendly errors, the demo
seed script and the secret scanner. Made-up numbers only (hard rule 6)."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app import pipeline
from app.config import get_settings
from app.db import MemoryStore
from app.main import app
from app.whatsapp.parser import InboundMessage
from app.whatsapp.sender import WhatsAppSender
from tests.fakes import FakeLLM

pytestmark = pytest.mark.anyio

WA = "910000000081"


def msg(n: int, wa_id: str = WA) -> InboundMessage:
    return InboundMessage(wa_message_id=f"wamid.hard{n}", wa_id=wa_id, type="text",
                          raw_type="text", text=f"message {n}")


def bodies(store, wa_id=WA):
    return [r["payload"]["text"]["body"] for r in store.outbox
            if r["wa_id"] == wa_id and r["payload"]["type"] == "text"]


# ------------------------------------------------------------------ one at a time

async def test_messages_from_one_user_run_one_at_a_time(monkeypatch):
    store, s = MemoryStore(), get_settings()
    sender = WhatsAppSender(s, store)
    running, max_running, order = 0, 0, []
    gate = asyncio.Event()

    async def slow(m, *args, **kwargs):
        nonlocal running, max_running
        running += 1
        max_running = max(max_running, running)
        order.append(m.text)
        await gate.wait()
        running -= 1

    monkeypatch.setattr(pipeline, "_handle", slow)
    tasks = [asyncio.create_task(pipeline.handle_inbound(msg(i), store, sender, s, FakeLLM()))
             for i in range(4)]
    await asyncio.sleep(0.05)
    # 1 running + USER_MAX_WAITING (1) waiting; the other two were turned away, told once.
    assert order == ["message 0"]
    assert bodies(store) == ["⏳ I'm still working on your last message. "
                             "Please send the next one after my reply."]
    gate.set()
    await asyncio.gather(*tasks)
    assert order == ["message 0", "message 1"] and max_running == 1
    # Nothing is left behind once she has no messages in flight.
    assert WA not in pipeline._user_locks and WA not in pipeline._pending
    assert WA not in pipeline._busy_told


async def test_other_users_are_not_blocked(monkeypatch):
    store, s = MemoryStore(), get_settings()
    sender = WhatsAppSender(s, store)
    gate, seen = asyncio.Event(), []

    async def handle(m, *args, **kwargs):
        seen.append(m.wa_id)
        if m.wa_id == WA:
            await gate.wait()

    monkeypatch.setattr(pipeline, "_handle", handle)
    slow = asyncio.create_task(pipeline.handle_inbound(msg(1), store, sender, s, FakeLLM()))
    await asyncio.sleep(0.01)
    await asyncio.wait_for(
        pipeline.handle_inbound(msg(2, "910000000082"), store, sender, s, FakeLLM()), 1)
    assert seen == [WA, "910000000082"]
    gate.set()
    await slow


async def test_slow_message_gets_took_too_long(monkeypatch, set_env):
    set_env(MESSAGE_TIMEOUT_SECONDS="0.05")
    store, s = MemoryStore(), get_settings()
    user = await store.get_or_create_user(WA)
    await store.set_language(user.id, "hi")

    async def stuck(*args, **kwargs):
        await asyncio.sleep(10)

    monkeypatch.setattr(pipeline, "_handle", stuck)
    await pipeline.handle_inbound(msg(1), store, WhatsAppSender(s, store), s, FakeLLM())
    assert bodies(store) == ["माफ़ कीजिए, जवाब तैयार करने में बहुत समय लग गया। कृपया फिर से भेजें।"]
    assert WA not in pipeline._user_locks


async def test_duplicate_check_failure_is_a_friendly_reply(monkeypatch):
    store, s = MemoryStore(), get_settings()

    async def broken(_id):
        raise RuntimeError("database down")

    monkeypatch.setattr(store, "mark_processed", broken)
    await pipeline.handle_inbound(msg(1), store, WhatsAppSender(s, store), s, FakeLLM())
    assert bodies(store) == ["Sorry, something went wrong. Please try again."]


async def test_safe_reply_never_raises(monkeypatch):
    store, s = MemoryStore(), get_settings()
    sender = WhatsAppSender(s, store)

    async def boom(*args):
        raise RuntimeError("network down")

    monkeypatch.setattr(sender, "send_text", boom)
    await pipeline._safe_reply(store, sender, WA, "try_again")  # no exception


def test_unexpected_error_is_a_friendly_500(monkeypatch):
    @app.get("/test_boom_phase10")
    async def boom():
        raise RuntimeError("secret internals")

    try:
        with TestClient(app, raise_server_exceptions=False) as c:
            r = c.get("/test_boom_phase10")
        assert r.status_code == 500
        assert r.json() == {"error": "Something went wrong. Please try again."}
        assert "secret internals" not in r.text
    finally:
        app.router.routes[:] = [rt for rt in app.router.routes
                                if getattr(rt, "path", "") != "/test_boom_phase10"]


# ------------------------------------------------------------------ reset + demo seed

async def test_reset_user_forgets_everything():
    from app import demo

    store = MemoryStore()
    user = await store.get_or_create_user(WA, "Demo")
    await demo.seed(store, user, "kn")
    await store.save_message(user.id, "user", "hi")
    cid = await store.add_source_change("fssai_licensing_regs", "changed",
                                        affected_rule_ids=["fssai_basic"])
    await store.add_change_notice(cid, user.id)
    old_token = (await store.get_or_create_user(WA)).journey_token

    fresh = await store.reset_user(user.id)
    assert fresh.id == user.id and fresh.language is None
    assert fresh.journey_token and fresh.journey_token != old_token
    assert await store.list_tasks(user.id) == []
    assert await store.get_profile(user.id) == {}
    assert await store.recent_messages(user.id, 10) == []
    assert await store.notified_user_ids(cid) == set()


async def test_seed_demo_script(capsys):
    from scripts import seed_demo

    store = MemoryStore()
    report = await seed_demo.run(store, WA, "kn", False, "https://web.example")
    assert "91XXXXXX0081" in report and WA not in report
    assert "1 of" in report and "https://web.example/j/" in report
    user = await store.get_or_create_user(WA)
    statuses = {tk["rule_id"]: tk["status"] for tk in await store.list_tasks(user.id)}
    assert statuses["udyam"] == "done" and statuses["fssai_basic"] == "in_progress"

    report = await seed_demo.run(store, WA, "kn", True, "https://web.example")
    assert "reset" in report
    assert await store.list_tasks(user.id) == []


async def test_seed_demo_needs_a_database_and_a_good_number(capsys, set_env):
    from scripts import seed_demo

    assert await seed_demo.main(["--wa-id", "abc"]) == 2
    set_env(DATABASE_URL="")
    assert await seed_demo.main(["--wa-id", "+91 00000 00081"]) == 1
    assert "DATABASE_URL" in capsys.readouterr().out


# ------------------------------------------------------------------ secret scanner

def test_scan_text_finds_secrets():
    from scripts import check_secrets as cs

    # Built by concatenation so the repo itself never contains a key-shaped string.
    google = "AI" + "za" + "x" * 35
    groq = "gs" + "k_" + "a1" * 15
    meta = "EA" + "A" + "b2" * 35
    found, _ = cs.scan_text(f"k = '{google}'\nother = '{groq}'\n{meta}")
    assert {"Google/Gemini API key", "Groq API key", "Meta (WhatsApp) access token"} <= set(found)
    found, _ = cs.scan_text("WA_APP_SECRET=" + "q" * 20 + "\nGEMINI_API_KEY=\n")
    assert found == ["WA_APP_SECRET=…"]
    db = "postgresql://user:" + "hunter22" + "@db.example:5432/x"
    assert "Database URL with a password" in cs.scan_text(db)[0]
    assert cs.scan_text("postgresql://user:<password>@host/db")[0] == []


def test_scan_text_phone_warnings():
    from scripts import check_secrets as cs

    real_looking = "91" + "9" + "123456780"
    assert cs.scan_text(f"to={real_looking}")[1] == ["9191…"]
    assert cs.scan_text("910000000081 919999999999 919876543210")[1] == []


def test_scan_files(tmp_path):
    from scripts import check_secrets as cs

    (tmp_path / "ok.py").write_text("x = 1\n")
    (tmp_path / "env.example").write_text("WA_ACCESS_TOKEN=put-your-token-here-please\n")
    (tmp_path / ".env").write_text("anything")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "lib.py").write_text("AI" + "za" + "y" * 35)
    (tmp_path / "bad.yml").write_text("token: " + "gs" + "k_" + "z" * 30)
    problems, _ = cs.scan(tmp_path)
    assert sorted(p.split(":")[0] for p in problems) == [".env", "bad.yml"]


def test_repo_has_no_secrets():
    from scripts import check_secrets as cs

    problems, _ = cs.scan()
    assert problems == []
