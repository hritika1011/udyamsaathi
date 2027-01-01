import json
import os
from pathlib import Path

import pytest

os.environ["UDYAM_IGNORE_ENV_FILE"] = "1"

FIXTURES = Path(__file__).parent / "fixtures"

# Safe defaults for every test: dry run, no database, no real keys.
TEST_ENV = {
    "DRY_RUN": "true",
    "DATABASE_URL": "",
    "WA_APP_SECRET": "",
    "WA_VERIFY_TOKEN": "test-verify-token",
    "WA_ACCESS_TOKEN": "test-access-token",
    "WA_PHONE_NUMBER_ID": "123456789",
    "WA_GRAPH_VERSION": "v21.0",
    "SUPABASE_URL": "",
    "SUPABASE_SERVICE_KEY": "",
    "SUPABASE_BUCKET": "media",
    "LOCAL_MEDIA_DIR": str(FIXTURES / "media"),
    "GEMINI_API_KEY": "",
    "GEMINI_MODEL": "",
    "GROQ_API_KEY": "",
    "GROQ_MODEL": "",
    "GROQ_STT_MODEL": "",
    "SARVAM_API_KEY": "",
    "SARVAM_TTS_MODEL": "",
    "SARVAM_SPEAKER": "",
    "SARVAM_BASE_URL": "https://api.sarvam.ai",
    "VOICE_REPLY_MAX_CHARS": "500",
    "GEMINI_EMBED_MODEL": "",
    "KNOWLEDGE_LOCAL_FILE": "",
    "ANSWER_CACHE_DAYS": "7",
    "SOURCE_STALE_DAYS": "30",
}


SDK_ENV_VARS = (
    "GOOGLE_API_KEY", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL",
    "GOOGLE_GENAI_API_VERSION", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE",
    "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "GOOGLE_GENAI_HTTP_CLIENT",
    "GROQ_BASE_URL",
)


@pytest.fixture(autouse=True)
def test_env(monkeypatch, tmp_path):
    from app.config import get_settings
    from app.voice import tts

    for k, v in TEST_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("DRY_RUN_MEDIA_DIR", str(tmp_path / "dryrun_media"))

    # gTTS calls Google over the network (via `requests`, which respx can't catch).
    def no_network_gtts(*args, **kwargs):
        raise RuntimeError("gTTS is disabled in tests; mock it")

    monkeypatch.setattr(tts, "_gtts_mp3", no_network_gtts)
    # The LLM SDKs read these on their own; a developer's laptop may have them set.
    for k in SDK_ENV_VARS:
        monkeypatch.delenv(k, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def set_env(monkeypatch):
    """Change settings inside a test: set_env(DRY_RUN="false")."""
    from app.config import get_settings

    def _set(**kwargs):
        for k, v in kwargs.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        return get_settings()

    return _set


@pytest.fixture
def anyio_backend():
    return "asyncio"


def load_payload(name: str) -> dict:
    return json.loads((FIXTURES / "payloads" / f"{name}.json").read_text())


@pytest.fixture
def fake_llm():
    """The LLM used by the `client` fixture. Tests can add steps: fake_llm.script.append(...)"""
    from tests.fakes import FakeLLM

    return FakeLLM()


@pytest.fixture
def fake_tts(monkeypatch):
    """Replace text-to-speech with a fake. Returns the list of (text, language) it was asked to say."""
    from app.voice import tts

    spoken = []

    async def synthesize(text, language, settings):
        spoken.append((text, language))
        return b"OggS-fake-voice"

    monkeypatch.setattr(tts, "synthesize", synthesize)
    return spoken


@pytest.fixture
def client(fake_llm):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        app.state.llm = fake_llm  # never call a real LLM in tests
        yield c
