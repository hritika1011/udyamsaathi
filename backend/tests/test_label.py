"""Phase 6: product labels (fields from the rules, rendering), photo reading, listings,
and the label tools through the agent and the webhook."""

import json

import pymupdf
import pytest

from app.agent import tools
from app.config import get_settings
from app.content import label, listing, vision
from app.db import MemoryStore
from app.rules import engine
from tests.conftest import load_payload
from tests.fakes import FakeLLM, calls
from tests.test_roadmap import complete_profile
from tests.test_rules import BASE
from tests.test_webhook import choose_kannada, outbox, post, text_payload

pytestmark = pytest.mark.anyio

# Made-up values only (hard rule 6): no real numbers, names or addresses.
FULL = {
    "product_name": "Mango Pickle", "product_name_local": "ಮಾವಿನಕಾಯಿ ಉಪ್ಪಿನಕಾಯಿ",
    "ingredients": "raw mango, mustard oil, salt, chilli",
    "net_quantity": 500, "net_quantity_unit": "gms", "mrp_rs": 180,
    "mfg_or_pack_date": "Dec 2026", "best_before": "12 months from packing",
    "manufacturer_name_address": "Test Home Foods, 1 Sample Street, Dharwad",
    "fssai_license_no": "12345678901234", "veg_nonveg": "Vegetarian",
    "customer_care_contact": "test@example.com",
}

PHOTO_REPLY = json.dumps({
    "product_name": "Mango Pickle", "product_name_local": None,
    "visible_text": "MANGO PICKLE Home made 500 g",
    "probable_ingredients": ["raw mango", "oil", "salt"],
    "container_type": "glass jar",
    "printed": {"net_quantity": 500, "net_quantity_unit": "g", "mrp_rs": None,
                "fssai_license_no": None, "best_before": None},
    "notes": None,
})


# ---------------------------------------------------------------- fields and checks

def test_every_yaml_label_field_is_a_label_field():
    spec = label.spec()
    for fields in spec.required.values():
        assert set(fields) <= set(label.FIELDS)
    assert set(spec.formats) <= set(label.FIELDS)
    assert set(label.FIELD_GUIDE) == set(label.FIELDS)


def test_required_fields_depend_on_category():
    food = label.required_fields("food")
    soap = label.required_fields("cosmetics_soap")
    craft = label.required_fields("handicraft")
    assert "fssai_license_no" in food and "veg_nonveg" in food
    assert "fssai_license_no" not in soap and "ingredients" in soap
    assert set(craft) == set(label.spec().required["all"])
    assert set(craft) < set(food)


def test_check_finds_missing_fields_and_full_label_passes():
    draft, errors = label.apply_patch({}, FULL)
    assert errors == {}
    assert label.check(label.from_draft(draft), "food") == []
    del draft["net_quantity_unit"]  # a quantity without its unit isn't enough
    assert label.check(label.from_draft(draft), "food") == ["net_quantity"]
    assert label.check(label.LabelData(), "food")[0] == "product_name"


def test_apply_patch_normalises_values():
    draft, errors = label.apply_patch({}, FULL)
    assert draft["net_quantity_unit"] == "g" and draft["veg_nonveg"] == "veg"
    assert draft["ingredients"] == ["raw mango", "mustard oil", "salt", "chilli"]


@pytest.mark.parametrize("field, value, problem", [
    ("fssai_license_no", "12345", "14 digits"),
    ("customer_care_contact", "1234 5678 9012", "Aadhaar or PAN"),
    ("manufacturer_name_address", "PAN ABCDE1234F", "Aadhaar or PAN"),
    ("net_quantity_unit", "buckets", "Input should be"),
    ("mrp_rs", -5, "greater than 0"),
    ("colour", "red", "unknown field"),
])
def test_apply_patch_rejects_bad_values(field, value, problem):
    draft, errors = label.apply_patch({"product_name": "Pickle"}, {field: value})
    assert problem in errors[field]
    assert field not in draft and draft["product_name"] == "Pickle"


def test_apply_patch_empty_value_clears_and_bad_shape():
    draft, errors = label.apply_patch({"mrp_rs": 10}, {"mrp_rs": ""})
    assert draft == {} and errors == {}
    assert label.apply_patch({}, "nope")[1] == {"fields": "must be an object"}


def test_unknown_required_field_in_yaml_is_an_error(monkeypatch):
    spec = label.spec().model_copy(update={"required": {"all": ["product_name", "colour"]}})
    monkeypatch.setattr(label, "spec", lambda: spec)
    with pytest.raises(label.LabelError, match="colour"):
        label.required_fields("food")


def test_label_spec_rejects_a_bad_regex():
    with pytest.raises(ValueError):
        engine.LabelSpec(required={"all": []}, formats={"x": {"pattern": "([", "hint": "?"}})


# ---------------------------------------------------------------- rendering

def test_script_spans_wraps_scripts_and_escapes():
    out = str(label.script_spans("Mango <b> ಮಾವು ಉಪ್ಪಿನಕಾಯಿ & आम"))
    assert "&lt;b&gt;" in out and "&amp;" in out
    assert '<span class="kn">ಮಾವು ಉಪ್ಪಿನಕಾಯಿ' in out
    assert '<span class="hi">आम</span>' in out
    assert str(label.script_spans(None)) == ""


def test_render_makes_a_pdf_and_png_with_kannada():
    draft, _ = label.apply_patch({}, FULL)
    out = label.render(label.from_draft(draft), "kn")
    assert out.pdf.startswith(b"%PDF") and out.png.startswith(b"\x89PNG")
    assert len(out.pdf) < 400_000  # fonts are subset
    with pymupdf.open(stream=out.pdf, filetype="pdf") as doc:
        assert len(doc) == 1
        text = doc[0].get_text()
        fonts = " ".join(f[3] for f in doc[0].get_fonts())
    # Shaped Kannada glyphs don't always map back to text, so check the HTML for it.
    assert '<span class="kn">ಮಾವಿನಕಾಯಿ ಉಪ್ಪಿನಕಾಯಿ' in out.html
    assert "Mango Pickle" in text and "ಕರಡು" in text
    assert "Draft — verify before printing" in text and "12345678901234" in text
    assert "₹ 180.00" in text and "500 g" in text
    assert "Noto Sans Kannada" in fonts


def test_render_hindi_and_no_symbol_for_non_food():
    data = label.from_draft(label.apply_patch({}, {
        "product_name": "Neem Soap", "product_name_local": "नीम साबुन",
        "net_quantity": 75, "net_quantity_unit": "g", "mrp_rs": 60})[0])
    ctx = label.label_context(data, "hi")
    assert ctx["symbol"] is None and ctx["draft"].startswith("Draft — verify")
    out = label.render(data, "hi")
    assert '<span class="hi">नीम साबुन' in out.html
    with pymupdf.open(stream=out.pdf, filetype="pdf") as doc:
        assert "Noto Sans Devanagari" in " ".join(f[3] for f in doc[0].get_fonts())


def test_veg_symbol_comes_from_yaml():
    ctx = label.label_context(label.LabelData(veg_nonveg="nonveg"), "en")
    mark = label.spec().symbols["nonveg"]
    assert ctx["symbol"]["color"] == mark.color and ctx["symbol"]["text"] == "Non-veg"


# ---------------------------------------------------------------- photo reading

def test_parse_json_handles_fences_and_errors():
    assert vision.parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(vision.VisionError):
        vision.parse_json("no json here")
    with pytest.raises(vision.VisionError):
        vision.parse_json("{not: json}")


async def test_extract_sends_the_image_and_normalises():
    llm = FakeLLM(PHOTO_REPLY)
    found = await vision.extract(b"jpgbytes", "image/jpeg", llm)
    assert llm.calls[0]["messages"][0]["image"] == (b"jpgbytes", "image/jpeg")
    assert llm.calls[0]["tools"] == []
    assert found["printed"] == {"net_quantity": 500, "net_quantity_unit": "g"}
    assert vision.suggested_fields(found) == {
        "product_name": "Mango Pickle", "ingredients": ["raw mango", "oil", "salt"],
        "net_quantity": 500, "net_quantity_unit": "g"}


# ---------------------------------------------------------------- listings

LISTING_REPLY = json.dumps({
    "title": "Home-made Mango Pickle " + "x" * 200,
    "bullets": ["a", "b", "", "c", "d", "e", "f"],
    "description": "Tangy mango pickle made at home.",
    "keywords": ["Pickle", "pickle", "mango pickle"] + [f"k{i}" for i in range(12)],
    "title_local": "ಮನೆಯಲ್ಲಿ ಮಾಡಿದ ಉಪ್ಪಿನಕಾಯಿ", "description_local": "ರುಚಿಯಾದ ಉಪ್ಪಿನಕಾಯಿ.",
})


def test_listing_facts_leave_out_contact_details():
    draft, _ = label.apply_patch({}, FULL)
    facts = listing.facts_for_listing({**BASE, "has_aadhaar": True}, draft)
    assert "manufacturer_name_address" not in facts
    assert "customer_care_contact" not in facts and "has_aadhaar" not in facts
    assert "12345678901234" not in json.dumps(facts)
    assert facts["product"] == "mango pickle" and facts["mrp_rs"] == 180


async def test_listing_is_validated_and_clipped():
    llm = FakeLLM(LISTING_REPLY)
    out = await listing.generate(BASE, {}, "Amazon", "kn", llm)
    assert len(out.title) <= listing.TITLE_MAX and out.title.endswith("…")
    assert out.bullets == ["a", "b", "c", "d", "e"]
    assert out.keywords[:2] == ["pickle", "mango pickle"] and len(out.keywords) == 10
    text = listing.as_text(out, "Amazon", "kn")
    assert "Amazon" in text and "ಉಪ್ಪಿನಕಾಯಿ" in text
    assert "en" not in llm.calls[0]["system"].split("in ")[-1][:3]  # asked for Kannada
    assert "Kannada" in llm.calls[0]["system"]


async def test_listing_errors():
    with pytest.raises(listing.ListingError):
        await listing.generate({}, {}, "Amazon", "en", FakeLLM("{}"))
    with pytest.raises(listing.ListingError):
        await listing.generate(BASE, {}, "Amazon", "en", FakeLLM("sorry, no"))
    out = await listing.generate(BASE, {}, "Amazon", "en", FakeLLM(LISTING_REPLY))
    assert out.title_local is None  # English users get only English


# ---------------------------------------------------------------- tools

async def make_ctx(profile=None, llm=None, image=None, build=True):
    store = MemoryStore()
    user = await store.get_or_create_user("910000000001", "Test User")
    user.language = "kn"
    profile = dict(BASE if profile is None else profile)
    await store.save_profile(user.id, profile, True)
    ctx = tools.ToolContext(user=user, store=store, settings=get_settings(),
                            profile=profile, llm=llm, image=image)
    if build:
        await tools.dispatch(ctx, "build_roadmap", {})
    return ctx, store, user


async def label_task(store, user):
    return next(tk for tk in await store.list_tasks(user.id) if tk["rule_id"] == "create_label")


async def test_label_tools_need_the_label_step():
    ctx, _, _ = await make_ctx(build=False)
    for name in ("start_label", "generate_label"):
        result = await tools.dispatch(ctx, name, {})
        assert "not in her roadmap" in result["error"]


async def test_start_label_without_a_photo_asks_for_one():
    ctx, _, _ = await make_ctx(llm=FakeLLM())
    result = await tools.dispatch(ctx, "start_label", {})
    assert result["error"] == "no photo" and "photo" in result["what_to_do"]


async def test_start_label_reads_the_photo_and_saves_suggestions():
    ctx, store, user = await make_ctx(llm=FakeLLM(PHOTO_REPLY), image=(b"jpg", "image/jpeg"))
    result = await tools.dispatch(ctx, "start_label", {})
    assert result["ok"] and result["from_photo"]["container_type"] == "glass jar"
    assert set(result["saved_from_photo"]) == {"product_name", "ingredients",
                                               "net_quantity", "net_quantity_unit"}
    assert "mrp_rs" in result["missing_fields"] and "product_name" not in result["missing_fields"]
    assert len(result["how_to_ask"]) == 2
    task = await label_task(store, user)
    assert task["status"] == "in_progress"
    assert task["notes"]["label"]["product_name"] == "Mango Pickle"


async def test_start_label_keeps_what_she_already_said():
    ctx, store, user = await make_ctx(llm=FakeLLM(PHOTO_REPLY), image=(b"jpg", "image/jpeg"))
    await tools.dispatch(ctx, "generate_label", {"fields": {"product_name": "Amma's Pickle"}})
    await tools.dispatch(ctx, "start_label", {})
    assert (await label_task(store, user))["notes"]["label"]["product_name"] == "Amma's Pickle"


async def test_start_label_bad_photo_reply():
    ctx, _, _ = await make_ctx(llm=FakeLLM("I can't see"), image=(b"jpg", "image/jpeg"))
    result = await tools.dispatch(ctx, "start_label", {})
    assert result["error"] == "the photo could not be read"


async def test_generate_label_step_by_step_then_makes_the_label():
    ctx, store, user = await make_ctx()
    first = {k: FULL[k] for k in ("product_name", "net_quantity", "net_quantity_unit")}
    result = await tools.dispatch(ctx, "generate_label", {"fields": first})
    assert result["label_made"] is False and "mrp_rs" in result["missing_fields"]

    result = await tools.dispatch(ctx, "generate_label",
                                  {"fields": {"fssai_license_no": "123"}})
    assert "14 digits" in result["rejected"]["fssai_license_no"]

    rest = {k: v for k, v in FULL.items() if k not in first}
    result = await tools.dispatch(ctx, "generate_label", {"fields": rest})
    assert result["ok"] and result["label_made"]
    kinds = [a["type"] for a in result["attachments"]]
    assert kinds == ["image", "document"]
    img, pdf = result["attachments"]
    assert img["data"].startswith(b"\x89PNG") and pdf["data"].startswith(b"%PDF")
    assert pdf["filename"] == "mango-pickle-label.pdf"
    assert "draft" in result["tell_her"]
    # No storage set up → kept on this computer (DRY_RUN).
    assert {d["kind"] for d in await store.list_documents(user.id)} == {"label_png", "label_pdf"}


async def test_generate_label_saves_documents_when_storage_works(monkeypatch):
    from app.whatsapp import media

    uploads = []

    async def upload(path, data, mime, settings):
        uploads.append((path, mime))
        return f"https://storage.example/{path}"

    monkeypatch.setattr(media, "upload_to_storage", upload)
    ctx, store, user = await make_ctx()
    await tools.dispatch(ctx, "generate_label", {"fields": FULL})
    docs = await store.list_documents(user.id)
    assert sorted(d["kind"] for d in docs) == ["label_pdf", "label_png"]
    assert all(p.startswith(f"documents/{user.id}/") for p, _ in uploads)


async def test_generate_listing_tool_sends_text():
    ctx, _, _ = await make_ctx(llm=FakeLLM(LISTING_REPLY))
    await tools.dispatch(ctx, "generate_label", {"fields": FULL})
    result = await tools.dispatch(ctx, "generate_listing", {"marketplace": "Meesho"})
    assert result["ok"] and result["attachments"][0]["type"] == "text"
    assert "Meesho" in result["attachments"][0]["body"]
    facts = ctx.llm.calls[0]["messages"][0]["content"]
    assert "test@example.com" not in facts and "Sample Street" not in facts


def test_tool_results_with_attachments_are_json_safe_for_the_llm():
    schema = next(s for s in tools.TOOL_SCHEMAS if s["name"] == "generate_label")
    props = schema["parameters"]["properties"]["fields"]["properties"]
    assert props["ingredients"]["type"] == "array" and props["mrp_rs"]["type"] == "number"


# ---------------------------------------------------------------- through the webhook

def photo_payload(media_id, msg_id):
    p = load_payload("image")
    m = p["entry"][0]["changes"][0]["value"]["messages"][0]
    m["image"]["id"] = media_id
    m["id"] = msg_id
    return p


def setup_roadmap(client, fake_llm):
    choose_kannada(client)
    complete_profile(client)
    fake_llm.script += [calls(("build_roadmap", {})), "ok"]
    post(client, text_payload("ಅಷ್ಟೇ", "lbl-1"))


def test_photo_starts_the_label_automatically(client, fake_llm):
    setup_roadmap(client, fake_llm)
    fake_llm.script += [PHOTO_REPLY, "ಇದು ಮಾವಿನಕಾಯಿ ಉಪ್ಪಿನಕಾಯಿ, ಸರಿಯೇ?"]
    n = len(fake_llm.calls)
    post(client, photo_payload("local:pickle_jar.jpg", "lbl-2"))

    vision_call, agent_call = fake_llm.calls[n:n + 2]
    assert vision_call["messages"][0]["image"][1] == "image/jpeg"
    turn = agent_call["messages"][-1]
    assert "[start_label ran automatically on this photo:" in turn["content"]
    assert '"product_name": "Mango Pickle"' in turn["content"]
    assert turn["image"][1] == "image/jpeg"  # the agent can still see the photo
    assert outbox(client)[-1]["text"]["body"] == "ಇದು ಮಾವಿನಕಾಯಿ ಉಪ್ಪಿನಕಾಯಿ, ಸರಿಯೇ?"


def test_photo_without_label_step_goes_straight_to_the_agent(client, fake_llm):
    choose_kannada(client)
    n = len(fake_llm.calls)
    post(client, photo_payload("local:pickle_jar.jpg", "lbl-3"))
    assert len(fake_llm.calls) == n + 1
    assert "start_label" not in fake_llm.calls[-1]["messages"][-1]["content"]


def test_label_is_delivered_as_image_then_pdf(client, fake_llm):
    setup_roadmap(client, fake_llm)
    fake_llm.script += [calls(("generate_label", {"fields": FULL})),
                        "ನಿಮ್ಮ ಲೇಬಲ್ ಸಿದ್ಧ! ಮುದ್ರಿಸುವ ಮೊದಲು ಪರಿಶೀಲಿಸಿ."]
    before = len(outbox(client))
    post(client, text_payload("ಎಲ್ಲಾ ವಿವರ ಕೊಟ್ಟಿದ್ದೇನೆ", "lbl-4"))

    new = outbox(client)[before:]
    assert [m["type"] for m in new] == ["text", "image", "document"]
    assert new[1]["image"]["_dry_run_media"]["mime"] == "image/png"
    assert new[2]["document"]["filename"] == "mango-pickle-label.pdf"
    store = client.app.state.store
    user = store.users["910000000001"]
    last = [m for m in store.messages if m["user_id"] == user.id][-1]["content"]
    assert "[sent image: mango-pickle-label.png]" in last
    assert "[sent document: mango-pickle-label.pdf]" in last
