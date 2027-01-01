"""Phase 5: the knowledge base (sources → chunks → embeddings → search) and the answer cache.

Downloads are mocked with respx and embeddings with FakeEmbedder: no network.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import respx

from app.agent import tools
from app.agent.loop import run_agent
from app.config import get_settings
from app.db import MemoryStore
from app.rag import cache, chunker, extract, ingest
from app.rag import search as rag_search
from app.rag.embed import EMBED_DIM, EmbedderError, GeminiEmbedder
from app.rag.sources import Source, SourcesError, get_sources, is_official, load_sources
from app.roadmap import service as roadmap
from app.rules import engine
from tests.fakes import FakeEmbedder, FakeLLM, calls
from tests.test_rules import BASE
from tests.test_webhook import choose_kannada, outbox, post, text_payload

pytestmark = pytest.mark.anyio

# ---------------------------------------------------------------- sample documents

FSSAI_HTML = """<html><head><title>FSSAI</title>
<meta name="description" content="Food safety registration for small food businesses.">
<style>body {color: red}</style><script>var x = "not text";</script></head>
<body><nav><a href="/">Home</a> | <a href="/about">About us</a></nav>
<h1>FSSAI Basic Registration</h1>
<p>FSSAI means Food Safety and Standards Authority of India. Every food business operator
must register or get a licence before selling food.</p>
<p>Small food businesses such as home kitchens and pickle makers apply for Basic
Registration on the FoSCoS portal. The certificate shows a 14 digit number.</p>
<p>The registration number must be printed on the label of every packet &amp; jar.</p>
<footer>Copyright FSSAI. Last updated 01-01-2026</footer></body></html>"""

MUDRA_HTML = """<html><body><main>
<h2>MUDRA loans</h2>
<p>MUDRA offers loans to micro enterprises through banks. There are three kinds of loans,
called Shishu, Kishore and Tarun, depending on the stage of the business.</p>
<p>Women entrepreneurs can apply at any bank branch, small finance bank or microfinance
institution. No collateral is needed for these loans to small businesses.</p>
<p>Apply with a business plan, proof of identity and address, and bank statements.</p>
</main></body></html>"""

JS_ONLY_HTML = '<html><head><script src="/app.js"></script></head><body><div id="root"></div></body></html>'


def make_pdf(pages: list[list[str]]) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for paras in pages:
        page = doc.new_page()
        y = 72
        for p in paras:
            page.insert_textbox(pymupdf.Rect(72, y, 520, y + 120), p, fontsize=10)
            y += 140
    data = doc.tobytes()
    doc.close()
    return data


LABEL_PDF = make_pdf([
    ["Labelling and Display Regulations. Every package of food shall carry a label.",
     "The label shall show the name of the food, the list of ingredients in descending "
     "order of weight, and the net quantity."],
    ["The label shall show the FSSAI logo and licence or registration number.",
     "A veg or non-veg symbol shall be shown on the principal display panel."],
])


def src(sid: str, url: str, kind: str = "html", title: str = "") -> Source:
    return Source(id=sid, title=title or sid.replace("_", " ").title(), url=url, type=kind)


SOURCES = [
    src("fssai_basic_info", "https://www.fssai.gov.in/basic.html", title="FSSAI – Basic Registration"),
    src("mudra", "https://www.mudra.org.in/Offerings", title="MUDRA – Offerings"),
    src("fssai_labelling_regs", "https://www.fssai.gov.in/label.pdf", "pdf",
        title="FSSAI Labelling and Display Regulations"),
]


def mock_downloads(m, fssai=FSSAI_HTML, mudra=MUDRA_HTML, label=LABEL_PDF):
    return {
        "fssai": m.get("https://www.fssai.gov.in/basic.html").mock(
            return_value=httpx.Response(200, text=fssai)),
        "mudra": m.get("https://www.mudra.org.in/Offerings").mock(
            return_value=httpx.Response(200, text=mudra)),
        "label": m.get("https://www.fssai.gov.in/label.pdf").mock(
            return_value=httpx.Response(200, content=label)),
    }


async def run_ingest(store, tmp_path, sources=SOURCES, embedder=None, refresh=False):
    dl = ingest.Downloader(tmp_path / "raw", refresh=refresh, delay=0)
    try:
        return await ingest.run(sources, store, embedder or FakeEmbedder(), dl)
    finally:
        await dl.close()


def statuses(outcomes):
    return {o.source_id: o.status for o in outcomes}


# ---------------------------------------------------------------- chunker

def paras(*texts, page=None):
    return [(page, t) for t in texts]


def test_short_text_is_one_chunk():
    [c] = chunker.chunk(paras("Hello there.", "Second paragraph."))
    assert c.text == "Hello there.\n\nSecond paragraph." and c.page is None


def test_chunks_respect_size_end_at_paragraphs_and_overlap():
    texts = [f"Paragraph {i}: " + "word " * (20 + i % 30) for i in range(40)]
    texts = [t.strip() for t in texts]
    chunks = chunker.chunk(paras(*texts))

    assert len(chunks) > 3
    assert all(len(c.text) <= chunker.CHUNK_SIZE for c in chunks)
    for prev, nxt in zip(chunks, chunks[1:]):
        # Overlap: the next chunk starts with the end of the previous one (~150 chars).
        overlap = next(nxt.text[:n] for n in range(len(nxt.text), 0, -1)
                       if prev.text.endswith(nxt.text[:n]))
        assert 100 <= len(overlap) <= chunker.CHUNK_OVERLAP
        assert nxt.text[len(overlap):].startswith("\n\n")  # then whole new paragraphs
        # Boundary: the previous chunk ends at the end of a whole paragraph.
        assert prev.text.split("\n\n")[-1] in texts
    # Nothing is lost.
    joined = "\n\n".join(c.text for c in chunks)
    assert all(t in joined for t in texts)


def test_long_paragraph_splits_at_sentence_ends():
    sentence = "This sentence is about food labels and it is quite long. "
    chunks = chunker.chunk(paras((sentence * 50).strip()))
    assert len(chunks) > 1
    for c in chunks:
        assert len(c.text) <= chunker.CHUNK_SIZE
    assert chunks[0].text.endswith("long.")


def test_giant_word_is_cut():
    chunks = chunker.chunk(paras("x" * 2500))
    assert all(len(c.text) <= chunker.CHUNK_SIZE for c in chunks)
    assert sum(c.text.count("x") for c in chunks) >= 2500


def test_chunk_page_is_the_page_of_its_first_new_paragraph():
    p1 = [(1, "A" * 400 + "."), (1, "B" * 400 + ".")]
    p2 = [(2, "C" * 400 + "."), (2, "D" * 400 + ".")]
    chunks = chunker.chunk(p1 + p2)
    assert [c.page for c in chunks] == [1, 2]


def test_overlap_must_be_small():
    with pytest.raises(ValueError):
        chunker.chunk(paras("x"), size=200, overlap=150)


# ---------------------------------------------------------------- extraction

def test_html_extraction_keeps_the_text_and_drops_the_rest():
    texts = [t for _, t in extract.html_paragraphs(FSSAI_HTML)]
    assert texts[0] == "Food safety registration for small food businesses."  # meta description
    assert "FSSAI Basic Registration" in texts
    assert any(t.startswith("FSSAI means Food Safety") for t in texts)
    assert "The registration number must be printed on the label of every packet & jar." in texts
    joined = " ".join(texts)
    for gone in ("not text", "color: red", "About us", "Copyright"):
        assert gone not in joined


def test_html_inside_one_big_form_is_kept():
    # ASP.NET pages (Udyam, PMJDY) put the whole page inside one <form>.
    page = ('<html><body><form id="form1"><p>Jan Dhan accounts have zero balance.</p>'
            '<select><option>Hindi</option></select><button>Go</button></form></body></html>')
    texts = [t for _, t in extract.html_paragraphs(page)]
    assert texts == ["Jan Dhan accounts have zero balance."]


def test_pdf_extraction_has_page_numbers():
    ps = extract.pdf_paragraphs(LABEL_PDF)
    assert {p for p, _ in ps} == {1, 2}
    assert any("descending order of weight" in t for p, t in ps if p == 1)
    assert any("veg or non-veg symbol" in t for p, t in ps if p == 2)


def test_fingerprint_ignores_whitespace_but_not_words():
    a = extract.fingerprint([(None, "Net quantity  must be shown."), (None, "MRP too.")])
    b = extract.fingerprint([(None, "Net quantity must be\nshown. "), (None, " MRP too.")])
    c = extract.fingerprint([(None, "Net weight must be shown."), (None, "MRP too.")])
    assert a == b != c


# ---------------------------------------------------------------- sources.yaml

def test_sources_yaml_is_valid_and_official():
    sources = get_sources()
    assert 10 <= len(sources) <= 25
    for s in sources:
        assert s.url.startswith("https://") and is_official(s.url), s.id


def test_every_rule_source_id_is_in_sources_yaml():
    known = {s.id for s in get_sources()}
    for rule in engine.get_rules():
        unknown = set(rule.source_ids) - known
        assert not unknown, f"{rule.id} points to unknown sources {unknown}"


@pytest.mark.parametrize("url,ok", [
    ("https://www.fssai.gov.in/x.pdf", True),
    ("https://consumeraffairs.nic.in/a", True),
    ("https://www.mudra.org.in/", True),
    ("https://fssai.gov.in.evil.com/", False),
    ("https://example.com/fssai", False),
])
def test_is_official(url, ok):
    assert is_official(url) is ok


@pytest.mark.parametrize("bad,message", [
    ({"id": "x", "title": "Blog", "url": "https://someblog.com/fssai", "type": "html"},
     "not an official site"),
    ({"id": "x", "title": "Old", "url": "http://fssai.gov.in", "type": "html"}, "https://"),
    ({"id": "x", "title": "Doc", "url": "https://fssai.gov.in", "type": "docx"}, "type"),
])
def test_bad_sources_fail_clearly(tmp_path, bad, message):
    import yaml

    path = tmp_path / "sources.yaml"
    path.write_text(yaml.safe_dump([bad]))
    with pytest.raises(SourcesError, match="source 'x' is invalid") as e:
        load_sources(path)
    assert message in str(e.value)


# ---------------------------------------------------------------- ingest

@respx.mock
async def test_ingest_end_to_end_then_rerun_adds_nothing(tmp_path):
    store = MemoryStore()
    routes = mock_downloads(respx)

    first = await run_ingest(store, tmp_path)
    assert statuses(first) == {"fssai_basic_info": "new", "mudra": "new",
                               "fssai_labelling_regs": "new"}
    stats = await store.knowledge_stats()
    assert stats["sources"] == 3 and stats["chunks"] == sum(o.chunks for o in first)
    assert (tmp_path / "raw" / "fssai_labelling_regs.pdf").read_bytes() == LABEL_PDF
    versions, chunks = len(store.versions), list(store.chunks)
    checked = {s["id"]: s["last_checked_at"] for s in await store.list_sources()}

    second = await run_ingest(store, tmp_path)
    assert set(statuses(second).values()) == {"unchanged"}
    assert len(store.versions) == versions and store.chunks == chunks
    assert all(r.call_count == 1 for r in routes.values())  # used the saved copies
    for s in await store.list_sources():
        assert s["last_checked_at"] > checked[s["id"]] and s["review_status"] == "ok"

    third = await run_ingest(store, tmp_path, refresh=True)  # downloads again, same text
    assert set(statuses(third).values()) == {"unchanged"}
    assert all(r.call_count == 2 for r in routes.values())
    assert len(store.versions) == versions


@respx.mock
async def test_changed_text_makes_a_new_version_and_clears_its_cached_answers(tmp_path):
    store = MemoryStore()
    mock_downloads(respx)
    await run_ingest(store, tmp_path)
    await store.save_cached_answer("k-fssai", "old answer", ["fssai_basic_info"])
    await store.save_cached_answer("k-mudra", "mudra answer", ["mudra"])
    old = await store.active_version("fssai_basic_info")

    respx.reset()
    mock_downloads(respx, fssai=FSSAI_HTML.replace("14 digit", "fourteen digit"))
    out = await run_ingest(store, tmp_path, refresh=True)

    assert statuses(out)["fssai_basic_info"] == "updated"
    assert statuses(out)["mudra"] == "unchanged"
    new = await store.active_version("fssai_basic_info")
    assert new["id"] != old["id"]
    old_row = next(v for v in store.versions if v["id"] == old["id"])
    assert old_row["status"] == "superseded"
    fssai_chunks = [c for c in store.chunks if c["source_id"] == "fssai_basic_info"]
    assert fssai_chunks and all(c["version_id"] == new["id"] for c in fssai_chunks)
    assert "fourteen digit" in " ".join(c["content"] for c in fssai_chunks)
    assert await store.get_cached_answer("k-fssai", 7) is None
    assert await store.get_cached_answer("k-mudra", 7) == "mudra answer"
    src = next(s for s in await store.list_sources() if s["id"] == "fssai_basic_info")
    assert src["last_changed_at"] is not None


@respx.mock
async def test_reembed_replaces_vectors_without_marking_the_text_changed(tmp_path):
    store = MemoryStore()
    mock_downloads(respx)
    await run_ingest(store, tmp_path, SOURCES[:1])
    await store.save_cached_answer("k", "answer", ["fssai_basic_info"])
    old = await store.active_version("fssai_basic_info")
    emb = FakeEmbedder()

    dl = ingest.Downloader(tmp_path / "raw", delay=0)
    out = await ingest.run(SOURCES[:1], store, emb, dl, reembed=True)
    await dl.close()

    assert out[0].status == "updated" and "embedded again" in out[0].detail
    assert emb.calls  # embedded even though the text is the same
    assert (await store.active_version("fssai_basic_info"))["id"] == old["id"]
    assert len(store.versions) == 1 and len(store.chunks) == out[0].chunks
    assert store.sources["fssai_basic_info"]["last_changed_at"] is None
    assert await store.get_cached_answer("k", 7) is None


@respx.mock
async def test_bad_downloads_fail_alone(tmp_path):
    store = MemoryStore()
    respx.get("https://www.fssai.gov.in/basic.html").mock(
        return_value=httpx.Response(200, text=JS_ONLY_HTML))
    respx.get("https://www.mudra.org.in/Offerings").mock(return_value=httpx.Response(404))
    respx.get("https://www.fssai.gov.in/label.pdf").mock(
        return_value=httpx.Response(200, text="<html>error page</html>"))
    extra = src("standup", "https://www.standupmitra.in/x")
    respx.get("https://www.standupmitra.in/x").mock(
        return_value=httpx.Response(200, text=MUDRA_HTML))

    out = {o.source_id: o for o in await run_ingest(store, tmp_path, SOURCES + [extra])}

    assert "no text found" in out["fssai_basic_info"].detail
    assert "HTTP 404" in out["mudra"].detail
    assert "expected a PDF" in out["fssai_labelling_regs"].detail
    assert out["standup"].status == "new"
    assert (await store.knowledge_stats())["sources"] == 1
    assert not (tmp_path / "raw" / "fssai_labelling_regs.pdf").exists()
    assert not (tmp_path / "raw" / "fssai_basic_info.html").exists()  # re-downloaded next time
    assert (tmp_path / "raw" / "standup.html").exists()


@respx.mock
async def test_embedding_failure_saves_nothing_and_a_rerun_finishes(tmp_path):
    store = MemoryStore()
    mock_downloads(respx)
    out = await run_ingest(store, tmp_path, SOURCES[:1],
                           embedder=FakeEmbedder(fail=EmbedderError("429 quota")))
    assert statuses(out) == {"fssai_basic_info": "failed"}
    assert store.versions == [] and store.chunks == []

    out = await run_ingest(store, tmp_path, SOURCES[:1])
    assert statuses(out) == {"fssai_basic_info": "new"}


async def test_watch_pages_are_not_ingested(tmp_path):
    watch = Source(id="fssai_news", title="FSSAI what's new", url="https://fssai.gov.in/n",
                   type="html", kind="watch_page")
    assert await run_ingest(MemoryStore(), tmp_path, [watch]) == []


@respx.mock
async def test_local_knowledge_file_survives_a_restart(tmp_path):
    path = tmp_path / "kb.json"
    store = MemoryStore(knowledge_file=path)
    await store.open()
    mock_downloads(respx)
    await run_ingest(store, tmp_path)
    emb = FakeEmbedder()
    [q] = await emb.embed(["MUDRA loans Shishu Kishore Tarun"], "query")
    before = await store.search_chunks(q, 2)

    again = MemoryStore(knowledge_file=path)
    await again.open()
    assert await again.knowledge_stats() == await store.knowledge_stats()
    assert await again.search_chunks(q, 2) == before
    assert isinstance((await again.list_sources())[0]["last_checked_at"], datetime)


# ---------------------------------------------------------------- search

async def ingested_store(tmp_path) -> MemoryStore:
    store = MemoryStore()
    with respx.mock:
        mock_downloads(respx)
        await run_ingest(store, tmp_path)
    return store


async def test_search_returns_the_right_source_with_its_details(tmp_path):
    store = await ingested_store(tmp_path)
    found = await rag_search.search("What must the food label show? ingredients net quantity",
                                    store, FakeEmbedder(), get_settings())
    top = found["results"][0]
    assert top["source_id"] == "fssai_labelling_regs"
    assert top["source_title"] == "FSSAI Labelling and Display Regulations"
    assert top["source_url"] == "https://www.fssai.gov.in/label.pdf"
    assert top["page"] == 1 and "ingredients" in top["text"]
    assert top["checked_on"] == datetime.now(timezone.utc).date().isoformat()
    assert top["review_status"] == "ok" and top["stale"] is False
    assert len(found["results"]) <= rag_search.DEFAULT_K

    found = await rag_search.search("MUDRA loan Shishu Kishore Tarun", store, FakeEmbedder(),
                                    get_settings())
    assert found["results"][0]["source_id"] == "mudra"


async def test_kannada_query_is_translated_first(tmp_path):
    store = await ingested_store(tmp_path)
    llm = FakeLLM("What is FSSAI registration?")
    emb = FakeEmbedder()
    found = await rag_search.search("FSSAI ಅಂದರೆ ಏನು?", store, emb, get_settings(), llm=llm)
    assert found["query_used"] == "What is FSSAI registration?"
    assert emb.calls[-1] == (["What is FSSAI registration?"], "query")
    assert found["results"][0]["source_id"] == "fssai_basic_info"

    await rag_search.search("what is FSSAI", store, emb, get_settings(), llm=llm)
    assert len(llm.calls) == 1  # English: no translation call


async def test_old_sources_are_flagged_stale(tmp_path):
    store = await ingested_store(tmp_path)
    store.sources["mudra"]["last_checked_at"] -= timedelta(days=40)
    found = await rag_search.search("MUDRA loan Shishu", store, FakeEmbedder(), get_settings())
    top = found["results"][0]
    assert top["source_id"] == "mudra" and top["stale"] is True


async def test_search_never_returns_superseded_versions(tmp_path):
    store = await ingested_store(tmp_path)
    # Pretend an old version's chunks are still there: they must not be found.
    store.versions.append({"id": 99, "source_id": "mudra", "sha256": "old",
                           "fetched_at": None, "status": "superseded", "text": ""})
    [vec] = await FakeEmbedder().embed(["secret old text about tarun"], "document")
    store.chunks.append({"version_id": 99, "source_id": "mudra", "chunk_index": 0,
                         "content": "secret old text about tarun", "page": None,
                         "embedding": vec})
    found = await rag_search.search("secret old text about tarun", store, FakeEmbedder(),
                                    get_settings())
    assert all("secret old" not in r["text"] for r in found["results"])


# ---------------------------------------------------------------- Gemini embeddings (respx)

EMBED_URL = "https://generativelanguage.googleapis.com/v1beta/models/emb-test:batchEmbedContents"


@respx.mock
async def test_gemini_embedder_request_and_retry():
    import json

    route = respx.post(EMBED_URL).mock(side_effect=[
        httpx.Response(429, json={"error": {"code": 429, "message": "slow down",
                                            "status": "RESOURCE_EXHAUSTED"}}),
        httpx.Response(200, json={"embeddings": [{"values": [3.0] + [0.0] * (EMBED_DIM - 1)},
                                                 {"values": [0.0, 4.0] + [0.0] * (EMBED_DIM - 2)}]}),
    ])
    emb = GeminiEmbedder("fake-key", "emb-test", 10, retry_delay=0)
    vectors = await emb.embed(["a", "b"], "query")

    assert route.call_count == 2
    assert vectors[0][0] == 1.0 and vectors[1][1] == 1.0  # normalised
    body = json.loads(route.calls.last.request.content)
    assert [r["taskType"] for r in body["requests"]] == ["RETRIEVAL_QUERY"] * 2
    assert body["requests"][0]["outputDimensionality"] == EMBED_DIM


@respx.mock
async def test_gemini_embedder_wrong_size_or_bad_key_is_an_error():
    respx.post(EMBED_URL).mock(side_effect=[
        httpx.Response(200, json={"embeddings": [{"values": [1.0, 2.0]}]}),
        httpx.Response(400, json={"error": {"code": 400, "message": "API key not valid",
                                            "status": "INVALID_ARGUMENT"}}),
    ])
    emb = GeminiEmbedder("fake-key", "emb-test", 10, retry_delay=0)
    with pytest.raises(EmbedderError, match="expected 768"):
        await emb.embed(["a"], "document")
    with pytest.raises(EmbedderError, match="400"):
        await emb.embed(["a"], "document")


@pytest.mark.parametrize("task,message,waits,ok", [
    ("document", "Quota exceeded. Please retry in 13.5s.", [14.5], True),  # waits as asked
    ("query", "Quota exceeded. Please retry in 13.5s.", [0], True),  # she is waiting: short
    ("document", "Quota exceeded. Please retry in 5h2m1.5s.", [], False),  # daily quota: stop
])
@respx.mock
async def test_gemini_embedder_quota_wait(monkeypatch, task, message, waits, ok):
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr("app.rag.embed.asyncio.sleep", fake_sleep)
    respx.post(EMBED_URL).mock(side_effect=[
        httpx.Response(429, json={"error": {"code": 429, "message": message,
                                            "status": "RESOURCE_EXHAUSTED"}}),
        httpx.Response(200, json={"embeddings": [{"values": [1.0] * EMBED_DIM}]}),
    ])
    emb = GeminiEmbedder("fake-key", "emb-test", 10, retry_delay=0)
    if ok:
        assert len(await emb.embed(["a"], task)) == 1
    else:
        with pytest.raises(EmbedderError, match="429"):
            await emb.embed(["a"], task)
    assert slept == waits


# ---------------------------------------------------------------- the search_knowledge tool

async def tool_ctx(tmp_path, embedder="fake", profile=None, language="en"):
    store = await ingested_store(tmp_path)
    user = await store.get_or_create_user("910000000001", "Test User")
    user.language = language
    profile = dict(BASE if profile is None else profile)
    await store.save_profile(user.id, profile, True)
    return tools.ToolContext(user=user, store=store, settings=get_settings(), profile=profile,
                             embedder=FakeEmbedder() if embedder == "fake" else embedder)


async def test_search_knowledge_tool(tmp_path):
    ctx = await tool_ctx(tmp_path)
    r = await tools.dispatch(ctx, "search_knowledge", {"query": "what is FSSAI registration"})
    assert r["ok"] and r["results"][0]["source_id"] == "fssai_basic_info"
    assert {"source_title", "source_url", "checked_on", "review_status", "stale", "text"} \
        <= set(r["results"][0])
    assert ctx.knowledge_results == r["results"]


@pytest.mark.parametrize("embedder,args,error", [
    (None, {"query": "fssai"}, "not set up"),
    ("fake", {"query": "  "}, "need a query"),
    (FakeEmbedder(fail=EmbedderError("429")), {"query": "fssai"}, "busy"),
])
async def test_search_knowledge_tool_errors(tmp_path, embedder, args, error):
    ctx = await tool_ctx(tmp_path, embedder=embedder)
    r = await tools.dispatch(ctx, "search_knowledge", args)
    assert error in r["error"]


async def test_search_knowledge_with_an_empty_knowledge_base(tmp_path):
    store = MemoryStore()
    user = await store.get_or_create_user("910000000001")
    ctx = tools.ToolContext(user=user, store=store, settings=get_settings(), profile={},
                            embedder=FakeEmbedder())
    r = await tools.dispatch(ctx, "search_knowledge", {"query": "fssai"})
    assert r["ok"] and r["results"] == [] and "nothing found" in r["note"]


# ---------------------------------------------------------------- answer cache

def test_cache_key():
    steps = ["udyam:todo", "fssai_basic:todo"]
    k = cache.cache_key("kn", "FSSAI ಅಂದರೆ ಏನು?", steps)
    assert k == cache.cache_key("kn", "  fssai   ಅಂದರೆ ಏನು ", list(reversed(steps)))
    assert k != cache.cache_key("hi", "FSSAI ಅಂದರೆ ಏನು?", steps)
    assert k != cache.cache_key("kn", "FSSAI ಅಂದರೆ ಏನು?", ["udyam:done", "fssai_basic:todo"])
    assert cache.cache_key("kn", "ok", steps) is None  # too short
    assert cache.cache_key("kn", "Udyam [tapped option: task_udyam]", steps) is None
    assert cache.cache_key("kn", "FSSAI ಅಂದರೆ ಏನು?", []) is None  # no roadmap yet


RESULT_OK = {"source_id": "a", "review_status": "ok", "stale": False}


@pytest.mark.parametrize("tools_used,results,attachments,expected", [
    (["search_knowledge"], [RESULT_OK], [], ["a"]),
    (["search_knowledge", "search_knowledge"], [RESULT_OK, {**RESULT_OK, "source_id": "b"}],
     [], ["a", "b"]),
    ([], [], [], None),                                           # no search: not cached
    (["search_knowledge", "mark_task"], [RESULT_OK], [], None),   # changed her data
    (["search_knowledge"], [], [], None),                         # nothing found
    (["search_knowledge"], [{**RESULT_OK, "review_status": "needs_review"}], [], None),
    (["search_knowledge"], [{**RESULT_OK, "stale": True}], [], None),
    (["search_knowledge"], [RESULT_OK], [{"type": "list"}], None),
])
def test_safe_sources(tools_used, results, attachments, expected):
    assert cache.safe_sources(tools_used, results, attachments) == expected


def search_then_answer(answer: str):
    return [calls(("search_knowledge", {"query": "what is FSSAI"})), answer]


async def test_repeated_question_is_answered_from_the_cache(tmp_path):
    ctx = await tool_ctx(tmp_path, language="kn")
    await roadmap.build(ctx.store, ctx.user.id, ctx.profile)
    answer = "FSSAI ಎಂದರೆ ಆಹಾರ ಸುರಕ್ಷತಾ ಪ್ರಾಧಿಕಾರ.\nಮೂಲ: FSSAI – Basic Registration"
    llm = FakeLLM(*search_then_answer(answer))

    first = await run_agent(ctx, "FSSAI ಅಂದರೆ ಏನು?", [], llm)
    assert first.text == answer and not first.from_cache and len(llm.calls) == 2

    ctx.knowledge_results.clear()
    second = await run_agent(ctx, "fssai ಅಂದರೆ ಏನು", [], llm)
    assert second.text == answer and second.from_cache and len(llm.calls) == 2  # no LLM call

    # Another business (different roadmap) doesn't get her answer.
    other = await tool_ctx(tmp_path, language="kn",
                           profile={**BASE, "category": "cosmetics_soap", "product": "soap"})
    other.store = ctx.store
    other_user = await ctx.store.get_or_create_user("910000000002")
    other_user.language = "kn"
    other.user = other_user
    await roadmap.build(ctx.store, other_user.id, other.profile)
    llm2 = FakeLLM(*search_then_answer("different"))
    assert (await run_agent(other, "FSSAI ಅಂದರೆ ಏನು?", [], llm2)).from_cache is False


async def test_not_cached_without_a_roadmap_or_when_a_source_needs_review(tmp_path):
    ctx = await tool_ctx(tmp_path)
    llm = FakeLLM(*search_then_answer("answer 1"), *search_then_answer("answer 2"))
    await run_agent(ctx, "what is FSSAI?", [], llm)          # no roadmap yet
    assert ctx.store.answer_cache == {}

    await roadmap.build(ctx.store, ctx.user.id, ctx.profile)
    for s in ctx.store.sources.values():
        s["review_status"] = "needs_review"
    ctx.knowledge_results.clear()
    await run_agent(ctx, "what is FSSAI?", [], llm)
    assert ctx.store.answer_cache == {}


async def test_cache_can_be_turned_off(tmp_path, set_env):
    set_env(ANSWER_CACHE_DAYS="0")
    ctx = await tool_ctx(tmp_path)
    ctx.settings = get_settings()
    await roadmap.build(ctx.store, ctx.user.id, ctx.profile)
    await run_agent(ctx, "what is FSSAI?", [], FakeLLM(*search_then_answer("a")))
    assert ctx.store.answer_cache == {}


# ---------------------------------------------------------------- through the webhook

def test_kannada_question_gets_a_kannada_answer_with_a_source_line(client, fake_llm, tmp_path):
    """The Phase 5 manual check, with a scripted LLM: "FSSAI ಅಂದರೆ ಏನು?"."""
    import asyncio

    store = asyncio.run(ingested_store(tmp_path))
    app_store = client.app.state.store
    app_store.sources, app_store.versions, app_store.chunks = (
        store.sources, store.versions, store.chunks)
    client.app.state.embedder = FakeEmbedder()
    choose_kannada(client)
    answer = ("FSSAI ಎಂದರೆ ಭಾರತದ ಆಹಾರ ಸುರಕ್ಷತಾ ಪ್ರಾಧಿಕಾರ. ಆಹಾರ ಮಾರಲು ನೋಂದಣಿ ಬೇಕು.\n"
              "Source: FSSAI – Basic Registration (checked 2026-12-22)")
    fake_llm.script += [calls(("search_knowledge", {"query": "what is FSSAI"})), answer]
    before = len(outbox(client))

    post(client, text_payload("FSSAI ಅಂದರೆ ಏನು?", "kb-1"))

    [msg] = outbox(client)[before:]
    assert msg["text"]["body"].endswith(
        "\nಮೂಲ: FSSAI – Basic Registration (ಪರಿಶೀಲಿಸಿದ್ದು 2026-12-22)")  # in her language
    tool_msg = fake_llm.calls[-1]["messages"][-1]
    assert tool_msg["name"] == "search_knowledge"
    assert tool_msg["content"]["results"][0]["source_id"] == "fssai_basic_info"
    assert "search_knowledge" in fake_llm.calls[-1]["system"]
    state = client.get("/dev/state", params={"wa_id": "910000000001"}).json()
    assert state["knowledge_base"]["chunks"] > 0 and state["knowledge_base"]["search_on"]


def test_prompt_has_no_legal_facts_and_explains_search():
    from app.agent import prompts
    from app.db import User

    system = prompts.build(User(id="u", wa_id="910000000001", language="kn"), BASE)
    assert "search_knowledge" in system and "needs_review" in system and "stale" in system
    assert "₹" not in system and "lakh" not in system and "1200000" not in system


def test_ingest_cli_without_keys_explains_what_to_set(capsys, monkeypatch, tmp_path):
    import asyncio

    monkeypatch.setattr(ingest, "RAW_DIR", tmp_path)
    assert asyncio.run(ingest.main([])) == 2
    assert "GEMINI_EMBED_MODEL" in capsys.readouterr().out
    assert asyncio.run(ingest.main(["--only", "nope"])) == 2


def test_ingest_cli_list(capsys):
    import asyncio

    assert asyncio.run(ingest.main(["--list"])) == 0
    out = capsys.readouterr().out
    assert "udyam_portal" in out and "not ingested" in out


def test_sources_path_is_in_the_repo():
    assert Path(ingest.RAW_DIR).parent.name == "knowledge"
