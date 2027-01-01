"""Phase 8: the journey page API (GET /api/journey/{token}) and send_journey_link."""

from datetime import date

import pymupdf
import pytest

from app.agent import tools
from app.config import get_settings
from app.db import MemoryStore, User
from app.journey import api
from app.rules import engine
from tests.fakes import calls
from tests.test_forms_schemes import FAKE_AADHAAR, NAMED
from tests.test_roadmap import complete_profile
from tests.test_webhook import choose_kannada, outbox, post, text_payload

WA_ID = "910000000001"
TASK_KEYS = {"rule_id", "title", "summary", "kind", "status", "status_label", "due_date",
             "docs_needed", "portal_url", "source_url", "source_title", "verified"}


def with_roadmap(client, fake_llm, profile=NAMED):
    choose_kannada(client)
    complete_profile(client, profile)
    fake_llm.script += [calls(("build_roadmap", {})), "ok"]
    post(client, text_payload("ಅಷ್ಟೇ", "jr-1"))
    return client.app.state.store.users[WA_ID]


def test_valid_token_returns_her_journey(client, fake_llm):
    user = with_roadmap(client, fake_llm)
    r = client.get(f"/api/journey/{user.journey_token}")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert "noindex" in r.headers["x-robots-tag"]
    data = r.json()
    assert set(data) == {"name", "business_name", "product", "location", "language",
                         "ready", "progress", "progress_pct", "next_step", "stages",
                         "documents", "next_reminder", "ui"}
    assert data["name"] == "Test Lakshmi" and data["location"] == "Dharwad, Karnataka"
    assert data["language"] == "kn" and data["ready"] is True
    assert data["progress_pct"] == 0 and data["next_step"] == "udyam"
    assert [s["key"] for s in data["stages"]] == list(engine.STAGES)
    assert data["stages"][0]["title"] == "ಆರಂಭ"

    tasks = {tk["rule_id"]: tk for s in data["stages"] for tk in s["tasks"]}
    udyam = tasks["udyam"]
    assert TASK_KEYS <= set(udyam)
    assert udyam["title"] == engine.get_rule("udyam").title.kn
    assert udyam["status"] == "todo" and udyam["status_label"] == "ಮಾಡಬೇಕು"
    assert udyam["portal_url"].startswith("https://") and udyam["verified"] is False
    assert udyam["datasheet_url"] == (f"http://localhost:8000/api/journey/"
                                      f"{user.journey_token}/datasheet/udyam")
    assert "datasheet_url" not in tasks["create_label"]
    assert all(isinstance(d, str) for d in udyam["docs_needed"])
    assert data["ui"]["title"] == "ನನ್ನ ವ್ಯಾಪಾರ ಪ್ರಯಾಣ"
    assert data["ui"]["progress"] == "7 ರಲ್ಲಿ 0 ಹಂತಗಳು ಮುಗಿದಿವೆ"
    # A private page, but still: no phone number, no task notes.
    assert WA_ID not in r.text and "notes" not in r.text


@pytest.mark.parametrize("token", ["0123456789abcdef01", "short", "../../etc",
                                   "x" * 100, "abc%20def%27or%201=1"])
def test_bad_token_is_404(client, fake_llm, token):
    with_roadmap(client, fake_llm)
    assert client.get(f"/api/journey/{token}").status_code == 404


def test_user_without_a_roadmap_gets_an_empty_page(client):
    choose_kannada(client)
    user = client.app.state.store.users[WA_ID]
    data = client.get(f"/api/journey/{user.journey_token}").json()
    assert data["ready"] is False and data["progress_pct"] == 0
    assert all(s["status"] == "empty" and s["tasks"] == [] for s in data["stages"])
    assert data["ui"]["not_ready"].startswith("ನಿಮ್ಮ ಯೋಜನೆ")


def test_progress_and_stage_status_follow_her_tasks(client, fake_llm):
    user = with_roadmap(client, fake_llm)
    fake_llm.script += [calls(("mark_task", {"rule_id": "udyam", "status": "done"})), "👏"]
    post(client, text_payload("ಉದ್ಯಮ್ ಮುಗಿಯಿತು", "jr-2"))
    data = client.get(f"/api/journey/{user.journey_token}").json()
    status = {s["key"]: s["status"] for s in data["stages"]}
    assert status["establish"] == "done" and status["comply"] == "todo"
    assert data["progress"]["done"] == 1 and data["progress_pct"] == 14
    assert data["next_step"] == "fssai_basic"


def test_datasheet_download(client, fake_llm):
    user = with_roadmap(client, fake_llm)
    r = client.get(f"/api/journey/{user.journey_token}/datasheet/udyam")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert 'filename="udyam-datasheet.pdf"' in r.headers["content-disposition"]
    with pymupdf.open(stream=r.content, filetype="pdf") as doc:
        assert "Test Home Foods" in "".join(page.get_text() for page in doc)


@pytest.mark.parametrize("path", ["datasheet/gst_check", "datasheet/fssai_state",
                                  "datasheet/passport"])
def test_datasheet_only_for_her_steps(client, fake_llm, path):
    user = with_roadmap(client, fake_llm)
    assert client.get(f"/api/journey/{user.journey_token}/{path}").status_code == 404


def test_datasheet_with_a_bad_token_is_404(client, fake_llm):
    with_roadmap(client, fake_llm)
    assert client.get("/api/journey/0123456789abcdef01/datasheet/udyam").status_code == 404


def test_cors_allows_only_the_web_page(client, fake_llm):
    user = with_roadmap(client, fake_llm)
    url = f"/api/journey/{user.journey_token}"
    ok = client.get(url, headers={"Origin": "http://localhost:3000"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    other = client.get(url, headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers


def test_documents_are_listed_newest_first(client, fake_llm):
    import anyio

    user = with_roadmap(client, fake_llm)
    store = client.app.state.store
    anyio.run(store.add_document, user.id, "label_pdf", "Mango Pickle label",
              "https://storage.example/a.pdf")
    anyio.run(store.add_document, user.id, "datasheet", "Datasheet: Udyam",
              "https://storage.example/b.pdf")
    docs = client.get(f"/api/journey/{user.journey_token}").json()["documents"]
    assert [d["kind"] for d in docs] == ["datasheet", "label_pdf"]
    assert docs[0]["url"] == "https://storage.example/b.pdf" and docs[0]["created_at"]


# ---------------------------------------------------------------- the pure function

def _tasks():
    return [
        {"rule_id": "udyam", "stage": "establish", "position": 1, "status": "done",
         "due_date": None, "notes": {"udyam_number": "UDYAM-XX-00-0000000"}},
        {"rule_id": "fssai_basic", "stage": "comply", "position": 2,
         "status": "in_progress", "due_date": date(2027, 2, 1), "notes": {}},
        {"rule_id": "create_label", "stage": "sell", "position": 3, "status": "todo",
         "due_date": date(2027, 1, 15), "notes": {}},
        {"rule_id": "old_rule", "stage": "grow", "position": 4, "status": "done",
         "due_date": None, "notes": {}},
    ]


def test_journey_next_reminder_and_removed_rules():
    user = User(id="u1", wa_id=WA_ID, language="hi")
    data = api.journey(user, NAMED, _tasks(), [])
    assert data["next_reminder"] == {"rule_id": "create_label", "due_date": "2027-01-15",
                                     "title": engine.get_rule("create_label").title.hi}
    status = {s["key"]: s["status"] for s in data["stages"]}
    assert status == {"establish": "done", "comply": "in_progress", "sell": "todo",
                      "grow": "done"}
    old = data["stages"][3]["tasks"][0]
    assert old["title"] == "old_rule" and old["docs_needed"] == []
    assert "UDYAM-XX" not in str(data)  # task notes never reach the page
    assert data["ui"]["listen"] == "सुनें"


def test_journey_masks_id_numbers_and_defaults_to_english():
    user = User(id="u1", wa_id=WA_ID, language=None)
    data = api.journey(user, {**NAMED, "name": f"Test {FAKE_AADHAAR}"}, [], [])
    assert FAKE_AADHAAR not in str(data) and "XXXX XXXX XXXX" in data["name"]
    assert data["language"] == "en" and data["ui"]["title"] == "My business journey"
    assert data["next_reminder"] is None and data["next_step"] is None


def test_every_ui_string_exists_in_three_languages():
    from app.i18n.strings import STRINGS

    for key in (*api.UI_KEYS, "progress", "link_message"):
        assert set(STRINGS[f"journey_{key}"]) == {"kn", "hi", "en"}


# ---------------------------------------------------------------- the tool


async def _ctx(build=True):
    store = MemoryStore()
    user = await store.get_or_create_user(WA_ID, "Test User")
    user.language = "hi"
    await store.save_profile(user.id, dict(NAMED), True)
    ctx = tools.ToolContext(user=user, store=store, settings=get_settings(),
                            profile=dict(NAMED))
    if build:
        await tools.dispatch(ctx, "build_roadmap", {})
    return ctx, user


@pytest.mark.anyio
async def test_send_journey_link_sends_the_private_link():
    ctx, user = await _ctx()
    result = await tools.dispatch(ctx, "send_journey_link", {})
    assert result["ok"] and "don't repeat the link" in result["shown_to_user"]
    [att] = result["attachments"]
    assert att["type"] == "text"
    assert f"http://localhost:3000/j/{user.journey_token}" in att["body"]
    assert "किसी और को न भेजें" in att["body"]
    assert "attachments" in result and user.journey_token not in str(
        {k: v for k, v in result.items() if k != "attachments"})


@pytest.mark.anyio
async def test_send_journey_link_needs_a_roadmap():
    ctx, _ = await _ctx(build=False)
    result = await tools.dispatch(ctx, "send_journey_link", {})
    assert "no roadmap" in result["error"]


@pytest.mark.anyio
async def test_store_finds_users_by_token():
    store = MemoryStore()
    user = await store.get_or_create_user(WA_ID)
    assert (await store.get_user_by_journey_token(user.journey_token)) is user
    assert await store.get_user_by_journey_token("nope") is None


def test_link_through_the_webhook(client, fake_llm):
    user = with_roadmap(client, fake_llm)
    fake_llm.script += [calls(("send_journey_link", {})), "ಇಲ್ಲಿದೆ ನಿಮ್ಮ ಪುಟ."]
    before = len(outbox(client))
    post(client, text_payload("ನನ್ನ ಯೋಜನೆಯ ವೆಬ್ ಪುಟ ಕಳುಹಿಸಿ", "jr-3"))
    new = outbox(client)[before:]
    assert [m["type"] for m in new] == ["text", "text"]
    assert new[0]["text"]["body"] == "ಇಲ್ಲಿದೆ ನಿಮ್ಮ ಪುಟ."
    assert f"/j/{user.journey_token}" in new[1]["text"]["body"]
    # The page the link opens works.
    assert client.get(f"/api/journey/{user.journey_token}").json()["ready"] is True


# ---------------------------------------------------------------- dev helpers (DRY_RUN)

@pytest.mark.parametrize("language, stage_title", [("kn", "ಆರಂಭ"), ("hi", "शुरुआत"),
                                                   ("en", "Start")])
def test_demo_journey_for_checking_the_page(client, language, stage_title):
    r = client.post("/dev/demo_journey", params={"language": language})
    assert r.status_code == 200
    token = r.json()["journey_link"].rsplit("/j/", 1)[1]
    data = client.get(f"/api/journey/{token}").json()
    assert data["language"] == language and data["stages"][0]["title"] == stage_title
    assert data["stages"][0]["status"] == "done" and data["next_step"] == "fssai_basic"
    assert data["progress"]["done"] == 1
    assert client.post("/dev/demo_journey", params={"language": "fr"}).status_code == 400


def test_dev_state_shows_the_journey_link(client):
    choose_kannada(client)
    user = client.app.state.store.users[WA_ID]
    state = client.get("/dev/state", params={"wa_id": WA_ID}).json()
    assert state["journey_link"] == f"http://localhost:3000/j/{user.journey_token}"
