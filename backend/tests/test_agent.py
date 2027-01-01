import pytest

from app.agent import tools
from app.agent.loop import MAX_STEPS, run_agent
from app.config import get_settings
from app.db import MemoryStore
from tests.fakes import FakeLLM, calls

pytestmark = pytest.mark.anyio


async def make_ctx(language="hi", profile=None):
    store = MemoryStore()
    user = await store.get_or_create_user("910000000001", "Test User")
    user.language = language
    if profile:
        await store.save_profile(user.id, profile, False)
    ctx = tools.ToolContext(user=user, store=store, settings=get_settings(),
                            profile=await store.get_profile(user.id))
    return ctx, store, user


async def test_update_profile_then_reply():
    ctx, store, user = await make_ctx()
    llm = FakeLLM(calls(("update_profile", {"product": "mango pickle", "category": "food"})),
                  "बहुत बढ़िया! आप किस ज़िले में रहती हैं?")
    result = await run_agent(ctx, "मैं घर पर आम का अचार बनाती हूँ", [], llm)

    assert result.text.startswith("बहुत बढ़िया")
    assert result.steps == 2 and result.tools_used == ["update_profile"]
    assert await store.get_profile(user.id) == {"product": "mango pickle", "category": "food"}
    # The tool result went back to the LLM, and the next prompt shows the new profile.
    tool_msg = llm.calls[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["content"]["missing_fields"][0] == "state"
    assert "mango pickle" in llm.calls[1]["system"]
    assert "(ask for all of them together): state, district" in llm.calls[1]["system"]


async def test_invalid_patch_is_reported_to_llm_not_crashing():
    ctx, store, user = await make_ctx()
    llm = FakeLLM(calls(("update_profile", {"category": "jewellery", "state": "Karnataka"})),
                  "ok")
    await run_agent(ctx, "x", [], llm)
    result = llm.calls[1]["messages"][-1]["content"]
    assert result["ok"] is False and "category" in result["rejected"]
    assert result["saved"] == ["state"]
    assert await store.get_profile(user.id) == {"state": "Karnataka"}


async def test_ask_with_buttons_ends_the_turn():
    ctx, *_ = await make_ctx()
    llm = FakeLLM(calls(
        ("update_profile", {"state": "Karnataka", "district": "Dharwad"}),
        ("ask_with_buttons", {"question": "आप गाँव में रहती हैं या शहर में?",
                              "options": [{"value": "rural", "title": "गाँव"},
                                          {"value": "urban", "title": "शहर"}]}),
        text="बढ़िया!"))
    result = await run_agent(ctx, "धारवाड़, कर्नाटक", [], llm)

    assert len(llm.calls) == 1  # no extra LLM call after the question
    assert result.text == "बढ़िया!"
    [att] = result.attachments
    assert att["type"] == "buttons" and att["body"].startswith("आप गाँव")
    assert att["buttons"] == [("opt:rural", "गाँव"), ("opt:urban", "शहर")]
    assert ctx.profile["district"] == "Dharwad"


async def test_more_than_three_buttons_become_a_list():
    ctx, *_ = await make_ctx()
    options = [{"value": v, "title": v} for v in
               ["neighbourhood", "shops", "instagram_whatsapp", "marketplace", "exhibitions"]]
    llm = FakeLLM(calls(("ask_with_buttons", {"question": "कहाँ बेचती हैं?", "options": options})))
    result = await run_agent(ctx, "x", [], llm)
    [att] = result.attachments
    assert att["type"] == "list" and len(att["rows"]) == 5
    assert att["button_text"] == "चुनें"  # default label in her language
    assert att["rows"][2]["id"] == "opt:instagram_whatsapp"


async def test_only_one_question_per_turn():
    ctx, *_ = await make_ctx()
    q = {"question": "?", "options": [{"value": "yes", "title": "हाँ"}]}
    llm = FakeLLM(calls(("ask_with_buttons", q), ("ask_with_buttons", q)))
    result = await run_agent(ctx, "x", [], llm)
    assert len(result.attachments) == 1


async def test_bad_question_args_let_the_llm_try_again():
    ctx, *_ = await make_ctx()
    llm = FakeLLM(calls(("ask_with_buttons", {"question": "", "options": []})), "सवाल")
    result = await run_agent(ctx, "x", [], llm)
    assert "error" in llm.calls[1]["messages"][-1]["content"]
    assert result.text == "सवाल" and result.attachments == []


async def test_unknown_tool_returns_error_to_llm():
    ctx, *_ = await make_ctx()
    llm = FakeLLM(calls(("send_rocket", {})), "ok")
    result = await run_agent(ctx, "x", [], llm)
    assert llm.calls[1]["messages"][-1]["content"] == {"error": "unknown tool 'send_rocket'"}
    assert result.text == "ok"


async def test_loop_stops_at_step_limit():
    ctx, *_ = await make_ctx()
    llm = FakeLLM(default=calls(("update_profile", {})))  # never stops calling tools
    result = await run_agent(ctx, "x", [], llm)
    assert len(llm.calls) == MAX_STEPS == 6
    assert result.hit_step_limit
    assert result.text.startswith("माफ़ कीजिए")  # try_again in Hindi


async def test_empty_reply_becomes_try_again():
    ctx, *_ = await make_ctx(language="en")
    result = await run_agent(ctx, "x", [], FakeLLM(""))
    assert result.text == "Sorry, something went wrong. Please try again."


async def test_history_is_passed_and_capped():
    ctx, *_ = await make_ctx()
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"}
               for i in range(30)]
    llm = FakeLLM("ok")
    await run_agent(ctx, "now", history, llm)
    sent = llm.calls[0]["messages"]
    assert len(sent) == 13 and sent[0]["content"] == "m18" and sent[-1]["content"] == "now"


async def test_prompt_rules():
    from app.agent import prompts

    ctx, _, user = await make_ctx(language="kn")
    system = prompts.build(user, {"product": "soap", "category": "cosmetics_soap"})
    assert "Kannada" in system
    assert "(ask for all of them together): state, district" in system
    assert "Never ask for Aadhaar" in system
    full = {f: True for f in tools.profile_service.REQUIRED_FIELDS}
    assert "THE PROFILE IS COMPLETE" in prompts.build(user, full)


def test_tool_schemas_cover_every_profile_field():
    props = tools.TOOL_SCHEMAS[0]["parameters"]["properties"]
    assert set(props) == set(tools.profile_service.ALL_FIELDS)
    assert props["category"]["enum"] == ["food", "cosmetics_soap", "handicraft", "textile",
                                         "other"]
    assert props["goals"]["type"] == "array" and "enum" in props["goals"]["items"]
    assert props["monthly_sales_rs"]["type"] == "integer"
    assert props["has_pan"]["type"] == "boolean"


def test_option_ids():
    assert tools.option_id("Instagram / WhatsApp", 0) == "opt:instagram_whatsapp"
    assert tools.option_id("हाँ", 1) == "opt:2"  # non-English value → position
    assert tools.option_value("opt:food") == "food"
    assert tools.option_value("lang_kn") is None


async def test_category_is_worked_out_not_asked():
    ctx, _, _ = await make_ctx()
    result = await tools._update_profile(ctx, {"product": "mango pickle"})
    assert "category" in result["do_now"]
    result = await tools._update_profile(ctx, {"category": "food"})
    assert "do_now" not in result
