"""Try the whole app in your browser, by voice, without WhatsApp.

    cd backend && .venv/bin/python scripts/web_demo.py      # start (Ctrl+C stops it)

It starts the bot and the journey page on this computer only, then opens the voice chat page.
Needs GEMINI_API_KEY and GEMINI_MODEL in `.env`. Nothing is sent to WhatsApp (DRY_RUN is on).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import webbrowser

from phone_demo import (API_PORT, WEB_PORT, DemoError, build_page, check_ports, find_database,
                        get_settings, keep_running, run, start_servers)

from app.voice.audio import find_ffmpeg  # phone_demo makes `app` importable

PAGE = f"http://localhost:{API_PORT}/dev/voice-chat"


def work(processes: list[subprocess.Popen]) -> None:
    settings = get_settings()
    missing = [name.upper() for name in ("gemini_api_key", "gemini_model")
               if not getattr(settings, name)]
    if missing:
        raise DemoError("These are empty in .env: " + ", ".join(missing))
    if not find_ffmpeg(settings.ffmpeg_binary):
        raise DemoError("ffmpeg isn't installed. Run: brew install ffmpeg")
    if not shutil.which("npm"):
        raise DemoError("npm isn't installed. Run: brew install node")
    check_ports()
    database_url = find_database(settings)

    print("1/2 Building the journey page…")
    web_env = build_page(chat_url=PAGE)
    print("2/2 Starting the bot and the page…")
    # Environment variables win over .env.
    start_servers({**os.environ, "DRY_RUN": "true", "DATABASE_URL": database_url,
                   "APP_BASE_URL": f"http://localhost:{API_PORT}",
                   "WEB_BASE_URL": f"http://127.0.0.1:{WEB_PORT}"}, web_env, processes)
    print(f"""
================ READY ================
Open this page and allow the microphone:
  {PAGE}

Keep this window open. Ctrl+C stops everything.
=======================================
""", flush=True)
    if not args.no_open:
        webbrowser.open(PAGE)
    keep_running(processes, ("Bot", "Page"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--no-open", action="store_true", help="don't open the browser")
    args = ap.parse_args()
    sys.exit(run(work))
