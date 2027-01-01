"""Phase 3: voice. Speech-to-text, text-to-speech, ffmpeg, and the voice-note pipeline.

No live calls: Gemini, Groq and Sarvam are mocked with respx; gTTS is monkeypatched.
The ffmpeg tests use the real ffmpeg (or imageio-ffmpeg's copy from requirements-dev).
"""

import base64
import io
import json
import math
import struct
import wave

import httpx
import pytest
import respx

from app.agent.llm import GeminiProvider, GroqProvider, LLMClient, LLMUnavailable
from app.config import get_settings
from app.voice import audio, stt, tts
from tests.conftest import FIXTURES, load_payload
from tests.fakes import FakeLLM, calls
from tests.test_webhook import choose_kannada, outbox, post, text_payload

needs_ffmpeg = pytest.mark.skipif(audio.find_ffmpeg() is None,
                                  reason="ffmpeg not installed (pip install imageio-ffmpeg)")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gem-test:generateContent"
GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
SARVAM_URL = "https://api.sarvam.ai/text-to-speech"


def make_wav(seconds: float = 0.4, rate: int = 16000) -> bytes:
    """A short sine tone as WAV bytes (stands in for what a TTS engine returns)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(int(seconds * rate))))
    return buf.getvalue()


# ---------------------------------------------------------------- speakable text

def test_speakable_removes_links_emoji_formatting_and_notes():
    text = "*बढ़िया!* 🎉 यहाँ देखें: https://example.gov.in/page\nआगे बढ़ते हैं [options: हाँ | नहीं]"
    assert tts.speakable(text) == "बढ़िया! यहाँ देखें:. आगे बढ़ते हैं."


def test_speakable_cuts_at_last_full_sentence():
    sentence = "यह एक छोटा वाक्य है। "
    text = sentence * 40  # ~800 chars
    out = tts.speakable(text, max_chars=100)
    assert len(out) <= 100 and out.endswith("।")


def test_speakable_falls_back_to_word_boundary():
    out = tts.speakable("word " * 50, max_chars=42)
    assert len(out) <= 43 and out.endswith("…") and "wor…" not in out


def test_speakable_empty():
    assert tts.speakable("🎉 *  * https://x.in") == ""


# ---------------------------------------------------------------- ffmpeg

@needs_ffmpeg
@pytest.mark.anyio
async def test_ffmpeg_makes_valid_ogg_opus():
    ogg = await audio.to_ogg_opus(make_wav())
    assert ogg[:4] == b"OggS"
    assert b"OpusHead" in ogg[:200]  # Opus codec, which WhatsApp needs for voice notes


@needs_ffmpeg
@pytest.mark.anyio
async def test_ffmpeg_bad_input_raises():
    with pytest.raises(audio.AudioError):
        await audio.to_ogg_opus(b"this is not audio")


@pytest.mark.anyio
async def test_missing_ffmpeg_raises_clear_error(monkeypatch):
    monkeypatch.setattr(audio, "find_ffmpeg", lambda configured="ffmpeg": None)
    with pytest.raises(audio.AudioError, match="ffmpeg not found"):
        await audio.to_ogg_opus(make_wav())


# ---------------------------------------------------------------- text → speech

@needs_ffmpeg
@respx.mock
@pytest.mark.anyio
async def test_sarvam_used_when_key_set(set_env):
    s = set_env(SARVAM_API_KEY="fake-sarvam-key", SARVAM_TTS_MODEL="model-x",
                SARVAM_SPEAKER="voice-y")
    route = respx.post(SARVAM_URL).mock(return_value=httpx.Response(
        200, json={"request_id": "r1", "audios": [base64.b64encode(make_wav()).decode()]}))

    ogg = await tts.synthesize("ನಮಸ್ಕಾರ! 🙏", "kn", s)

    assert ogg[:4] == b"OggS"
    req = route.calls.last.request
    assert req.headers["api-subscription-key"] == "fake-sarvam-key"
    assert json.loads(req.content) == {"text": "ನಮಸ್ಕಾರ!", "target_language_code": "kn-IN",
                                       "model": "model-x", "speaker": "voice-y"}


@respx.mock
@pytest.mark.anyio
async def test_sarvam_without_model_or_speaker_sends_only_text_and_language(set_env):
    s = set_env(SARVAM_API_KEY="k")
    route = respx.post(SARVAM_URL).mock(return_value=httpx.Response(
        200, json={"audios": [base64.b64encode(b"RIFF....").decode()]}))
    assert await tts.sarvam_tts("नमस्ते", "hi", s) == b"RIFF...."
    assert json.loads(route.calls.last.request.content) == {
        "text": "नमस्ते", "target_language_code": "hi-IN"}


@needs_ffmpeg
@respx.mock
@pytest.mark.anyio
async def test_sarvam_failure_falls_back_to_gtts(set_env, monkeypatch):
    s = set_env(SARVAM_API_KEY="fake-sarvam-key")
    respx.post(SARVAM_URL).mock(return_value=httpx.Response(500, json={"error": "down"}))
    used = []
    monkeypatch.setattr(tts, "_gtts_mp3",
                        lambda text, lang, timeout: used.append((text, lang)) or make_wav())

    ogg = await tts.synthesize("नमस्ते", "hi", s)

    assert ogg[:4] == b"OggS" and used == [("नमस्ते.", "hi")]


@needs_ffmpeg
@pytest.mark.anyio
async def test_no_sarvam_key_uses_gtts_and_caps_length(monkeypatch):
    seen = []
    monkeypatch.setattr(tts, "_gtts_mp3",
                        lambda text, lang, timeout: seen.append((text, lang)) or make_wav())
    long_reply = "ಇದು ಒಂದು ವಾಕ್ಯ. " * 100

    ogg = await tts.synthesize(long_reply, "kn", get_settings())

    assert ogg[:4] == b"OggS"
    [(spoken, lang)] = seen
    assert lang == "kn" and len(spoken) <= 500


@pytest.mark.anyio
async def test_tts_all_engines_fail_raises():
    # No Sarvam key, and conftest makes gTTS fail (no network in tests).
    with pytest.raises(tts.TTSError):
        await tts.synthesize("hello", "en", get_settings())


@pytest.mark.anyio
async def test_tts_nothing_to_say_raises():
    with pytest.raises(tts.TTSError, match="Nothing to say"):
        await tts.synthesize("🎉", "en", get_settings())


# ---------------------------------------------------------------- speech → text

@pytest.mark.anyio
async def test_transcribe_passes_audio_and_language_hint():
    llm = FakeLLM()
    llm.transcripts.append('  "मैं अचार बनाती हूँ"  ')
    text = await stt.transcribe(b"OggS...", "audio/ogg; codecs=opus", "hi", llm)
    assert text == "मैं अचार बनाती हूँ"
    [c] = llm.transcribe_calls
    assert c["mime"] == "audio/ogg" and c["audio"] == b"OggS..." and c["language"] == "hi"
    assert "Hindi" in c["prompt"] and "Devanagari" in c["prompt"]


@pytest.mark.anyio
@pytest.mark.parametrize("heard", ["NO_SPEECH", "no_speech.", "", "  "])
async def test_transcribe_no_speech_returns_empty(heard):
    llm = FakeLLM()
    llm.transcripts.append(heard)
    assert await stt.transcribe(b"OggS", "audio/ogg", "kn", llm) == ""


@needs_ffmpeg
@pytest.mark.anyio
async def test_transcribe_converts_unsupported_formats_to_ogg():
    llm = FakeLLM()
    m4a = (FIXTURES / "media" / "hello.m4a").read_bytes()
    await stt.transcribe(m4a, "audio/mp4", "en", llm)
    [c] = llm.transcribe_calls
    assert c["mime"] == "audio/ogg" and c["audio"][:4] == b"OggS"


def gemini_text(text):
    return httpx.Response(200, json={"candidates": [{"content": {
        "role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}]})


@respx.mock
@pytest.mark.anyio
async def test_gemini_transcribe_sends_inline_audio():
    route = respx.post(GEMINI_URL).mock(return_value=gemini_text("ನಮಸ್ಕಾರ"))
    llm = LLMClient([GeminiProvider("fake-gemini-key", "gem-test", timeout_seconds=5)],
                    retry_delay=0)

    assert await llm.transcribe(b"OggS-audio", "audio/ogg", "PROMPT", "kn") == "ನಮಸ್ಕಾರ"

    body = json.loads(route.calls.last.request.content)
    [prompt_part, audio_part] = body["contents"][0]["parts"]
    assert prompt_part["text"] == "PROMPT"
    inline = audio_part["inlineData"]
    assert (inline.get("mimeType") or inline.get("mime_type")) == "audio/ogg"
    assert base64.b64decode(inline["data"]) == b"OggS-audio"
    assert "tools" not in body


@respx.mock
@pytest.mark.anyio
async def test_gemini_429_falls_back_to_groq_whisper():
    respx.post(GEMINI_URL).mock(return_value=httpx.Response(429, json={"error": {
        "code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}))
    groq_route = respx.post(GROQ_STT_URL).mock(
        return_value=httpx.Response(200, json={"text": " मैं अचार बनाती हूँ "}))
    llm = LLMClient([GeminiProvider("fake-gemini-key", "gem-test", timeout_seconds=5),
                     GroqProvider("fake-groq-key", "groq-test", 5, stt_model="whisper-test")],
                    retry_delay=0)

    assert await llm.transcribe(b"OggS", "audio/ogg", "PROMPT", "hi") == "मैं अचार बनाती हूँ"

    req = groq_route.calls.last.request
    assert req.headers["authorization"] == "Bearer fake-groq-key"
    assert b"whisper-test" in req.content and b'name="language"' in req.content


@pytest.mark.anyio
async def test_no_audio_provider_is_unavailable():
    llm = LLMClient([GroqProvider("k", "groq-test", 5)])  # Groq without an STT model
    with pytest.raises(LLMUnavailable, match="speech-to-text"):
        await llm.transcribe(b"OggS", "audio/ogg", "PROMPT", "hi")


# ---------------------------------------------------------------- pipeline

def voice_payload(media_id="local:sample_hi.ogg", msg_id="m-voice"):
    p = load_payload("audio_voice")
    m = p["entry"][0]["changes"][0]["value"]["messages"][0]
    m["audio"]["id"], m["id"] = media_id, msg_id
    return p


def test_voice_note_gets_transcript_text_and_voice_reply(client, fake_llm, fake_tts):
    choose_kannada(client)
    fake_llm.transcripts.append("ನಾನು ಉಪ್ಪಿನಕಾಯಿ ಮಾಡುತ್ತೇನೆ")
    fake_llm.script.append("ಅದ್ಭುತ! ನೀವು ಯಾವ ಜಿಲ್ಲೆಯಲ್ಲಿ ಇದ್ದೀರಿ?")
    before = len(outbox(client))

    post(client, voice_payload())

    new = outbox(client)[before:]
    assert [m["type"] for m in new] == ["text", "text", "audio"]
    assert new[0]["text"]["body"] == "🎤 _ನಾನು ಉಪ್ಪಿನಕಾಯಿ ಮಾಡುತ್ತೇನೆ_"
    assert new[1]["text"]["body"] == "ಅದ್ಭುತ! ನೀವು ಯಾವ ಜಿಲ್ಲೆಯಲ್ಲಿ ಇದ್ದೀರಿ?"
    assert new[2]["audio"]["_dry_run_media"]["mime"] == "audio/ogg"

    # The agent got the transcript, marked as a voice note.
    assert fake_llm.calls[0]["messages"][-1]["content"] == "[voice note] ನಾನು ಉಪ್ಪಿನಕಾಯಿ ಮಾಡುತ್ತೇನೆ"
    assert fake_llm.transcribe_calls[0]["language"] == "kn"
    assert fake_tts == [("ಅದ್ಭುತ! ನೀವು ಯಾವ ಜಿಲ್ಲೆಯಲ್ಲಿ ಇದ್ದೀರಿ?", "kn")]

    msgs = client.app.state.store.messages
    user_msg = next(m for m in msgs if m["content"].startswith("[voice note]"))
    assert user_msg["meta"]["transcript"] == "ನಾನು ಉಪ್ಪಿನಕಾಯಿ ಮಾಡುತ್ತೇನೆ"
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["meta"]["voice_reply"] is True


def test_voice_reply_reads_out_buttons_and_comes_before_them(client, fake_llm, fake_tts):
    choose_kannada(client)
    fake_llm.script.append(calls(("ask_with_buttons", {
        "question": "ನೀವು ಹಳ್ಳಿಯಲ್ಲಿ ಇದ್ದೀರಾ ಅಥವಾ ನಗರದಲ್ಲಿ?",
        "options": [{"title": "ಹಳ್ಳಿ", "value": "rural"},
                    {"title": "ನಗರ", "value": "urban"}]}), text="ಸರಿ!"))
    before = len(outbox(client))

    post(client, voice_payload())

    new = outbox(client)[before:]
    assert [m["type"] for m in new] == ["text", "text", "audio", "interactive"]
    [(spoken, _)] = fake_tts
    assert spoken == "ಸರಿ!\nನೀವು ಹಳ್ಳಿಯಲ್ಲಿ ಇದ್ದೀರಾ ಅಥವಾ ನಗರದಲ್ಲಿ?\nಹಳ್ಳಿ, ನಗರ"


def test_voice_note_with_no_speech_asks_again(client, fake_llm, fake_tts):
    choose_kannada(client)
    fake_llm.transcripts.append("NO_SPEECH")

    post(client, voice_payload())

    assert outbox(client)[-1]["text"]["body"].startswith("🎤 ಕ್ಷಮಿಸಿ, ನಿಮ್ಮ ಧ್ವನಿ ಸಂದೇಶ")
    assert fake_llm.calls == [] and fake_tts == []


def test_voice_note_when_stt_unavailable_says_busy(client, fake_llm, fake_tts):
    choose_kannada(client)
    fake_llm.transcripts.append(LLMUnavailable("quota"))

    post(client, voice_payload())

    assert outbox(client)[-1]["text"]["body"].startswith("ಕ್ಷಮಿಸಿ, ನಾನು ಈಗ ಸ್ವಲ್ಪ ಬ್ಯುಸಿ")
    assert fake_llm.calls == []


def test_tts_failure_still_sends_text(client, fake_llm):
    # No fake_tts: no Sarvam key and gTTS is blocked in tests, so TTS fails.
    choose_kannada(client)
    before = len(outbox(client))
    post(client, voice_payload())
    new = outbox(client)[before:]
    assert [m["type"] for m in new] == ["text", "text"]
    assert new[1]["text"]["body"] == "(fake reply)"
    assert client.app.state.store.messages[-1]["meta"]["voice_reply"] is False


def test_text_message_gets_no_voice_reply(client, fake_llm, fake_tts):
    choose_kannada(client)
    before = len(outbox(client))
    post(client, text_payload("ನಮಸ್ಕಾರ", "m-text"))
    assert [m["type"] for m in outbox(client)[before:]] == ["text"]
    assert fake_tts == [] and fake_llm.transcribe_calls == []


def test_dry_run_saves_outbound_voice_note_to_disk(client, fake_llm, fake_tts):
    choose_kannada(client)
    post(client, voice_payload())
    info = outbox(client)[-1]["audio"]["_dry_run_media"]
    from pathlib import Path
    saved = Path(info["saved_to"])
    assert saved.read_bytes() == b"OggS-fake-voice" and saved.suffix == ".ogg"
    assert saved.is_relative_to(get_settings().dry_run_media_path)


@needs_ffmpeg
def test_full_voice_flow_with_real_ffmpeg(client, fake_llm, monkeypatch):
    """Everything real except the network: gTTS returns a WAV, ffmpeg converts it."""
    monkeypatch.setattr(tts, "_gtts_mp3", lambda text, lang, timeout: make_wav())
    choose_kannada(client)
    post(client, voice_payload())
    info = outbox(client)[-1]["audio"]["_dry_run_media"]
    from pathlib import Path
    assert Path(info["saved_to"]).read_bytes()[:4] == b"OggS"
