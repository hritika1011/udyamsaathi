import httpx
import pytest
import respx

from app.config import get_settings
from app.db import MemoryStore
from app.whatsapp.sender import (
    WhatsAppError, WhatsAppSender, build_buttons_payload, build_list_payload,
    build_text_payload, clip,
)

GRAPH_MESSAGES = "https://graph.facebook.com/v21.0/123456789/messages"
GRAPH_MEDIA = "https://graph.facebook.com/v21.0/123456789/media"


# ---------- limits ----------

def test_clip():
    assert clip("hello", 10) == "hello"
    assert clip("hello world", 6) == "hello…"
    assert len(clip("x" * 5000, 4096)) == 4096
    assert clip(None, 5) == ""


def test_text_is_truncated():
    p = build_text_payload("91", "a" * 5000)
    assert len(p["text"]["body"]) == 4096


def test_buttons_limits():
    p = build_buttons_payload("91", "b" * 2000, [
        ("a", "A very long button title indeed"), ("a", "Two"), ("c", "Three"), ("d", "Four")])
    buttons = p["interactive"]["action"]["buttons"]
    assert len(buttons) == 3                                  # max 3
    assert all(len(b["reply"]["title"]) <= 20 for b in buttons)
    ids = [b["reply"]["id"] for b in buttons]
    assert len(set(ids)) == 3                                 # ids made unique
    assert len(p["interactive"]["body"]["text"]) == 1024


def test_buttons_need_at_least_one():
    with pytest.raises(ValueError):
        build_buttons_payload("91", "hi", [])


def test_list_limits():
    rows = [{"id": f"r{i}", "title": "T" * 40, "description": "D" * 100} for i in range(15)]
    p = build_list_payload("91", "Pick one", "A very long button label", rows,
                           section_title="S" * 40)
    action = p["interactive"]["action"]
    built = action["sections"][0]["rows"]
    assert len(built) == 10
    assert all(len(r["title"]) <= 24 and len(r["description"]) <= 72 for r in built)
    assert len(action["button"]) <= 20
    assert len(action["sections"][0]["title"]) <= 24


# ---------- dry run ----------

@pytest.mark.anyio
async def test_dry_run_writes_outbox_and_sends_nothing():
    store = MemoryStore()
    sender = WhatsAppSender(get_settings(), store)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(GRAPH_MESSAGES)
        await sender.send_text("910000000001", "hi")
        await sender.send_document("910000000001", b"%PDF-1.4", "label.pdf")
    assert not route.called
    assert [r["payload"]["type"] for r in store.outbox] == ["text", "document"]
    assert store.outbox[1]["payload"]["document"]["filename"] == "label.pdf"


# ---------- real mode ----------

@pytest.mark.anyio
async def test_real_send_posts_to_graph(set_env):
    s = set_env(DRY_RUN="false")
    sender = WhatsAppSender(s, MemoryStore())
    with respx.mock() as mock:
        route = mock.post(GRAPH_MESSAGES).mock(
            return_value=httpx.Response(200, json={"messages": [{"id": "wamid.X"}]}))
        result = await sender.send_text("910000000001", "hello")
    assert result["messages"][0]["id"] == "wamid.X"
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer test-access-token"
    assert b'"body":"hello"' in req.content.replace(b" ", b"")


@pytest.mark.anyio
async def test_real_send_retries_once_on_server_error(set_env, monkeypatch):
    s = set_env(DRY_RUN="false")
    monkeypatch.setattr("app.whatsapp.sender.asyncio.sleep", _no_sleep)
    sender = WhatsAppSender(s, MemoryStore())
    with respx.mock() as mock:
        route = mock.post(GRAPH_MESSAGES).mock(side_effect=[
            httpx.Response(500), httpx.Response(200, json={"ok": 1})])
        await sender.send_text("91", "x")
    assert route.call_count == 2


@pytest.mark.anyio
async def test_real_send_raises_on_client_error(set_env):
    s = set_env(DRY_RUN="false")
    sender = WhatsAppSender(s, MemoryStore())
    with respx.mock() as mock:
        mock.post(GRAPH_MESSAGES).mock(return_value=httpx.Response(400, json={"error": {}}))
        with pytest.raises(WhatsAppError):
            await sender.send_text("91", "x")


@pytest.mark.anyio
async def test_real_media_is_uploaded_then_sent_by_id(set_env):
    s = set_env(DRY_RUN="false")
    sender = WhatsAppSender(s, MemoryStore())
    with respx.mock() as mock:
        mock.post(GRAPH_MEDIA).mock(return_value=httpx.Response(200, json={"id": "MEDIA42"}))
        send = mock.post(GRAPH_MESSAGES).mock(return_value=httpx.Response(200, json={}))
        await sender.send_audio("91", b"OggS...", "audio/ogg")
    assert b'"id":"MEDIA42"' in send.calls.last.request.content.replace(b" ", b"")


async def _no_sleep(_):
    return None
