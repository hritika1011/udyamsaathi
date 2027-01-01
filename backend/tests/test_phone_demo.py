"""scripts/phone_demo.py: the settings check (nothing is started, Meta is mocked)."""

import httpx
import pytest
import respx

from scripts import phone_demo

META = "https://graph.facebook.com/v21.0/123456789"


@pytest.fixture
def ready(set_env, monkeypatch):
    monkeypatch.setattr(phone_demo.shutil, "which", lambda tool: f"/bin/{tool}")
    monkeypatch.setenv("NGROK_AUTHTOKEN", "made-up")
    return set_env(WA_APP_SECRET="made-up", GEMINI_API_KEY="made-up", GEMINI_MODEL="m")


@respx.mock
def test_check_returns_the_bot_number(ready):
    respx.get(META).respond(200, json={"display_phone_number": "+1 555-000-0000"})
    assert phone_demo.check(ready) == "15550000000"


@respx.mock
def test_check_explains_a_bad_token(ready):
    respx.get(META).mock(return_value=httpx.Response(
        401, json={"error": {"message": "Session has expired"}}))
    with pytest.raises(phone_demo.DemoError, match="Session has expired"):
        phone_demo.check(ready)


def test_check_names_empty_settings(set_env):
    with pytest.raises(phone_demo.DemoError, match="WA_APP_SECRET, GEMINI_API_KEY, GEMINI_MODEL"):
        phone_demo.check(set_env())


def test_check_says_when_ngrok_is_not_connected(ready, monkeypatch):
    monkeypatch.delenv("NGROK_AUTHTOKEN")
    monkeypatch.setattr(phone_demo.subprocess, "run",
                        lambda *a, **k: phone_demo.subprocess.CompletedProcess(a, 1))
    with pytest.raises(phone_demo.DemoError, match="ngrok isn't connected"):
        phone_demo.check(ready)


def test_tunnel_address_is_found_in_the_log():
    log = ('t=1 lvl=info msg="starting web service" addr=127.0.0.1:4040\n'
           't=2 lvl=info msg="started tunnel" obj=tunnels name=command_line '
           'addr=http://127.0.0.1:3100 url=https://made-up-words.ngrok-free.dev\n')
    assert phone_demo.TUNNEL_URL.search(log).group(1) == "https://made-up-words.ngrok-free.dev"


def test_verify_token_stays_the_same_and_does_not_show_the_secret(ready, set_env):
    token = phone_demo.make_verify_token(set_env(WA_VERIFY_TOKEN="change-me"))
    assert token == phone_demo.make_verify_token(set_env(WA_VERIFY_TOKEN="")) and len(token) == 24
    assert "made-up" not in token
    assert phone_demo.make_verify_token(set_env(WA_VERIFY_TOKEN="mine")) == "mine"
