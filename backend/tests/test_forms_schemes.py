"""Phase 7: form datasheets (Udyam, FSSAI Basic) and scheme matching, through the tools
and the webhook."""

from pathlib import Path

import pymupdf
import pytest
import yaml

from app.agent import tools
from app.config import get_settings
from app.db import MemoryStore
from app.forms import service as forms
from app.freshness import watch
from app.i18n.strings import STRINGS
from app.rag.sources import get_sources
from app.rules import engine, schemes
from tests.fakes import calls
from tests.test_roadmap import complete_profile
from tests.test_rules import BASE
from tests.test_webhook import choose_kannada, outbox, post, text_payload

pytestmark = pytest.mark.anyio

# Made-up values only (hard rule 6).
NAMED = {**BASE, "name": "Test Lakshmi", "business_name": "Test Home Foods",
         "social_category": "obc"}
FAKE_AADHAAR = "1234 5678 9012"
FAKE_PAN = "ABCDE1234F"


# ---------------------------------------------------------------- the YAML files

def test_forms_and_schemes_load():
    assert {f.rule_id for f in forms.get_forms()} == {"udyam", "fssai_basic"}
    ids = [s.id for s in schemes.get_schemes()]
    assert {"mudra", "pmegp_rural", "pmegp_urban", "standup_india"} <= set(ids)
    assert all(not s.verified for s in schemes.get_schemes())  # until a human checks


def test_scheme_and_form_sources_exist_and_are_documents():
    sources = {s.id: s for s in get_sources()}
    for item in (*schemes.get_schemes(), *forms.get_forms()):
        assert item.source_ids
        for sid in item.source_ids:
            assert sid in sources, f"unknown source {sid}"
            assert sources[sid].kind == "document"


def test_every_scheme_doc_has_strings():
    for s in schemes.get_schemes():
        for d in s.docs_needed:
            assert set(STRINGS[f"doc_{d}"]) == {"kn", "hi", "en"}


def _write(tmp_path: Path, items: list) -> Path:
    path = tmp_path / "x.yaml"
    path.write_text(yaml.safe_dump(items, allow_unicode=True), encoding="utf-8")
    return path


TEXT = {"en": "x", "hi": "x", "kn": "x"}
SCHEME = {"id": "test", "order": 1, "title": TEXT, "summary": TEXT, "benefit": TEXT,
          "who_can_apply": TEXT, "portal_url": "https://a.gov.in",
          "source_url": "https://a.gov.in", "source_title": "A", "verified": False}


@pytest.mark.parametrize("change, problem", [
    ({"when": {"colour": {"eq": "red"}}}, "unknown profile field"),
    ({"when": {"state": {"near": "x"}}}, "unknown operator"),
    ({"docs_needed": ["passport"]}, "doc_<key>"),
    ({"title": {**TEXT, "en": "x" * 30}}, "longer than 24"),
    ({"portal_url": "http://a.gov.in"}, "portal_url"),
    ({"benefit": None}, "benefit"),
])
def test_bad_scheme_is_an_error(tmp_path, change, problem):
    with pytest.raises(engine.RulesError, match=problem):
        schemes.load_schemes(_write(tmp_path, [{**SCHEME, **change}]))


def test_duplicate_scheme_ids_are_an_error(tmp_path):
    with pytest.raises(engine.RulesError, match="duplicate"):
        schemes.load_schemes(_write(tmp_path, [SCHEME, SCHEME]))


def _form(**change):
    form = {"rule_id": "udyam", "title": TEXT, "portal_url": "https://a.gov.in",
            "source_url": "https://a.gov.in", "source_title": "A", "verified": False,
            "steps": [TEXT] * 4, "fields": [{"label": TEXT, "from": "product"}]}
    return {**form, **change}


@pytest.mark.parametrize("form, problem", [
    (_form(rule_id="passport"), "unknown rules"),
    (_form(steps=[TEXT] * 3), "steps"),
    (_form(steps=[TEXT] * 7), "steps"),
    (_form(fields=[{"label": TEXT, "from": "colour"}]), "unknown profile field"),
    (_form(fields=[{"label": TEXT, "private": True, "from": "name"}]), "only one of"),
    (_form(fields=[{"label": TEXT, "private": True, "need": TEXT}]), "private field"),
    (_form(fields=[{"label": TEXT}]), "needs `need`"),
    (_form(fields=[{"label": TEXT, "format": "rupees", "need": TEXT}]), "only work with"),
])
def test_bad_form_is_an_error(tmp_path, form, problem):
    with pytest.raises(engine.RulesError, match=problem):
        forms.load_forms(_write(tmp_path, [form]))


def test_id_number_fields_are_private():
    for form in forms.get_forms():
        for f in form.fields:
            name = f.label.en.lower()
            if "aadhaar number" in name or name == "pan" or "bank account" in name:
                assert f.private, f"{form.rule_id}: {f.label.en} must be private"


# ---------------------------------------------------------------- scheme matching

def _ids(profile):
    return [s.id for s in schemes.match(profile)]


def test_schemes_for_a_rural_karnataka_pickle_maker():
    assert _ids(BASE) == ["mudra", "pmegp_rural", "standup_india", "karnataka_udyogini"]


def test_schemes_for_an_urban_soap_maker_outside_karnataka():
    profile = {**BASE, "product": "herbal soap", "category": "cosmetics_soap",
               "state": "Maharashtra", "district": "Pune", "area_type": "urban"}
    assert _ids(profile) == ["mudra", "pmegp_urban", "standup_india"]


def test_schemes_for_a_karnataka_tailor():
    profile = {**BASE, "product": "blouse stitching", "category": "textile",
               "area_type": "urban"}
    assert _ids(profile) == ["mudra", "pmegp_urban", "pm_vishwakarma", "standup_india",
                             "karnataka_udyogini"]


def test_no_schemes_for_an_incomplete_profile():
    profile = dict(BASE)
    del profile["area_type"]
    assert _ids(profile) == []


# ---------------------------------------------------------------- datasheets

def test_rupees_uses_indian_grouping():
    assert forms.rupees(1200000) == "₹12,00,000"
    assert forms.rupees(180000) == "₹1,80,000"
    assert forms.rupees(999) == "₹999"
    assert forms.rupees(123456789) == "₹12,34,56,789"


def test_scrub_masks_aadhaar_and_pan():
    out = forms.scrub(f"a {FAKE_AADHAAR} b {FAKE_PAN.lower()} c 123456789012")
    assert "1234" not in out and "abcde" not in out and "789012" not in out
    assert "XXXX XXXX XXXX" in out


def test_rows_use_her_profile_or_say_what_she_needs():
    form = forms.get_form("udyam")
    rows = {f.label.en: r for f, r in zip(form.fields, forms.rows_for(form, NAMED, "kn"))}
    assert rows["Name of enterprise"].value == "Test Home Foods"
    assert rows["Plant / unit location"].value == "Dharwad, Karnataka"
    assert rows["Turnover (yearly sales)"].value == "₹1,80,000"
    assert rows["Social category"].value == "OBC"
    assert rows["Major activity"].value.startswith("Manufacturing")
    assert rows["Do you have a GSTIN?"].value == "ಇಲ್ಲ (GST ಅನ್ವಯಿಸದಿದ್ದರೆ \"Exempted\")"
    assert rows["Gender"].value == "Female (ಮಹಿಳೆ)"
    assert rows["Aadhaar number"].private and rows["Aadhaar number"].value is None
    date_row = rows["Date of commencement of business"]
    assert date_row.value is None and "ಮಾರಾಟ" in date_row.need
    assert rows["Aadhaar number"].label == "Aadhaar number / ಆಧಾರ್ ಸಂಖ್ಯೆ"


def test_gst_yes_and_unknown_category_need():
    profile = {**BASE, "existing_registrations": ["gst"]}
    rows = {r.label: r for r in forms.rows_for(forms.get_form("udyam"), profile, "en")}
    assert rows["Do you have a GSTIN?"].value == "Yes"
    assert rows["Social category"].value is None
    assert rows["Name of enterprise"].need.startswith("A name for your business")


def test_datasheet_renders_with_profile_values():
    out = forms.render(forms.get_form("udyam"), NAMED, "kn")
    assert out.pdf.startswith(b"%PDF") and 1 <= out.pages <= 3
    assert len(out.pdf) < 400_000  # fonts are subset
    with pymupdf.open(stream=out.pdf, filetype="pdf") as doc:
        text = "".join(page.get_text() for page in doc)
        fonts = " ".join(f[3] for page in doc for f in page.get_fonts())
    assert "Test Home Foods" in text and "Dharwad, Karnataka" in text
    assert "₹1,80,000" in text and "udyamregistration.gov.in" in text
    assert "Noto Sans Kannada" in fonts
    # Shaped Kannada doesn't always map back to text: check the HTML for it.
    assert '<span class="kn">ಪೋರ್ಟಲ್‌ನಲ್ಲಿ ನೀವೇ ಟೈಪ್ ಮಾಡಿ' in out.html
    assert "ಅಧಿಕೃತ ವೆಬ್‌ಸೈಟ್‌ನಲ್ಲಿ ಖಚಿತಪಡಿಸಿಕೊಳ್ಳಿ" in out.html  # verified: false


def test_datasheet_never_contains_a_full_aadhaar_or_pan():
    # Even if an ID number slipped into her profile, it must not reach the PDF.
    leaky = {**NAMED, "name": f"Test {FAKE_AADHAAR}", "business_name": f"Shop {FAKE_PAN}",
             "district": "Dharwad 123456789012"}
    out = forms.render(forms.get_form("udyam"), leaky, "en")
    with pymupdf.open(stream=out.pdf, filetype="pdf") as doc:
        text = "".join(page.get_text() for page in doc)
    for secret in (FAKE_AADHAAR, FAKE_PAN, "123456789012", "5678 9012"):
        assert secret not in text and secret not in out.html
    assert "XXXX XXXX XXXX" in text


def test_fssai_datasheet_in_hindi():
    out = forms.render(forms.get_form("fssai_basic"), NAMED, "hi")
    assert out.pages >= 1
    assert '<span class="hi">आवेदक का नाम' in out.html
    assert "foscos.fssai.gov.in" in out.html and "Test Lakshmi" in out.html
    assert "पासपोर्ट साइज़ फ़ोटो" in out.html  # documents come from the rule


def test_steps_text_has_numbered_steps_and_the_link():
    form = forms.get_form("udyam")
    text = forms.steps_text(form, "en")
    assert text.startswith("*Udyam Registration: how to apply*")
    assert "1. Open udyamregistration.gov.in" in text and "\n5. " in text
    assert form.portal_url in text and "submit the form yourself" in text
    assert "Please confirm on the official website" in text


def test_freshness_alerts_name_schemes_and_forms():
    assert watch.affected_rules("udyam_portal") == ["udyam", "form:udyam"]
    assert "scheme:pmegp_rural" in watch.affected_rules("pmegp")


# ---------------------------------------------------------------- tools

async def make_ctx(profile=None, build=True):
    store = MemoryStore()
    user = await store.get_or_create_user("910000000001", "Test User")
    user.language = "kn"
    profile = dict(NAMED if profile is None else profile)
    await store.save_profile(user.id, profile, True)
    ctx = tools.ToolContext(user=user, store=store, settings=get_settings(), profile=profile)
    if build:
        await tools.dispatch(ctx, "build_roadmap", {})
    return ctx, store, user


async def test_send_datasheet_sends_steps_and_pdf():
    ctx, store, user = await make_ctx()
    result = await tools.dispatch(ctx, "send_datasheet", {"rule_id": "opt:task_udyam"})
    assert result["ok"] and result["verified"] is False
    assert result["portal_url"] == forms.get_form("udyam").portal_url
    assert len(result["steps"]) == 5
    text, doc = result["attachments"]
    assert text["type"] == "text" and text["body"].startswith("*ಉದ್ಯಮ್ ನೋಂದಣಿ")
    assert doc["type"] == "document" and doc["filename"] == "udyam-datasheet.pdf"
    assert doc["data"].startswith(b"%PDF") and "ಡೇಟಾಶೀಟ್" in doc["caption"]
    assert any("Date of commencement" in x for x in result["still_needed"])
    tasks = {tk["rule_id"]: tk for tk in await store.list_tasks(user.id)}
    assert tasks["udyam"]["status"] == "in_progress"
    assert result["official_sources"][0]["source_id"] == "udyam_portal"


async def test_send_datasheet_only_for_her_roadmap_steps():
    ctx, _, _ = await make_ctx()  # turnover fits Basic, so fssai_state isn't hers
    result = await tools.dispatch(ctx, "send_datasheet", {"rule_id": "gst_check"})
    assert "no datasheet" in result["error"] and result["datasheets"]
    soap = {**NAMED, "product": "neem soap", "category": "cosmetics_soap"}
    ctx, _, _ = await make_ctx(soap)
    result = await tools.dispatch(ctx, "send_datasheet", {"rule_id": "fssai_basic"})
    assert "not in her roadmap" in result["error"]


async def test_send_datasheet_needs_a_roadmap():
    profile = dict(NAMED)
    del profile["goals"]
    ctx, _, _ = await make_ctx(profile, build=False)
    result = await tools.dispatch(ctx, "send_datasheet", {"rule_id": "udyam"})
    assert result["missing_fields"] == ["goals"]


async def test_send_datasheet_saves_the_pdf_when_storage_works(monkeypatch):
    from app.whatsapp import media

    async def upload(path, data, mime, settings):
        return f"https://storage.example/{path}"

    monkeypatch.setattr(media, "upload_to_storage", upload)
    ctx, store, user = await make_ctx()
    await tools.dispatch(ctx, "send_datasheet", {"rule_id": "udyam"})
    docs = await store.list_documents(user.id)
    assert [d["kind"] for d in docs] == ["datasheet"]
    assert docs[0]["url"].endswith("-udyam-datasheet.pdf")


async def test_task_details_says_a_datasheet_is_available():
    ctx, _, _ = await make_ctx()
    assert (await tools.dispatch(ctx, "get_task_details",
                                 {"rule_id": "udyam"}))["datasheet_available"]
    assert "datasheet_available" not in await tools.dispatch(
        ctx, "get_task_details", {"rule_id": "create_label"})


async def test_match_schemes_tool():
    ctx, _, _ = await make_ctx()
    result = await tools.dispatch(ctx, "match_schemes", {})
    assert [s["id"] for s in result["schemes"]] == ["mudra", "pmegp_rural",
                                                    "standup_india", "karnataka_udyogini"]
    mudra = result["schemes"][0]
    assert mudra["title"] == "ಮುದ್ರಾ ಸಾಲ (PMMY)" and "₹50,000" in mudra["benefit"]
    assert mudra["verified"] is False and "ಆಧಾರ್ ಕಾರ್ಡ್" in mudra["documents"]
    assert result["udyam_done"] is False and "Udyam" in result["note"]
    assert "MAY be eligible" in result["note"]


async def test_match_schemes_knows_udyam_is_done():
    ctx, _, _ = await make_ctx({**NAMED, "existing_registrations": ["udyam"]})
    result = await tools.dispatch(ctx, "match_schemes", {})
    assert result["udyam_done"] is True and "suggest it" not in result["note"]


async def test_match_schemes_needs_a_complete_profile():
    profile = dict(NAMED)
    del profile["state"]
    ctx, _, _ = await make_ctx(profile, build=False)
    result = await tools.dispatch(ctx, "match_schemes", {})
    assert "state" in result["missing_fields"]


# ---------------------------------------------------------------- through the webhook

def test_how_do_i_apply_for_udyam_sends_steps_and_pdf(client, fake_llm):
    choose_kannada(client)
    complete_profile(client, NAMED)
    fake_llm.script += [calls(("build_roadmap", {})), "ok"]
    post(client, text_payload("ಅಷ್ಟೇ", "ds-1"))

    fake_llm.script += [calls(("get_task_details", {"rule_id": "udyam"})),
                        calls(("send_datasheet", {"rule_id": "udyam"})),
                        "ಈ PDF ನೋಡಿ ಪೋರ್ಟಲ್ ತುಂಬಿ."]
    before = len(outbox(client))
    post(client, text_payload("ಉದ್ಯಮ್‌ಗೆ ಅರ್ಜಿ ಹೇಗೆ ಹಾಕುವುದು?", "ds-2"))

    new = outbox(client)[before:]
    assert [m["type"] for m in new] == ["text", "text", "document"]
    assert new[0]["text"]["body"] == "ಈ PDF ನೋಡಿ ಪೋರ್ಟಲ್ ತುಂಬಿ."
    assert "udyamregistration.gov.in" in new[1]["text"]["body"]
    assert new[2]["document"]["filename"] == "udyam-datasheet.pdf"
    info = new[2]["document"]["_dry_run_media"]
    assert info["mime"] == "application/pdf" and info["bytes"] > 1000
    # The LLM saw that the steps were already sent.
    tool_turn = fake_llm.calls[-1]["messages"]
    assert "don't repeat the steps" in str(tool_turn)
    assert "attachments" not in str(tool_turn)


def test_prompt_mentions_the_new_tools():
    from app.agent import prompts
    text = prompts._RULES
    assert "send_datasheet" in text and "match_schemes" in text and "may be" in text
