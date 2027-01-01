"""LLM layer. The real Gemini and Groq SDKs are used, with their HTTP calls mocked by respx."""

import json

import httpx
import pytest
import respx

from app.agent.llm import (GeminiProvider, GroqProvider, LLMClient, LLMUnavailable, ToolCall,
                           create_llm, to_gemini_contents, to_groq_messages)
from app.agent.tools import TOOL_SCHEMAS

pytestmark = pytest.mark.anyio

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gem-test:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MESSAGES = [{"role": "user", "content": "मैं अचार बनाती हूँ"}]


def gemini():
    return GeminiProvider("fake-gemini-key", "gem-test", timeout_seconds=5)


def groq():
    return GroqProvider("fake-groq-key", "groq-test", timeout_seconds=5)


def gemini_429():
    return httpx.Response(429, json={"error": {"code": 429, "message": "quota exceeded",
                                               "status": "RESOURCE_EXHAUSTED"}})


def gemini_ok_with_tool_call():
    return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [
        {"text": "ठीक है"},
        {"functionCall": {"name": "update_profile",
                          "args": {"product": "pickle", "category": "food"}},
         "thoughtSignature": "c2lnbmF0dXJl"},
    ]}, "finishReason": "STOP"}]})


def groq_ok(text="नमस्ते", tool_calls=None):
    msg = {"role": "assistant", "content": text}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return httpx.Response(200, json={
        "id": "x", "object": "chat.completion", "created": 0, "model": "groq-test",
        "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
    })


@respx.mock
async def test_gemini_tool_call_parsed_and_request_well_formed():
    route = respx.post(GEMINI_URL).mock(return_value=gemini_ok_with_tool_call())
    resp = await LLMClient([gemini()], retry_delay=0).generate("SYSTEM", MESSAGES, TOOL_SCHEMAS)

    assert resp.provider == "gemini" and resp.text == "ठीक है"
    [call] = resp.tool_calls
    assert call.name == "update_profile" and call.args == {"product": "pickle",
                                                           "category": "food"}
    body = json.loads(route.calls.last.request.content)
    assert body["systemInstruction"]["parts"][0]["text"] == "SYSTEM"
    names = [d["name"] for d in body["tools"][0]["functionDeclarations"]]
    assert names == ["update_profile", "ask_with_buttons", "ask_with_list", "build_roadmap",
                     "get_roadmap", "get_task_details", "mark_task", "search_knowledge",
                     "start_label", "generate_label", "generate_listing",
                     "send_datasheet", "match_schemes", "send_journey_link"]
    assert route.calls.last.request.headers["x-goog-api-key"] == "fake-gemini-key"


@respx.mock
async def test_gemini_429_retries_once_then_falls_back_to_groq():
    g = respx.post(GEMINI_URL).mock(return_value=gemini_429())
    q = respx.post(GROQ_URL).mock(return_value=groq_ok("नमस्ते"))
    llm = LLMClient([gemini(), groq()], retry_delay=0)

    resp = await llm.generate("SYSTEM", MESSAGES, TOOL_SCHEMAS)
    assert resp.provider == "groq" and resp.text == "नमस्ते"
    assert g.call_count == 2 and q.call_count == 1
    body = json.loads(q.calls.last.request.content)
    assert body["messages"][0] == {"role": "system", "content": "SYSTEM"}
    assert body["tools"][0]["function"]["name"] == "update_profile"

    # Gemini is now cooling down: the next turn goes straight to Groq.
    await llm.generate("SYSTEM", MESSAGES, TOOL_SCHEMAS)
    assert g.call_count == 2 and q.call_count == 2


@respx.mock
async def test_gemini_5xx_then_success_on_retry():
    g = respx.post(GEMINI_URL).mock(side_effect=[
        httpx.Response(503, json={"error": {"code": 503, "message": "overloaded",
                                            "status": "UNAVAILABLE"}}),
        gemini_ok_with_tool_call()])
    resp = await LLMClient([gemini(), groq()], retry_delay=0).generate("S", MESSAGES, [])
    assert resp.provider == "gemini" and g.call_count == 2


@respx.mock
async def test_non_retryable_error_falls_back_without_retry():
    g = respx.post(GEMINI_URL).mock(return_value=httpx.Response(
        400, json={"error": {"code": 400, "message": "bad model", "status": "INVALID_ARGUMENT"}}))
    respx.post(GROQ_URL).mock(return_value=groq_ok())
    resp = await LLMClient([gemini(), groq()], retry_delay=0).generate("S", MESSAGES, [])
    assert resp.provider == "groq" and g.call_count == 1


@respx.mock
async def test_groq_tool_calls_parsed():
    respx.post(GROQ_URL).mock(return_value=groq_ok(None, tool_calls=[{
        "id": "call_1", "type": "function",
        "function": {"name": "update_profile", "arguments": '{"state": "Karnataka"}'}}]))
    resp = await LLMClient([groq()], retry_delay=0).generate("S", MESSAGES, TOOL_SCHEMAS)
    assert resp.tool_calls == [ToolCall(id="call_1", name="update_profile",
                                        args={"state": "Karnataka"})]


@respx.mock
async def test_everything_failing_raises_unavailable():
    respx.post(GEMINI_URL).mock(return_value=gemini_429())
    respx.post(GROQ_URL).mock(return_value=httpx.Response(429, json={"error": {"message": "x"}}))
    with pytest.raises(LLMUnavailable):
        await LLMClient([gemini(), groq()], retry_delay=0).generate("S", MESSAGES, [])


@respx.mock
async def test_photo_turn_never_goes_to_groq():
    respx.post(GEMINI_URL).mock(return_value=gemini_429())
    q = respx.post(GROQ_URL).mock(return_value=groq_ok())
    msgs = [{"role": "user", "content": "[user sent a photo]", "image": (b"\x89PNG", "image/png")}]
    with pytest.raises(LLMUnavailable):
        await LLMClient([gemini(), groq()], retry_delay=0).generate("S", msgs, [])
    with pytest.raises(LLMUnavailable):
        await LLMClient([groq()], retry_delay=0).generate("S", msgs, [])
    assert q.call_count == 0


async def test_no_keys_means_unavailable():
    llm = create_llm(__import__("app.config", fromlist=["get_settings"]).get_settings())
    assert llm.providers == []
    with pytest.raises(LLMUnavailable):
        await llm.generate("S", MESSAGES, [])


def test_create_llm_order(set_env):
    s = set_env(GEMINI_API_KEY="k", GEMINI_MODEL="m", GROQ_API_KEY="k2", GROQ_MODEL="m2")
    assert [p.name for p in create_llm(s).providers] == ["gemini", "groq"]
    s = set_env(GEMINI_API_KEY="", GROQ_API_KEY="k2", GROQ_MODEL="m2")
    assert [p.name for p in create_llm(s).providers] == ["groq"]


# ---------- message conversion ----------

CONVERSATION = [
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": "", "tool_calls": [
        ToolCall("c1", "update_profile", {"product": "soap"}),
        ToolCall("c2", "ask_with_buttons", {"question": "?", "options": []})]},
    {"role": "tool", "tool_call_id": "c1", "name": "update_profile", "content": {"ok": True}},
    {"role": "tool", "tool_call_id": "c2", "name": "ask_with_buttons", "content": {"ok": True}},
]


def test_to_gemini_groups_tool_results():
    contents = to_gemini_contents(CONVERSATION)
    assert [c.role for c in contents] == ["user", "model", "user"]
    assert [p.function_call.name for p in contents[1].parts] == ["update_profile",
                                                                 "ask_with_buttons"]
    assert [p.function_response.name for p in contents[2].parts] == ["update_profile",
                                                                     "ask_with_buttons"]


def test_to_gemini_merges_repeated_user_turns_and_adds_image():
    contents = to_gemini_contents([
        {"role": "user", "content": "a"},
        {"role": "user", "content": "b", "image": (b"img", "image/jpeg")}])
    assert len(contents) == 1 and len(contents[0].parts) == 3
    assert contents[0].parts[2].inline_data.mime_type == "image/jpeg"


def test_to_gemini_replays_raw_content():
    from google.genai import types

    raw = types.Content(role="model", parts=[types.Part(
        function_call=types.FunctionCall(name="update_profile", args={}),
        thought_signature=b"sig")])
    contents = to_gemini_contents([{"role": "assistant", "content": "", "tool_calls": [],
                                    "raw": {"provider": "gemini", "content": raw}}])
    assert contents[0].parts[0].thought_signature == b"sig"


def test_to_groq_messages():
    out = to_groq_messages("SYS", CONVERSATION)
    assert out[0] == {"role": "system", "content": "SYS"}
    assert out[2]["tool_calls"][0]["function"] == {"name": "update_profile",
                                                   "arguments": '{"product": "soap"}'}
    assert out[3] == {"role": "tool", "tool_call_id": "c1", "content": '{"ok": true}'}


@respx.mock
@pytest.mark.parametrize("must_call", [True, False])
async def test_must_call_forces_a_tool(must_call):
    g = respx.post(GEMINI_URL).mock(return_value=gemini_ok_with_tool_call())
    q = respx.post(GROQ_URL).mock(return_value=groq_ok())
    for provider in (gemini(), groq()):
        await LLMClient([provider], retry_delay=0).generate("S", MESSAGES, TOOL_SCHEMAS,
                                                            must_call=must_call)
    config = json.loads(g.calls.last.request.content).get("toolConfig")
    assert config == ({"functionCallingConfig": {"mode": "ANY"}} if must_call else None)
    choice = json.loads(q.calls.last.request.content)["tool_choice"]
    assert choice == ("required" if must_call else "auto")
