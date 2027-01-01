"""Phase 5b: the freshness watcher (changes, outages, watch pages, review) and alerts.

Downloads and Telegram are mocked with respx, embeddings with FakeEmbedder: no network.
"""

import asyncio
import json

import httpx
import pytest
import respx

from app.agent import prompts, tools
from app.config import get_settings
from app.db import MemoryStore, User
from app.freshness import alerts, diff, review, watch
from app.rag import extract, ingest
from app.rag import search as rag_search
from app.rag.sources import Source, get_sources
from app.rules import engine
from tests.fakes import FakeEmbedder, FakeLLM

pytestmark = pytest.mark.anyio

LABEL_URL = "https://www.fssai.gov.in/label.html"
WATCH_URL = "https://www.fssai.gov.in/whats-new.html"
TELEGRAM = "https://api.telegram.org/botTEST-TOKEN/sendMessage"

LABEL = Source(id="fssai_labelling_regs", title="FSSAI Labelling and Display Regulations",
               url=LABEL_URL, type="html")
WATCH = Source(id="fssai_whats_new", title="FSSAI – What's new", url=WATCH_URL,
               type="html", kind="watch_page")


def label_page(extra: str = "", updated: str = "01-01-2026", spaces: str = " ") -> str:
    return f"""<html><body><main>
<h1>Labelling and Display</h1>
<p>Every package of food shall carry a label.{spaces}The label shall show the name of the
food and the list of ingredients in descending order of weight.</p>
<p>The label shall show the net quantity, the date of manufacture or packing, and the
best before date. The FSSAI logo and registration number shall be shown.</p>
<p>A veg or non-veg symbol shall be shown on the principal display panel of the label,
close to the name of the food.</p>
{extra}
<p>Last updated: {updated}</p>
</main></body></html>"""


def watch_page(*links: tuple[str, str]) -> str:
    rows = "".join(f'<li><a href="{href}">{title}</a></li>' for href, title in links)
    return f"<html><body><a href='#top'>Top</a><ul>{rows}</ul></body></html>"


OLD_LINKS = [("/docs/label-2020.pdf", "Labelling Regulations 2020"),
             ("https://www.fssai.gov.in/about.html", "About us")]


@pytest.fixture
def telegram(set_env):
    set_env(TEAM_ALERT_TELEGRAM_BOT_TOKEN="TEST-TOKEN", TEAM_ALERT_CHAT_ID="-100123")


def make_watcher(store, tmp_path, llm=None, embedder=None, retries=3):
    dl = ingest.Downloader(tmp_path / "raw", refresh=True, delay=0)
    return watch.Watcher(store, get_settings(), dl, embedder or FakeEmbedder(), llm,
                         retries=retries, retry_delay=0)


async def first_check(store, tmp_path, m, page=None):
    """Check the label page once, so it has an active version."""
    route = m.get(LABEL_URL).mock(return_value=httpx.Response(200, text=page or label_page()))
    w = make_watcher(store, tmp_path)
    outcome = await w.check(LABEL)
    assert outcome.status == "new"
    return w, route


def alerts_sent(route) -> list[str]:
    return [json.loads(call.request.content)["text"] for call in route.calls]


# ---------------------------------------------------------------- fingerprint

def test_fingerprint_ignores_whitespace_dates_and_counters():
    a = extract.html_paragraphs(label_page())
    b = extract.html_paragraphs(label_page(updated="23 December 2026, 10:41 AM",
                                           spaces="   \n  "))
    c = extract.html_paragraphs(label_page(extra="<p>Visitors: 12,345</p><p>Wednesday</p>"))
    assert extract.fingerprint(a) == extract.fingerprint(b) == extract.fingerprint(c)
    changed = extract.html_paragraphs(label_page(extra="<p>Allergens shall be declared.</p>"))
    assert extract.fingerprint(changed) != extract.fingerprint(a)


def test_fingerprint_keeps_real_numbers():
    text = extract.normalize([(None, "Version – II (09.11.2017)"),
                              (None, "The fee is 100 rupees a year."), (None, "12-03-2026")])
    assert text == "Version – II (09.11.2017)\nThe fee is 100 rupees a year."


# ---------------------------------------------------------------- documents

@respx.mock
async def test_unchanged_text_only_updates_last_checked(tmp_path, telegram):
    store = MemoryStore()
    tg = respx.post(TELEGRAM).mock(return_value=httpx.Response(200, json={"ok": True}))
    w, route = await first_check(store, tmp_path, respx)
    store.sources[LABEL.id]["last_checked_at"] = checked = (
        store.sources[LABEL.id]["last_checked_at"].replace(year=2025))

    outcome = await w.check(LABEL)
    assert outcome.status == "unchanged"
    assert len(store.versions) == 1
    assert store.sources[LABEL.id]["last_checked_at"] > checked
    assert store.sources[LABEL.id]["review_status"] == "ok"
    assert store.changes == [] and tg.calls.call_count == 0


@respx.mock
async def test_only_whitespace_or_last_updated_date_changed_is_not_a_change(tmp_path, telegram):
    store = MemoryStore()
    tg = respx.post(TELEGRAM).mock(return_value=httpx.Response(200, json={"ok": True}))
    w, route = await first_check(store, tmp_path, respx)
    route.mock(return_value=httpx.Response(200, text=label_page(
        updated="22 Dec 2026", spaces="\n\n   ")))

    assert (await w.check(LABEL)).status == "unchanged"
    assert len(store.versions) == 1 and store.changes == [] and tg.calls.call_count == 0


@respx.mock
async def test_real_change_runs_the_whole_change_flow(tmp_path, telegram):
    store = MemoryStore()
    tg = respx.post(TELEGRAM).mock(return_value=httpx.Response(200, json={"ok": True}))
    w, route = await first_check(store, tmp_path, respx)
    old = await store.active_version(LABEL.id)
    await store.save_cached_answer("k1", "old answer", [LABEL.id])
    await store.save_cached_answer("k2", "other answer", ["mudra"])
    w.llm = FakeLLM("The label must now declare allergens.")
    route.mock(return_value=httpx.Response(200, text=label_page(
        extra="<p>Allergens such as nuts and milk shall be declared on the label.</p>")))

    outcome = await w.check(LABEL)

    assert outcome.status == "changed"
    new = await store.active_version(LABEL.id)
    assert new["id"] != old["id"]
    assert {v["id"]: v["status"] for v in store.versions} == {old["id"]: "superseded",
                                                             new["id"]: "active"}
    # chunks replaced: all from the new version, and they have the new text
    assert {c["version_id"] for c in store.chunks} == {new["id"]}
    assert any("Allergens" in c["content"] for c in store.chunks)
    src = store.sources[LABEL.id]
    assert src["review_status"] == "needs_review" and src["last_changed_at"]
    [change] = store.changes
    assert change["kind"] == "changed"
    assert (change["old_version_id"], change["new_version_id"]) == (old["id"], new["id"])
    assert change["affected_rule_ids"] == ["food_label_rules", "create_label"]
    assert change["summary"] == "The label must now declare allergens."
    assert "k1" not in store.answer_cache and "k2" in store.answer_cache
    [text] = alerts_sent(tg)
    assert "FSSAI Labelling" in text and LABEL_URL in text
    assert "declare allergens" in text and "food_label_rules, create_label" in text
    assert "--source fssai_labelling_regs --ok" in text
    # Only the changed lines (+ a little context) went to the LLM.
    [call] = w.llm.calls
    sent = call["messages"][0]["content"]
    assert "+Allergens such as nuts" in sent and "Labelling and Display" not in sent


@respx.mock
async def test_search_never_returns_the_old_text_after_a_change(tmp_path):
    store = MemoryStore()
    w, route = await first_check(store, tmp_path, respx, label_page(
        extra="<p>Old rule: the symbol is printed in green ink only.</p>"))
    route.mock(return_value=httpx.Response(200, text=label_page(
        extra="<p>New rule: the symbol is printed in any dark ink.</p>")))
    assert (await w.check(LABEL)).status == "changed"

    found = await rag_search.search("symbol green ink", store, FakeEmbedder(), get_settings())
    texts = " ".join(r["text"] for r in found["results"])
    assert "New rule" in texts and "Old rule" not in texts
    assert found["results"][0]["review_status"] == "needs_review"


@respx.mock
async def test_download_failure_records_unreachable_and_keeps_the_version(tmp_path, telegram):
    store = MemoryStore()
    tg = respx.post(TELEGRAM).mock(return_value=httpx.Response(200, json={"ok": True}))
    w, route = await first_check(store, tmp_path, respx)
    before = await store.active_version(LABEL.id)
    chunks = list(store.chunks)
    route.mock(side_effect=httpx.ConnectError("down"))

    outcome = await w.check(LABEL)

    assert outcome.status == "unreachable"
    assert route.call_count == 1 + 3  # the first check, then 3 tries
    assert await store.active_version(LABEL.id) == before and store.chunks == chunks
    assert store.sources[LABEL.id]["review_status"] == "ok"
    [change] = store.changes
    assert change["kind"] == "unreachable" and "download failed" in change["summary"]
    [text] = alerts_sent(tg)
    assert "Can't check" in text and "keeps using the version it has" in text

    # Still down next time: no second row, no second alert.
    assert (await w.check(LABEL)).status == "unreachable"
    assert len(store.changes) == 1 and tg.calls.call_count == 1


@respx.mock
async def test_a_page_without_text_is_unreachable_not_a_change(tmp_path):
    store = MemoryStore()
    w, route = await first_check(store, tmp_path, respx)
    route.mock(return_value=httpx.Response(200, text="<html><div id=root></div></html>"))
    outcome = await w.check(LABEL)
    assert outcome.status == "unreachable" and "no text found" in outcome.detail
    assert len(store.versions) == 1


@respx.mock
async def test_one_good_try_after_a_failure_is_enough(tmp_path):
    store = MemoryStore()
    w, route = await first_check(store, tmp_path, respx)
    route.mock(side_effect=[httpx.Response(503), httpx.Response(200, text=label_page())])
    assert (await w.check(LABEL)).status == "unchanged"
    assert store.changes == []


@respx.mock
async def test_robots_txt_is_obeyed(tmp_path):
    respx.get("https://www.fssai.gov.in/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /label.html\n"))
    page = respx.get(LABEL_URL).mock(return_value=httpx.Response(200, text=label_page()))
    store = MemoryStore()
    dl = ingest.Downloader(tmp_path / "raw", refresh=True, delay=0, robots=True)
    w = watch.Watcher(store, get_settings(), dl, FakeEmbedder(), retry_delay=0)

    outcome = await w.check(LABEL)
    assert outcome.status == "unreachable" and "robots.txt" in outcome.detail
    assert page.call_count == 0  # never downloaded, and not retried


@respx.mock
async def test_a_missing_or_html_robots_txt_allows_everything(tmp_path):
    respx.get("https://www.fssai.gov.in/robots.txt").mock(
        return_value=httpx.Response(200, text="<html><body>Home page</body></html>"))
    respx.get("https://www.mudra.org.in/robots.txt").mock(return_value=httpx.Response(404))
    dl = ingest.Downloader(tmp_path / "raw", delay=0, robots=True)
    try:
        assert await dl.allowed(LABEL_URL)
        assert await dl.allowed("https://www.mudra.org.in/Offerings")
    finally:
        await dl.close()


@respx.mock
async def test_embedding_failure_saves_nothing_and_alerts(tmp_path, telegram):
    from app.rag.embed import EmbedderError

    store = MemoryStore()
    tg = respx.post(TELEGRAM).mock(return_value=httpx.Response(200, json={"ok": True}))
    w, route = await first_check(store, tmp_path, respx)
    w.embedder = FakeEmbedder(fail=EmbedderError("quota"))
    route.mock(return_value=httpx.Response(200, text=label_page(extra="<p>New text here.</p>")))
    outcome = await w.check(LABEL)
    assert outcome.status == "failed" and len(store.versions) == 1
    assert store.sources[LABEL.id]["review_status"] == "ok"
    assert "couldn't be embedded" in alerts_sent(tg)[0]


# ---------------------------------------------------------------- simulate a change (demo)

@respx.mock
async def test_simulate_change_runs_the_flow_and_can_be_undone(tmp_path):
    store = MemoryStore()
    w, _ = await first_check(store, tmp_path, respx)

    outcome = await w.simulate_change(LABEL)
    assert outcome.status == "changed"
    assert store.sources[LABEL.id]["review_status"] == "needs_review"
    assert any(watch.DEMO_PARAGRAPH in c["content"] for c in store.chunks)
    assert "DEMO ONLY" in store.changes[0]["summary"]  # the fallback note quotes the line

    assert (await w.simulate_change(LABEL)).status == "changed"  # again = undo
    assert not any(watch.DEMO_PARAGRAPH in c["content"] for c in store.chunks)


async def test_simulate_change_needs_stored_text(tmp_path):
    w = make_watcher(MemoryStore(), tmp_path)
    outcome = await w.simulate_change(LABEL)
    assert outcome.status == "failed" and "ingest" in outcome.detail


# ---------------------------------------------------------------- watch pages

@respx.mock
async def test_watch_page_reports_a_new_matching_link_once(tmp_path, telegram):
    store = MemoryStore()
    tg = respx.post(TELEGRAM).mock(return_value=httpx.Response(200, json={"ok": True}))
    route = respx.get(WATCH_URL).mock(return_value=httpx.Response(200, text=watch_page(*OLD_LINKS)))
    w = make_watcher(store, tmp_path)

    first = await w.check(WATCH)
    assert first.status == "baseline" and store.changes == []  # old links aren't news

    route.mock(return_value=httpx.Response(200, text=watch_page(
        ("/docs/label-amendment-2026.pdf", "Labelling Amendment Regulations, 2026"),
        ("/events/yoga-day.html", "Yoga day photos"),                  # not our topic
        ("https://example.com/labelling-news", "Labelling news"),      # not official
        *OLD_LINKS)))
    second = await w.check(WATCH)
    assert second.status == "new_links"
    [change] = store.changes
    assert change["kind"] == "new_document"
    assert change["new_url"] == "https://www.fssai.gov.in/docs/label-amendment-2026.pdf"
    assert change["summary"] == "Labelling Amendment Regulations, 2026"
    [text] = alerts_sent(tg)
    assert "label-amendment-2026.pdf" in text and "Yoga" not in text

    assert (await w.check(WATCH)).status == "unchanged"
    assert len(store.changes) == 1 and tg.calls.call_count == 1
    # Watch pages never go into the knowledge base.
    assert not [c for c in store.chunks if c["source_id"] == WATCH.id]


@respx.mock
async def test_watch_page_link_that_comes_back_is_not_reported_twice(tmp_path):
    store = MemoryStore()
    route = respx.get(WATCH_URL).mock(return_value=httpx.Response(200, text=watch_page(*OLD_LINKS)))
    w = make_watcher(store, tmp_path)
    await w.check(WATCH)
    new_link = ("/docs/scheme-circular.pdf", "Circular on the scheme")
    for links in ([new_link, *OLD_LINKS], OLD_LINKS, [new_link, *OLD_LINKS]):
        route.mock(return_value=httpx.Response(200, text=watch_page(*links)))
        await w.check(WATCH)
    assert len(store.changes) == 1


@respx.mock
async def test_watch_page_without_links_is_unreachable(tmp_path):
    store = MemoryStore()
    respx.get(WATCH_URL).mock(return_value=httpx.Response(200, text="<div id=root></div>"))
    outcome = await make_watcher(store, tmp_path).check(WATCH)
    assert outcome.status == "unreachable" and store.changes[0]["kind"] == "unreachable"


def test_page_links_are_absolute_official_and_titled():
    html = ('<a href="/a.pdf">  Notification\n No. 1 </a><a href="/a.pdf"></a>'
            '<a href="javascript:void(0)">x</a><a href="#top">top</a>'
            '<a href="https://twitter.com/x">tw</a><a href="b.html#part" title="Rules">'
            '<img src="i.png"></a>')
    assert watch.page_links(html, "https://cbic-gst.gov.in/index.html") == {
        "https://cbic-gst.gov.in/a.pdf": "Notification No. 1",
        "https://cbic-gst.gov.in/b.html": "Rules",
    }


@pytest.mark.parametrize("url,title,ok", [
    ("https://x.gov.in/docs/1.pdf", "Labelling Amendment 2026", True),
    ("https://x.gov.in/pdf/Advisory_05-2026.pdf", "Click here", True),  # the address counts
    ("https://x.gov.in/gallery.html", "Photo gallery", False),
])
def test_topic_keywords(url, title, ok):
    assert watch.matches_topic(url, title) is ok


# ---------------------------------------------------------------- diff note

async def test_diff_note_uses_only_changed_lines():
    old = "\n".join(f"line {i}" for i in range(50))
    new = old.replace("line 25", "line 25 changed")
    llm = FakeLLM("Line 25 now says changed.")
    assert await diff.summarize(old, new, llm) == "Line 25 now says changed."
    sent = llm.calls[0]["messages"][0]["content"]
    assert sent.splitlines() == [" line 24", "-line 25", "+line 25 changed", " line 26"]


async def test_huge_diff_is_a_large_update_without_an_llm_call():
    llm = FakeLLM()
    note = await diff.summarize("a", "\n".join(f"new line {i}" for i in range(2000)), llm)
    assert note.startswith("Large update: 2000 lines added and 1 removed") and not llm.calls


async def test_diff_note_without_a_working_llm_lists_the_first_changes():
    from app.agent.llm import LLMUnavailable

    note = await diff.summarize("a\nb", "a\nc", FakeLLM(LLMUnavailable("no key")))
    assert note == "1 lines added, 1 removed. First changes:\n-b\n+c"
    assert await diff.summarize("same", "same") == "No text changes."


# ---------------------------------------------------------------- alerts

@respx.mock
async def test_alert_is_sent_to_telegram(telegram):
    route = respx.post(TELEGRAM).mock(return_value=httpx.Response(200, json={"ok": True}))
    assert await alerts.send_team_alert("hello team", get_settings()) is True
    body = json.loads(route.calls[0].request.content)
    assert body == {"chat_id": "-100123", "text": "hello team",
                    "disable_web_page_preview": True}


@respx.mock
async def test_alert_problems_never_raise(telegram):
    respx.post(TELEGRAM).mock(side_effect=[httpx.Response(401, text="bad token"),
                                           httpx.ConnectError("down")])
    assert await alerts.send_team_alert("x", get_settings()) is False
    assert await alerts.send_team_alert("y" * 5000, get_settings()) is False


async def test_alert_is_only_logged_when_telegram_is_not_set_up():
    with respx.mock:  # no routes: any request would fail the test
        assert await alerts.send_team_alert("x", get_settings()) is False


# ---------------------------------------------------------------- review

async def test_review_ok_clears_needs_review(tmp_path, set_env, capsys):
    path = tmp_path / "kb.json"
    set_env(KNOWLEDGE_LOCAL_FILE=str(path))
    store = MemoryStore(path)
    await store.upsert_source(LABEL.id, LABEL.title, LABEL.url)
    await store.set_review_status(LABEL.id, "needs_review")
    await store.add_source_change(LABEL.id, "changed", summary="Allergens added.",
                                  affected_rule_ids=["create_label"])

    assert await review.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "fssai_labelling_regs" in out and "Allergens added." in out and "create_label" in out

    assert await review.main(["--source", LABEL.id, "--ok"]) == 2  # --by is needed
    assert await review.main(["--source", LABEL.id, "--ok", "--by", "Asha"]) == 0
    reloaded = MemoryStore(path)
    await reloaded.open()
    assert reloaded.sources[LABEL.id]["review_status"] == "ok"
    [change] = reloaded.changes
    assert change["reviewed_by"] == "Asha" and change["reviewed_at"]
    assert await reloaded.list_source_changes() == []

    assert await review.main(["--list"]) == 0
    assert "Nothing to review" in capsys.readouterr().out
    assert await review.main(["--source", "nope", "--ok", "--by", "Asha"]) == 2


def test_watch_cli_checks_its_options(set_env, capsys):
    assert asyncio.run(watch.main(["--only", "nope"])) == 2
    assert asyncio.run(watch.main(["--only", "mudra"])) == 2  # no GEMINI_EMBED_MODEL
    assert "GEMINI_EMBED_MODEL" in capsys.readouterr().out
    set_env(CI="true")
    assert asyncio.run(watch.main(["--only", "udyam_circulars"])) == 2  # CI without a DB
    assert "DATABASE_URL" in capsys.readouterr().out


# ---------------------------------------------------------------- the bot side

async def test_task_details_show_source_freshness():
    store = MemoryStore()
    user = User(id="u1", wa_id="91XXXXXX0000", language="en")
    await store.upsert_source("fssai_labelling_regs", "FSSAI Labelling", "https://www.fssai.gov.in/l")
    await store.touch_source("fssai_labelling_regs")
    await store.set_review_status("fssai_labelling_regs", "needs_review")
    ctx = tools.ToolContext(user=user, store=store, settings=get_settings(), profile={})

    result = await tools.dispatch(ctx, "get_task_details", {"rule_id": "create_label"})
    assert result["recently_updated"] is True
    labelling, metrology = result["official_sources"]
    assert labelling["review_status"] == "needs_review" and labelling["stale"] is False
    assert labelling["last_checked_at"]
    assert metrology == {"source_id": "legal_metrology_pc_rules", "in_knowledge_base": False}

    advice = await tools.dispatch(ctx, "get_task_details", {"rule_id": "product_photos"})
    assert "official_sources" not in advice


def test_prompt_explains_recently_updated_and_stale_sources():
    text = prompts.build(User(id="u", wa_id="w", language="en"), {})
    assert '"recently_updated": true' in text and "last checked on <last_checked_at>" in text


# ---------------------------------------------------------------- sources.yaml

def test_watch_pages_and_rule_sources():
    sources = {s.id: s for s in get_sources()}
    pages = [s for s in sources.values() if s.kind == "watch_page"]
    assert len(pages) >= 4 and any(s.check == "daily" for s in pages)
    for rule in engine.get_rules():
        if rule.type != "advice":
            assert rule.source_ids, f"{rule.id} has no source_ids"
        for sid in rule.source_ids:
            assert sources[sid].kind == "document", f"{rule.id} cites a watch page {sid}"


async def test_watch_pages_are_skipped_by_ingest(tmp_path):
    store = MemoryStore()
    dl = ingest.Downloader(tmp_path / "raw", delay=0)
    try:
        with respx.mock:  # no routes: a download would fail the test
            assert await ingest.run([WATCH], store, FakeEmbedder(), dl) == []
    finally:
        await dl.close()
