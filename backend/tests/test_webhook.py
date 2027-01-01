import hashlib
import hmac
import json

import httpx
import respx
from fastapi.testclient import TestClient

from tests.conftest import load_payload


def post(client, payload, headers=None):
    return client.post("/webhook", content=json.dumps(payload).encode(),
                       headers={"Content-Type": "application/json", **(headers or {})})


def outbox(client):
    return [r["payload"] for r in client.get("/dev/outbox").json()]


def text_payload(body, msg_id):
    p = load_payload("text")
    m = p["entry"][0]["changes"][0]["value"]["messages"][0]
    m["text"]["body"], m["id"] = body, msg_id
    return p


def button_payload(button_id, msg_id):
    p = load_payload("button_reply")
    m = p["entry"][0]["changes"][0]["value"]["messages"][0]
    m["interactive"]["button_reply"]["id"], m["id"] = button_id, msg_id
    return p


def choose_kannada(client):
    post(client, text_payload("hi", "m-hi"))
    post(client, button_payload("lang_kn", "m-lang"))


# ---------- health + verification ----------

def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_meta_verification_ok(client):
    r = client.get("/webhook", params={"hub.mode": "subscribe",
                                       "hub.verify_token": "test-verify-token",
                                       "hub.challenge": "12345"})
    assert r.status_code == 200
    assert r.text == "12345"


def test_meta_verification_wrong_token(client):
    r = client.get("/webhook", params={"hub.mode": "subscribe",
                                       "hub.verify_token": "wrong", "hub.challenge": "1"})
    assert r.status_code == 403


# ---------- signatures ----------

def test_valid_signature_accepted(set_env):
    set_env(WA_APP_SECRET="s3cret")
    body = json.dumps(load_payload("text")).encode()
    sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    from app.main import app
    with TestClient(app) as c:
        r = c.post("/webhook", content=body, headers={"X-Hub-Signature-256": sig})
    assert r.status_code == 200


def test_bad_or_missing_signature_rejected(set_env):
    set_env(WA_APP_SECRET="s3cret")
    from app.main import app
    with TestClient(app) as c:
        assert post(c, load_payload("text"), {"X-Hub-Signature-256": "sha256=bad"}).status_code == 403
        assert post(c, load_payload("text")).status_code == 403


def test_real_mode_without_app_secret_is_refused(set_env):
    set_env(DRY_RUN="false", WA_APP_SECRET="")
    from app.main import app
    with TestClient(app) as c:
        assert post(c, load_payload("text")).status_code == 403


# ---------- conversation flow ----------

def test_new_user_gets_language_buttons(client):
    r = post(client, load_payload("text"))
    assert r.json() == {"ok": True, "messages": 1}
    [msg] = outbox(client)
    assert msg["type"] == "interactive"
    ids = [b["reply"]["id"] for b in msg["interactive"]["action"]["buttons"]]
    assert ids == ["lang_kn", "lang_hi", "lang_en"]


def test_choose_language_then_agent_replies(client, fake_llm):
    choose_kannada(client)
    fake_llm.script.append("ಸರಿ!")
    post(client, text_payload("hello", "m-hello"))
    msgs = outbox(client)
    confirmation = msgs[1]["text"]["body"]
    assert "ಕನ್ನಡ" in confirmation                       # language confirmation
    assert "ಏನು ತಯಾರಿಸುತ್ತೀರಿ" in confirmation             # + first discovery question
    assert msgs[2]["text"]["body"] == "ಸರಿ!"
    # The agent got her message and the earlier conversation.
    sent = fake_llm.calls[0]["messages"]
    assert sent[-1] == {"role": "user", "content": "hello"}
    assert any("ಏನು ತಯಾರಿಸುತ್ತೀರಿ" in m["content"] for m in sent if m["role"] == "assistant")
    assert "Kannada" in fake_llm.calls[0]["system"]


def test_language_saved_on_user(client):
    choose_kannada(client)
    store = client.app.state.store
    assert store.users["910000000001"].language == "kn"


def test_duplicate_message_is_answered_once(client):
    p = load_payload("text")
    post(client, p)
    post(client, p)  # Meta retry with the same message id
    assert len(outbox(client)) == 1


def test_status_update_produces_no_reply(client):
    r = post(client, load_payload("status_only"))
    assert r.json()["messages"] == 0
    assert outbox(client) == []


def test_change_language_word_shows_buttons_again(client):
    choose_kannada(client)
    post(client, text_payload("ಭಾಷೆ", "m-change"))
    assert outbox(client)[-1]["type"] == "interactive"


def test_unsupported_type_gets_polite_reply(client):
    choose_kannada(client)
    post(client, load_payload("sticker"))
    assert outbox(client)[-1]["text"]["body"].startswith("ಕ್ಷಮಿಸಿ")


def test_local_voice_note_in_dry_run(client, fake_llm):
    choose_kannada(client)
    fake_llm.transcripts.append("hello")
    p = load_payload("audio_voice")
    p["entry"][0]["changes"][0]["value"]["messages"][0]["audio"]["id"] = "local:sample_hi.ogg"
    post(client, p)
    saved = next(m for m in client.app.state.store.messages
                 if m["content"].startswith("[voice note]"))
    assert saved["role"] == "user" and saved["meta"]["bytes"] > 0
    assert fake_llm.calls[0]["messages"][-1]["content"] == "[voice note] hello"


def test_local_photo_goes_to_agent_with_image(client, fake_llm):
    choose_kannada(client)
    p = load_payload("image")
    p["entry"][0]["changes"][0]["value"]["messages"][0]["image"]["id"] = "local:tiny.png"
    post(client, p)
    turn = fake_llm.calls[0]["messages"][-1]
    assert turn["content"].startswith("[user sent a photo]")
    data, mime = turn["image"]
    assert data.startswith(b"\x89PNG") and mime == "image/png"
    assert outbox(client)[-1]["text"]["body"] == "(fake reply)"


@respx.mock
def test_media_failure_sends_try_again(client):
    choose_kannada(client)
    respx.get(url__regex=r"https://graph\.facebook\.com/.*/1111111111").mock(
        return_value=httpx.Response(500, json={"error": "boom"}))
    post(client, load_payload("audio_voice"))
    assert outbox(client)[-1]["text"]["body"].startswith("ಕ್ಷಮಿಸಿ, ಏನೋ ತಪ್ಪಾಗಿದೆ")


def test_dev_outbox_hidden_in_real_mode(set_env):
    set_env(DRY_RUN="false")
    from app.main import app
    with TestClient(app) as c:
        assert c.get("/dev/outbox").status_code == 404


# ---------- Phase 2: agent wiring ----------

def test_agent_question_sent_as_buttons_and_saved(client, fake_llm):
    from tests.fakes import calls

    choose_kannada(client)
    fake_llm.script.append(calls(
        ("update_profile", {"product": "mango pickle", "category": "food"}),
        ("ask_with_buttons", {"question": "ನೀವು ಹಳ್ಳಿಯಲ್ಲಿ ಇದ್ದೀರಾ ಅಥವಾ ನಗರದಲ್ಲಿ?",
                              "options": [{"value": "rural", "title": "ಹಳ್ಳಿ"},
                                          {"value": "urban", "title": "ನಗರ"}]}),
        text="ಅದ್ಭುತ!"))
    post(client, text_payload("ನಾನು ಮಾವಿನ ಉಪ್ಪಿನಕಾಯಿ ಮಾಡುತ್ತೇನೆ", "m-1"))

    text_msg, buttons_msg = outbox(client)[-2:]
    assert text_msg["text"]["body"] == "ಅದ್ಭುತ!"
    action = buttons_msg["interactive"]["action"]["buttons"]
    assert [b["reply"]["id"] for b in action] == ["opt:rural", "opt:urban"]

    store = client.app.state.store
    user = store.users["910000000001"]
    assert store.profiles[user.id]["data"]["product"] == "mango pickle"
    saved = store.messages[-1]
    assert saved["role"] == "assistant" and "[options: ಹಳ್ಳಿ | ನಗರ]" in saved["content"]
    assert saved["meta"]["tools"] == ["update_profile", "ask_with_buttons"]


def test_tapping_an_option_tells_the_agent_the_value(client, fake_llm):
    choose_kannada(client)
    p = load_payload("button_reply")
    m = p["entry"][0]["changes"][0]["value"]["messages"][0]
    m["id"] = "m-tap"
    m["interactive"]["button_reply"] = {"id": "opt:rural", "title": "ಹಳ್ಳಿ"}
    post(client, p)
    assert fake_llm.calls[-1]["messages"][-1]["content"] == "ಹಳ್ಳಿ [tapped option: rural]"


def test_llm_down_sends_busy_message(client, fake_llm):
    from app.agent.llm import LLMUnavailable

    choose_kannada(client)
    fake_llm.script.append(LLMUnavailable("quota"))
    post(client, text_payload("hello", "m-busy"))
    assert outbox(client)[-1]["text"]["body"].startswith("ಕ್ಷಮಿಸಿ, ನಾನು ಈಗ ಸ್ವಲ್ಪ ಬ್ಯುಸಿ")


def test_returning_user_choosing_language_skips_welcome_question(client):
    choose_kannada(client)
    store = client.app.state.store
    user = store.users["910000000001"]
    store.profiles[user.id] = {"data": {"product": "soap"}, "is_complete": False}
    post(client, button_payload("lang_hi", "m-lang2"))
    body = outbox(client)[-1]["text"]["body"]
    assert "हिंदी" in body and "क्या बनाती" not in body


def test_no_llm_configured_sends_busy_message():
    """With no keys at all the app still starts and answers politely."""
    from app.main import app

    with TestClient(app) as c:
        post(c, text_payload("hi", "n-1"))
        post(c, button_payload("lang_en", "n-2"))
        post(c, text_payload("I make soap", "n-3"))
        assert outbox(c)[-1]["text"]["body"].startswith("Sorry, I'm a little busy")


def test_dev_state_shows_profile(client):
    choose_kannada(client)
    state = client.get("/dev/state", params={"wa_id": "910000000001"}).json()
    assert state["language"] == "kn" and state["profile"] == {}
    assert state["missing_fields"][0] == "product" and state["profile_complete"] is False


def test_scripted_hindi_discovery_reaches_complete_profile(client, fake_llm):
    """Shape of the Phase 2 manual acceptance test, with a scripted LLM."""
    from tests.fakes import calls

    def ask(q, *opts):
        return ("ask_with_buttons", {"question": q, "options": [
            {"value": v, "title": t} for v, t in opts]})

    post(client, text_payload("hi", "d-0"))
    post(client, button_payload("lang_hi", "d-1"))
    turns = [
        ("मैं घर पर आम का अचार बनाती हूँ",
         calls(("update_profile", {"product": "mango pickle", "category": "food"}),
               text="वाह! आप किस ज़िले और राज्य में रहती हैं?")),
        ("धारवाड़, कर्नाटक",
         calls(("update_profile", {"district": "Dharwad", "state": "Karnataka"}),
               ask("गाँव या शहर?", ("rural", "गाँव"), ("urban", "शहर")))),
        ("गाँव [tapped option: rural]",
         calls(("update_profile", {"area_type": "rural"}),
               text="आप कहाँ बेचती हैं?")),
        ("पड़ोस में और व्हाट्सऐप पर, महीने में करीब 8000 रुपये",
         calls(("update_profile", {"sells_where": ["neighbourhood", "instagram_whatsapp"],
                                   "monthly_sales_rs": 8000}),
               text="आगे क्या करना चाहती हैं?")),
        ("ऑनलाइन बेचना है, और दूसरे राज्यों में भी",
         calls(("update_profile", {"goals": ["sell_online"], "sells_outside_state": True}),
               text="क्या आपके पास आधार, पैन और बैंक खाता है?")),
        ("आधार और बैंक खाता है, पैन नहीं",
         calls(("update_profile", {"has_aadhaar": True, "has_bank_account": True,
                                   "has_pan": False}),
               text="धन्यवाद! अब आपका रोडमैप तैयार हो रहा है।")),
    ]
    for i, (said, step) in enumerate(turns):
        asks = any(c.name == "ask_with_buttons" for c in step.tool_calls)
        # After a tool step the agent loops once more for its reply, unless it asked
        # a button question (that ends the turn).
        fake_llm.script += [step] if asks else [step, "ठीक है"]
        post(client, text_payload(said, f"d-turn-{i}"))
    assert fake_llm.script == []

    state = client.get("/dev/state", params={"wa_id": "910000000001"}).json()
    assert state["profile_complete"] is True, state["missing_fields"]
    assert state["profile"]["monthly_sales_rs"] == 8000


def test_failed_delivery_is_logged_with_the_reason_and_a_masked_number(client, caplog):
    def report(statuses):
        return {"entry": [{"changes": [{"field": "messages", "value": {"statuses": statuses}}]}]}

    error = {"code": 131031, "title": "Business Account locked",
             "error_data": {"details": "Business account has been locked."}}
    assert post(client, report([{"status": "failed", "recipient_id": "910000001234",
                                 "errors": [error]}])).status_code == 200
    assert "Business account has been locked. (code 131031)" in caplog.text
    caplog.clear()
    assert post(client, report([{"status": "delivered", "recipient_id": "910000001234"}, ])
                ).status_code == 200
    assert post(client, report("odd")).status_code == 200
    assert "did not deliver" not in caplog.text
