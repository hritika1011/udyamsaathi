"""Look for API keys, tokens and passwords in the repo before you push or deploy.

    cd backend && .venv/bin/python scripts/check_secrets.py        # scans the whole repo

Exit code 1 if anything looks like a secret (or a `.env` file would be committed).
Phone-number-like strings are only warnings (hard rule 6: tests use made-up numbers).
Skips .venv, node_modules, .git, .next, downloads and binary files.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKIP_DIRS = {".venv", "node_modules", ".git", ".next", "__pycache__", ".pytest_cache",
             "raw", ".dryrun_media", "fonts"}
SKIP_FILES = {"local_index.json", "package-lock.json"}
MAX_BYTES = 2_000_000

SECRETS = {
    "Google/Gemini API key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "Groq API key": re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    "Meta (WhatsApp) access token": re.compile(r"EAA[A-Za-z0-9]{60,}"),
    "Telegram bot token": re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_\-]{33}\b"),
    "JWT (e.g. Supabase service key)": re.compile(
        r"eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    "Database URL with a password": re.compile(
        r"postgres(?:ql)?://[^:\s/'\"]+:(?!<|\[|\$|\*)[^@\s'\"]{6,}@"),
    "Private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}
# Assignments like WA_APP_SECRET=abc123... in any file other than env.example.
ASSIGNED = re.compile(
    r"^[ \t]*(?:export[ \t]+)?([A-Z_]*(?:KEY|TOKEN|SECRET|PASSWORD))[ \t]*=[ \t]*['\"]?([^\s'\"#]{16,})",
    re.MULTILINE)
# Real-looking Indian mobile numbers (with 91). Test numbers are 910000000xxx, 9199999... or 919876543210
PHONE = re.compile(r"(?<!\d)91[6-9]\d{9}(?!\d)")
FAKE_PHONE = re.compile(r"91(\d)\1{9}|910000|919876543210")


def scan_text(text: str) -> tuple[list[str], list[str]]:
    """(secret findings, phone warnings) for one file's text."""
    found = [name for name, rx in SECRETS.items() if rx.search(text)]
    found += [f"{m.group(1)}=…" for m in ASSIGNED.finditer(text)]
    phones = [m.group(0)[:4] + "…" for m in PHONE.finditer(text)
              if not FAKE_PHONE.match(m.group(0))]
    return found, phones


def files(root: Path):
    for path in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts[:-1]):
            continue
        if path.is_file() and path.name not in SKIP_FILES:
            yield path


def scan(root: Path = REPO) -> tuple[list[str], list[str]]:
    problems, warnings = [], []
    for path in files(root):
        rel = path.relative_to(root)
        if path.name.startswith(".env") and path.name != ".env.example":
            problems.append(f"{rel}: a .env file (keep it out of git; .gitignore covers it)")
            continue
        if path.stat().st_size > MAX_BYTES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # binary
        found, phones = scan_text(text)
        if path.name == "env.example":
            found = [f for f in found if not f.endswith("=…")]
        problems += [f"{rel}: looks like a {f}" if not f.endswith("=…") else
                     f"{rel}: a value is set for {f}" for f in found]
        warnings += [f"{rel}: a real-looking phone number ({p})" for p in phones]
    return problems, warnings


def main() -> int:
    problems, warnings = scan()
    for w in warnings:
        print(f"⚠️  {w}")
    for p in problems:
        print(f"✗ {p}")
    if problems:
        print(f"\n✗ {len(problems)} possible secret(s). Remove them (and rotate any real key).")
        return 1
    print("✓ No secrets found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
