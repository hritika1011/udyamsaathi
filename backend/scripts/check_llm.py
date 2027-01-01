"""Check that your LLM keys and model names work (makes 1 real call per provider).

    cd backend && .venv/bin/python scripts/check_llm.py

Each provider is tried on its own (no fallback), with the real tools, and a Hindi
message that should make the model call `update_profile`.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # make `app` importable

from app.agent.llm import LLMClient, LLMUnavailable, create_llm  # noqa: E402
from app.agent.prompts import build  # noqa: E402
from app.agent.tools import TOOL_SCHEMAS  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import User  # noqa: E402

MESSAGE = "मैं घर पर आम का अचार बनाती हूँ"


async def main() -> int:
    s = get_settings()
    print(f"GEMINI: key {'set' if s.gemini_api_key else 'MISSING'}, "
          f"model {s.gemini_model or 'MISSING'}")
    print(f"GROQ:   key {'set' if s.groq_api_key else 'MISSING'}, "
          f"model {s.groq_model or 'MISSING'}")
    providers = create_llm(s).providers
    if not providers:
        print("\n✗ No provider configured. Fill in GEMINI_* and/or GROQ_* in .env")
        return 1

    system = build(User(id="check", wa_id="0", language="hi"), {})
    ok = 0
    for p in providers:
        start = time.time()
        try:
            resp = await LLMClient([p], retry_delay=0).generate(
                system, [{"role": "user", "content": MESSAGE}], TOOL_SCHEMAS)
        except LLMUnavailable as e:
            print(f"\n✗ {p.name}: {e}")
            continue
        ok += 1
        print(f"\n✓ {p.name} answered in {time.time() - start:.1f}s")
        if resp.text:
            print(f"  text: {resp.text[:200]}")
        for c in resp.tool_calls:
            print(f"  tool call: {c.name}({c.args})")
        if not resp.tool_calls:
            print("  (no tool call this time; that's allowed, but update_profile was expected)")
    print(f"\n{ok}/{len(providers)} providers working")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
