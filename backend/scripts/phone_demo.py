"""Demo the whole app on a real phone, in WhatsApp, from this computer (no hosting).

    cd backend && .venv/bin/python scripts/phone_demo.py           # start (Ctrl+C stops it)
    cd backend && .venv/bin/python scripts/phone_demo.py --check   # only check the settings

It starts the bot, the journey web page and an ngrok tunnel (free account), then prints the
webhook address to paste into the Meta dashboard. Needs in `.env`: WA_PHONE_NUMBER_ID,
WA_ACCESS_TOKEN, WA_APP_SECRET, GEMINI_API_KEY and GEMINI_MODEL.

One public address serves both: the journey page's server passes /webhook, /health and
/api/ on to the bot (web/next.config.mjs). While it runs, anyone who has the address can reach
them, but the /dev helpers are off and WhatsApp messages must be signed by Meta. ngrok gives a
free account the same address every time, so it is pasted into Meta only once.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

import httpx
import psycopg

BACKEND = Path(__file__).resolve().parents[1]
WEB = BACKEND.parent / "web"
sys.path.insert(0, str(BACKEND))  # make `app` importable

from app.config import Settings, get_settings  # noqa: E402

# Not 8000/3000, so your usual test servers can stay on.
API_PORT, WEB_PORT = 8100, 3100
LOCAL_DATABASE = "postgresql://localhost:5432/udyamsaathi"
NEEDED = ("wa_phone_number_id", "wa_access_token", "wa_app_secret", "gemini_api_key",
          "gemini_model")
TUNNEL_URL = re.compile(r'msg="started tunnel".* url=(https://\S+)')


class DemoError(Exception):
    pass


def check(settings: Settings) -> str:
    """Check the settings and the WhatsApp token. Returns the bot's number (digits only)."""
    missing = [name.upper() for name in NEEDED if not getattr(settings, name)]
    if missing:
        raise DemoError("These are empty in .env: " + ", ".join(missing))
    for tool, fix in (("ngrok", "brew install ngrok"), ("npm", "brew install node")):
        if not shutil.which(tool):
            raise DemoError(f"{tool} isn't installed. Run: {fix}")
    if not (os.environ.get("NGROK_AUTHTOKEN")
            or subprocess.run(["ngrok", "config", "check"], capture_output=True).returncode == 0):
        raise DemoError("ngrok isn't connected to your account. Copy the command from "
                        "https://dashboard.ngrok.com/get-started/your-authtoken and run it")
    try:
        resp = httpx.get(f"{settings.graph_base}/{settings.wa_phone_number_id}",
                         params={"fields": "display_phone_number"}, timeout=20,
                         headers={"Authorization": f"Bearer {settings.wa_access_token}"})
    except httpx.HTTPError as e:
        raise DemoError(f"Can't reach Meta: {type(e).__name__}") from e
    if resp.status_code != 200:
        try:
            reason = resp.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            reason = f"HTTP {resp.status_code}"
        raise DemoError("Meta refused WA_ACCESS_TOKEN or WA_PHONE_NUMBER_ID (a temporary token "
                        f"stops working after about a day): {reason}")
    return re.sub(r"\D", "", resp.json().get("display_phone_number", ""))


def wait_for(url: str, what: str, process: subprocess.Popen, seconds: int = 60) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if process.poll() is not None:
            raise DemoError(f"{what} stopped by itself. See the messages above.")
        try:
            if httpx.get(url, timeout=5).status_code < 400:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise DemoError(f"{what} didn't start in {seconds} seconds ({url})")


def open_tunnel(port: int, processes: list[subprocess.Popen]) -> str:
    """Start a tunnel to a local port and return its public https address."""
    with tempfile.TemporaryDirectory(prefix="ngrok-") as folder:
        log = Path(folder) / "log.txt"
        with log.open("w") as out:
            process = subprocess.Popen(["ngrok", "http", f"http://127.0.0.1:{port}", "--log",
                                        "stdout", "--log-format", "logfmt"],
                                       stdout=out, stderr=subprocess.STDOUT)
        processes.append(process)
        for _ in range(60):
            if found := TUNNEL_URL.search(log.read_text()):
                return found.group(1)
            if process.poll() is not None:
                break
            time.sleep(0.5)
        raise DemoError("ngrok gave no address:\n" + log.read_text()[-600:])


def make_verify_token(settings: Settings) -> str:
    """WA_VERIFY_TOKEN, or one that stays the same, so Meta is set up only once."""
    if settings.wa_verify_token not in ("", "change-me"):
        return settings.wa_verify_token
    return hmac.new(settings.wa_app_secret.encode(), b"webhook verify token",
                    hashlib.sha256).hexdigest()[:24]


def check_ports() -> None:
    for port in (API_PORT, WEB_PORT):
        try:
            httpx.get(f"http://127.0.0.1:{port}", timeout=2)
        except httpx.ConnectError:
            continue
        except httpx.HTTPError:
            pass
        raise DemoError(f"Port {port} is in use. Is a demo script already running?")


def find_database(settings: Settings) -> str:
    """DATABASE_URL, or the `udyamsaathi` database on this computer if there is one."""
    if settings.database_url:
        return settings.database_url
    try:
        with psycopg.connect(LOCAL_DATABASE, connect_timeout=3) as conn:
            conn.execute("select 1 from users limit 1")
        return LOCAL_DATABASE
    except psycopg.Error:
        print("⚠️  No database found: chats are forgotten when this stops.")
        return ""


def build_page(number: str = "", public: bool = False, chat_url: str = "") -> dict[str, str]:
    """Build the journey page. Returns the environment to run it with.

    With `public`, the page's server also passes the bot's public paths on to the bot."""
    env = {**os.environ, "NEXT_PUBLIC_API_BASE_URL": f"http://127.0.0.1:{API_PORT}",
           "NEXT_PUBLIC_WA_NUMBER": number, "NEXT_PUBLIC_CHAT_URL": chat_url,
           "BOT_PROXY_URL": f"http://127.0.0.1:{API_PORT}" if public else ""}
    if not (WEB / "node_modules").is_dir():
        subprocess.run(["npm", "install"], cwd=WEB, check=True)
    subprocess.run(["npm", "run", "build"], cwd=WEB, env=env, check=True)
    return env


def start_servers(bot_env: dict[str, str], web_env: dict[str, str],
                  processes: list[subprocess.Popen]) -> subprocess.Popen:
    """Start the bot and the journey page, and wait until both answer. Returns the bot."""
    bot = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port",
                            str(API_PORT)], cwd=BACKEND, env=bot_env)
    # Run next directly (not through npm), so stopping it really stops it.
    web = subprocess.Popen([str(WEB / "node_modules/.bin/next"), "start",
                            "-H", "127.0.0.1", "-p", str(WEB_PORT)],
                           cwd=WEB, env=web_env)
    processes += [bot, web]
    wait_for(f"http://127.0.0.1:{API_PORT}/health", "The bot", bot)
    wait_for(f"http://127.0.0.1:{WEB_PORT}", "The journey page", web)
    return bot


def keep_running(processes: list[subprocess.Popen], names: tuple[str, ...]) -> None:
    while True:
        for process, name in zip(processes, names):
            if process.poll() is not None:
                raise DemoError(f"{name} stopped. Run this script again.")
        time.sleep(2)


def start(settings: Settings, number: str, processes: list[subprocess.Popen]) -> None:
    check_ports()
    database_url = find_database(settings)
    print("1/4 Building the journey page…")
    web_env = build_page(number, public=True)

    print("2/4 Opening the public address…")
    url = open_tunnel(WEB_PORT, processes)

    print("3/4 Starting the bot and the page…")
    verify_token = make_verify_token(settings)
    # Environment variables win over .env, so .env can stay on DRY_RUN=true.
    bot_env = {**os.environ, "DRY_RUN": "false", "APP_BASE_URL": url,
               "WEB_BASE_URL": url, "WA_VERIFY_TOKEN": verify_token,
               "DATABASE_URL": database_url}
    bot = start_servers(bot_env, web_env, processes)

    print("4/4 Checking the public address…")
    try:
        wait_for(f"{url}/health", "The public address", bot)
    except DemoError as e:
        # A new address can take a while to reach this computer's DNS.
        print(f"⚠️  {e}. Try the steps below anyway.")

    print(f"""
================ READY ================
In the Meta dashboard: WhatsApp → Configuration → Webhook → Edit
  Callback URL:  {url}/webhook
  Verify token:  {verify_token}
Press "Verify and save", then subscribe to the "messages" field.
(Only needed the first time, or if this address changes.)

Now send "hi" from your phone to the bot's number: +{number}
(https://wa.me/{number})

Keep this window open and the computer awake. Ctrl+C stops everything.
=======================================
""", flush=True)
    keep_running(processes, ("Tunnel", "Bot", "Page"))


def _stop(signum, frame):
    raise KeyboardInterrupt


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="only check the settings")
    args = ap.parse_args()
    settings = get_settings()

    def work(processes: list[subprocess.Popen]) -> None:
        number = check(settings)
        print("✓ Settings and WhatsApp token work.")
        if not args.check:
            start(settings, number, processes)

    return run(work)


def run(work: Callable[[list[subprocess.Popen]], None]) -> int:
    """Run `work`, and always stop the programs it started. Returns the exit code."""
    # Ctrl+C, closing the window and `kill` all stop the servers and the tunnels too.
    for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM)):
        signal.signal(sig, _stop)
    processes: list[subprocess.Popen] = []
    try:
        work(processes)
        return 0
    except KeyboardInterrupt:
        print("\nStopping…")
        return 0
    except (DemoError, subprocess.CalledProcessError) as e:
        print(f"✗ {e}")
        return 1
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    sys.exit(main())
