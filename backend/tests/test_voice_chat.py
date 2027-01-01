"""The browser voice chat page (DRY_RUN only): same pipeline as WhatsApp, no network."""

import pytest

from app.whatsapp import media

WA = "910000000055"
SEND = f"/dev/voice-chat/send?wa_id={WA}"


def replies(resp):
    assert resp.status_code == 200, resp.text
    return resp.json()["replies"]


def test_voice_chat_conversation(client, fake_llm, fake_tts):
    assert "voice chat" in client.get("/dev/voice-chat").text
    [ask] = replies(client.post(SEND, json={"text": "hi"}))
    assert ask["type"] == "interactive"
    replies(client.post(SEND, json={"text": "English", "option_id": "lang_en"}))

    fake_llm.transcripts.append("I make mango pickle")
    fake_llm.script.append("Great! Which district are you in?")
    heard, text, audio = replies(client.post(SEND, content=b"OggS-recording",
                                             headers={"Content-Type": "audio/ogg"}))
    assert heard["text"]["body"] == "🎤 _I make mango pickle_"
    assert text["text"]["body"] == "Great! Which district are you in?"
    assert client.get(audio["media_url"]).content == b"OggS-fake-voice"
    assert media.dev_uploads == {}  # the recording isn't kept


def test_recording_before_language_is_chosen_is_not_kept(client):
    [ask] = replies(client.post(SEND, content=b"x", headers={"Content-Type": "audio/ogg"}))
    assert ask["type"] == "interactive"
    assert media.dev_uploads == {}


def test_voice_chat_rejects_bad_requests(client):
    assert client.post("/dev/voice-chat/send?wa_id=919999999999", json={}).status_code == 400
    assert client.post(SEND, content=b"not json").status_code == 400
    for name in ("missing.ogg", "..%2F..%2F.env", "x.txt"):
        assert client.get(f"/dev/voice-chat/media/{name}").status_code == 404


@pytest.mark.parametrize("method,url", [
    ("GET", "/dev/voice-chat"), ("POST", SEND),
    ("GET", f"/dev/voice-chat/history?wa_id={WA}"), ("GET", "/dev/voice-chat/media/a.ogg")])
def test_voice_chat_is_off_outside_dry_run(client, set_env, method, url):
    set_env(DRY_RUN="false")
    assert client.request(method, url).status_code == 404


@pytest.mark.parametrize("options", [
    [r'{title: \"Food\", value: \"food\"}, {title: \"Other\", value: \"other\"}'],
    '[{"title": "Food", "value": "food"}, {"title": "Other", "value": "other"}]',
    ["{'value': 'food', 'title': 'Food'}", "{'value': 'other', 'title': 'Other'}"],
])
def test_options_sent_as_code_like_text_are_read(options):
    from app.agent.tools import _clean_options

    assert [(o["title"], o["value"]) for o in _clean_options(options)] == [
        ("Food", "food"), ("Other", "other")]


def test_plain_and_unreadable_options():
    from app.agent.tools import _clean_options

    assert [o["title"] for o in _clean_options(["Yes", "No"])] == ["Yes", "No"]
    assert _clean_options(["{???}"]) == []


def test_taps_and_typing_are_spoken_when_asked(client, fake_llm, fake_tts):
    speak = SEND + "&speak=true"
    assert [r["type"] for r in replies(client.post(speak, json={"text": "hi"}))] == [
        "interactive"]  # no language yet, so nothing to speak
    text, audio = replies(client.post(speak, json={"text": "English", "option_id": "lang_en"}))
    assert (text["type"], audio["type"]) == ("text", "audio")
    assert client.get(audio["media_url"]).content == b"OggS-fake-voice"


def test_nothing_is_spoken_when_switched_off(client, fake_llm, fake_tts):
    replies(client.post(SEND, json={"text": "English", "option_id": "lang_en"}))
    fake_llm.transcripts.append("I make mango pickle")
    fake_llm.script.append("Great!")
    shown = replies(client.post(SEND + "&speak=false", content=b"OggS-recording",
                                headers={"Content-Type": "audio/ogg"}))
    assert [r["type"] for r in shown] == ["text", "text"]  # what was heard, then the reply


def test_photo_reaches_the_agent(client, fake_llm):
    replies(client.post(SEND, json={"text": "English", "option_id": "lang_en"}))
    fake_llm.script.append("Nice jar!")
    [text] = replies(client.post(SEND, content=b"jpeg", headers={"Content-Type": "image/jpeg"}))
    assert text["text"]["body"] == "Nice jar!"
    assert media.dev_uploads == {}


def test_options_written_as_text_become_buttons(client, fake_llm):
    replies(client.post(SEND, json={"text": "English", "option_id": "lang_en"}))
    fake_llm.script.append("**Great!**\n\nDo you have a PAN card?\n[options: Yes | No]")
    text, ask = replies(client.post(SEND, json={"text": "I make pickle"}))
    assert text["text"]["body"] == "*Great!*"
    assert ask["interactive"]["body"]["text"] == "Do you have a PAN card?"
    assert [b["reply"]["title"] for b in ask["interactive"]["action"]["buttons"]] == ["Yes", "No"]


def test_a_finished_step_is_really_saved(client, fake_llm):
    """The model says "recorded" without calling mark_task: it's sent back to save it."""
    from tests.fakes import calls

    link = client.post("/dev/demo_journey?language=en").json()["api"]
    path = link[link.index("/api/"):]
    send = "/dev/voice-chat/send?wa_id=910000000093"
    before = client.get(path).json()["progress"]["done"]
    fake_llm.script += ["Great, I have recorded it!",
                        calls(("mark_task", {"rule_id": "fssai_basic", "status": "done"})),
                        "Well done! Your food licence step is complete."]
    [text] = replies(client.post(send, json={"text": "My FSSAI registration is done"}))
    assert text["text"]["body"].startswith("Well done!")
    assert client.get(path).json()["progress"]["done"] == before + 1

    # For the check, the model has to choose: save a step, or say there's nothing to save.
    check = next(c for c in fake_llm.calls if c["must_call"])
    assert [tool["name"] for tool in check["tools"]] == ["mark_task", "nothing_to_save"]
    assert sum(c["must_call"] for c in fake_llm.calls) == 1

    # Not about a step: the check runs once, then the reply is sent.
    fake_llm.script += ["Hello!", calls(("nothing_to_save", {})), "Hello again!"]
    [text] = replies(client.post(send, json={"text": "I am done for today"}))
    assert text["text"]["body"] == "Hello again!"


def test_history_shows_the_last_conversation_without_system_notes(client, fake_llm, fake_tts):
    replies(client.post(SEND, json={"text": "English", "option_id": "lang_en"}))
    fake_llm.transcripts.append("I make pickle")
    fake_llm.script += ["Do you have a PAN card?\n[options: Yes | No]", "Good!"]
    client.post(SEND, content=b"OggS", headers={"Content-Type": "audio/ogg"})
    url = f"/dev/voice-chat/history?wa_id={WA}"
    welcome, said, asked = client.get(url).json()["messages"]
    assert said == {"role": "user", "text": "🎤 I make pickle", "options": []}
    assert asked == {"role": "assistant", "text": "Do you have a PAN card?",
                     "options": ["Yes", "No"]}
    client.post(SEND, json={"text": "Yes", "option_id": "opt:yes"})
    assert [m["text"] for m in client.get(url).json()["messages"]][-2:] == ["Yes", "Good!"]
    assert client.get("/dev/voice-chat/history?wa_id=919999999999").status_code == 400


def test_every_word_on_the_page_is_in_all_three_languages(client):
    import re

    page = client.get("/dev/voice-chat").text
    texts = page[page.index("const TEXT"):page.index("const TRY")]
    en, hi, kn = (set(re.findall(r"(?:[{,]|^)\s*(\w+): (?=[\"(])", block, re.M))
                  for block in re.split(r"\n  (?:en|hi|kn): ", texts)[1:])
    assert en == hi == kn and "send" in en
    assert set(re.findall(r'data-t="(\w+)"', page)) <= en


def test_documents_are_kept_on_this_computer_without_storage(client, fake_llm):
    from tests.fakes import calls

    link = client.post("/dev/demo_journey?language=hi").json()["api"]
    fake_llm.script += [calls(("send_datasheet", {"rule_id": "udyam"})), "यह रही आपकी डेटाशीट।"]
    client.post("/dev/voice-chat/send?wa_id=910000000092", json={"text": "उद्यम कैसे करूँ?"})
    [doc] = client.get(link[link.index("/api/"):]).json()["documents"]
    pdf = client.get(doc["url"][doc["url"].index("/dev/"):])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_no_english_or_internal_words_in_a_hindi_answer(client, fake_llm):
    replies(client.post(SEND, json={"text": "हिंदी", "option_id": "lang_hi"}))
    fake_llm.script.append("योग्यता (who_can_apply) जाँचें।\n\nSource: MUDRA (checked 2026-12-27)")
    [text] = replies(client.post(SEND, json={"text": "लोन?"}))
    assert text["text"]["body"] == "योग्यता जाँचें।\n\nस्रोत: MUDRA (जाँच की तारीख़ 2026-12-27)"


def test_urdu_letters_are_removed_from_a_hindi_answer(client, fake_llm):
    replies(client.post(SEND, json={"text": "हिंदी", "option_id": "lang_hi"}))
    fake_llm.script.append("بہت बढ़िया! آپ आपका प्लान तैयार है।")
    [text] = replies(client.post(SEND, json={"text": "लोन?"}))
    assert text["text"]["body"] == "बहुत बढ़िया! आपका प्लान तैयार है।"


def test_first_message_asks_for_everything_and_its_voice_is_made_once(client, fake_tts):
    for _ in range(2):
        body = client.post(SEND + "&speak=true", json={"text": "हिंदी", "option_id": "lang_hi"}).json()
        [text] = [m["text"]["body"] for m in body["replies"] if m["type"] == "text"]
    for word in ("ज़िला", "बेचती", "बिक्री", "लोन", "आधार"):
        assert word in text
    assert len(fake_tts) == 1
