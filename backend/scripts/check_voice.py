"""Check the voice setup (makes REAL calls: Sarvam or gTTS, and Gemini/Groq).

    cd backend && .venv/bin/python scripts/check_voice.py
    cd backend && .venv/bin/python scripts/check_voice.py --skip-stt   # TTS only

1. ffmpeg is found and can make OGG/Opus.
2. Text-to-speech in kn / hi / en: saves voice notes to DRY_RUN_MEDIA_DIR so you can
   listen to them (open in a browser or VLC).
3. Speech-to-text: transcribes tests/fixtures/media/sample_hi.ogg and sample_kn.ogg.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # make `app` importable

from app.agent.llm import LLMUnavailable, create_llm  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.voice import audio, stt, tts  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "media"
PHRASES = {
    "kn": "ನಮಸ್ಕಾರ! ನಾನು ಉದ್ಯಮಸಾಥಿ. ನಿಮ್ಮ ವ್ಯಾಪಾರದ ಬಗ್ಗೆ ಹೇಳಿ.",
    "hi": "नमस्ते! मैं उद्यमसाथी हूँ। अपने काम के बारे में बताइए।",
    "en": "Hello! I'm UdyamSaathi. Tell me about your business.",
}
SAMPLES = {"hi": "sample_hi.ogg", "kn": "sample_kn.ogg"}


async def main(skip_stt: bool) -> int:
    s = get_settings()
    failures = 0

    exe = audio.find_ffmpeg(s.ffmpeg_binary)
    print(f"ffmpeg: {exe or 'NOT FOUND (install ffmpeg, or pip install imageio-ffmpeg)'}")
    if not exe:
        return 1

    engine = "Sarvam (gTTS if it fails)" if s.sarvam_api_key else "gTTS (no SARVAM_API_KEY)"
    print(f"\nText-to-speech: {engine}")
    out_dir = s.dry_run_media_path
    out_dir.mkdir(parents=True, exist_ok=True)
    for lang, phrase in PHRASES.items():
        start = time.time()
        try:
            ogg = await tts.synthesize(phrase, lang, s)
        except tts.TTSError as e:
            print(f"  ✗ {lang}: {e}")
            failures += 1
            continue
        path = out_dir / f"check_voice_{lang}.ogg"
        path.write_bytes(ogg)
        ok = "✓" if audio.is_ogg(ogg) else "✗ (not OGG!)"
        print(f"  {ok} {lang}: {len(ogg)} bytes in {time.time() - start:.1f}s → {path}")

    if skip_stt:
        return 1 if failures else 0

    llm = create_llm(s)
    print(f"\nSpeech-to-text: {', '.join(p.name for p in llm.providers if p.supports_audio)
                                 or 'NONE (set GEMINI_API_KEY + GEMINI_MODEL)'}")
    for lang, name in SAMPLES.items():
        data = (FIXTURES / name).read_bytes()
        start = time.time()
        try:
            text = await stt.transcribe(data, "audio/ogg", lang, llm, s.ffmpeg_binary)
        except LLMUnavailable as e:
            print(f"  ✗ {name}: {e}")
            failures += 1
            continue
        print(f"  ✓ {name} ({time.time() - start:.1f}s): {text or '(nothing heard!)'}")
        failures += 0 if text else 1

    print("\nAll good." if not failures else f"\n{failures} check(s) failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--skip-stt", action="store_true", help="only check text-to-speech")
    sys.exit(asyncio.run(main(ap.parse_args().skip_stt)))
