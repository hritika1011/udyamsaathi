"""ffmpeg helpers: turn any audio into a WhatsApp voice note (OGG container, Opus codec)."""

from __future__ import annotations

import asyncio
import shutil
from functools import lru_cache
from typing import Optional

from app.log import get_logger

log = get_logger(__name__)

FFMPEG_TIMEOUT_SECONDS = 30.0


class AudioError(RuntimeError):
    pass


@lru_cache
def find_ffmpeg(configured: str = "ffmpeg") -> Optional[str]:
    """Path to ffmpeg: FFMPEG_BINARY, else the copy bundled with `imageio-ffmpeg` (dev only)."""
    found = shutil.which(configured)
    if found:
        return found
    try:
        import imageio_ffmpeg  # optional: lets tests run on a laptop without ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


async def run_ffmpeg(data: bytes, args: list[str], ffmpeg: str = "ffmpeg") -> bytes:
    """Pipe `data` through ffmpeg (input from stdin, output to stdout)."""
    exe = find_ffmpeg(ffmpeg)
    if not exe:
        raise AudioError("ffmpeg not found: install it, or set FFMPEG_BINARY")
    proc = await asyncio.create_subprocess_exec(
        exe, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", *args, "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), FFMPEG_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise AudioError("ffmpeg took too long")
    if proc.returncode != 0 or not out:
        raise AudioError(f"ffmpeg failed ({proc.returncode}): {err.decode(errors='replace')[-300:]}")
    return out


async def to_ogg_opus(data: bytes, ffmpeg: str = "ffmpeg") -> bytes:
    """Any audio (WAV, MP3, M4A…) → mono OGG/Opus, the format WhatsApp plays as a voice note."""
    return await run_ffmpeg(data, [
        "-vn", "-ac", "1", "-ar", "48000",
        "-c:a", "libopus", "-b:a", "32k", "-application", "voip",
        "-f", "ogg",
    ], ffmpeg)


def is_ogg(data: bytes) -> bool:
    return data[:4] == b"OggS"
