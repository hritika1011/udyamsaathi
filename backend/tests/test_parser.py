from app.whatsapp.parser import parse_webhook
from tests.conftest import load_payload


def test_text():
    [m] = parse_webhook(load_payload("text"))
    assert m.type == "text"
    assert m.text == "ನಮಸ್ಕಾರ"
    assert m.wa_id == "910000000001"
    assert m.wa_message_id == "wamid.TEXT1"
    assert m.profile_name == "Test User"
    assert m.timestamp == 1766300000


def test_voice_note():
    [m] = parse_webhook(load_payload("audio_voice"))
    assert m.type == "audio"
    assert m.media_id == "1111111111"
    assert m.mime_type.startswith("audio/ogg")
    assert m.is_voice is True


def test_image_with_caption():
    [m] = parse_webhook(load_payload("image"))
    assert m.type == "image"
    assert m.media_id == "2222222222"
    assert m.text == "mango pickle"


def test_button_reply():
    [m] = parse_webhook(load_payload("button_reply"))
    assert m.type == "interactive"
    assert m.interactive_id == "lang_kn"
    assert m.text == "ಕನ್ನಡ"


def test_list_reply():
    [m] = parse_webhook(load_payload("list_reply"))
    assert m.type == "interactive"
    assert m.interactive_id == "task_fssai"


def test_template_quick_reply_button_is_interactive():
    [m] = parse_webhook(load_payload("template_button"))
    assert m.type == "interactive"
    assert m.raw_type == "button"
    assert m.interactive_id == "remind_ok"


def test_unknown_type_is_other():
    [m] = parse_webhook(load_payload("sticker"))
    assert m.type == "other"
    assert m.raw_type == "sticker"


def test_status_updates_are_ignored():
    assert parse_webhook(load_payload("status_only")) == []


def test_garbage_is_ignored():
    assert parse_webhook({}) == []
    assert parse_webhook({"object": "page"}) == []
    assert parse_webhook({"object": "whatsapp_business_account", "entry": [{"changes": [
        {"field": "messages", "value": {"messages": [{"type": "text"}]}}]}]}) == []
