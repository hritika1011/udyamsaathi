"""Download media users send us, and store files in Supabase Storage."""

from __future__ import annotations

import mimetypes
import uuid
from pathlib import Path
from typing import Optional

import httpx

from app.config import Settings
from app.log import get_logger

log = get_logger(__name__)

MAX_MEDIA_BYTES = 16 * 1024 * 1024  # WhatsApp's own limit for audio/video is 16 MB
LOCAL_PREFIX = "local:"
UPLOAD_PREFIX = "upload:"
# DRY_RUN only: recordings from the voice chat page (app/voice/chat_page.py), by id. Each is
# read once and never written to disk.
dev_uploads: dict[str, tuple[bytes, str]] = {}


class MediaError(RuntimeError):
    pass


async def download_media(media_id: str, settings: Settings) -> tuple[bytes, str]:
    """Return (bytes, mime_type) for a WhatsApp media id.

    In DRY_RUN, ids like `local:sample.ogg` read a file from LOCAL_MEDIA_DIR instead
    (used by scripts/simulate.py). Paths outside that folder are refused.
    """
    if media_id.startswith(LOCAL_PREFIX):
        return _read_local(media_id[len(LOCAL_PREFIX):], settings)
    if media_id.startswith(UPLOAD_PREFIX):
        found = dev_uploads.pop(media_id[len(UPLOAD_PREFIX):], None)
        if not settings.dry_run or found is None:
            raise MediaError("upload: media not found (or DRY_RUN is off)")
        return found

    auth = {"Authorization": f"Bearer {settings.wa_access_token}"}
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds,
                                 follow_redirects=True) as client:
        meta = await client.get(f"{settings.graph_base}/{media_id}", headers=auth)
        if meta.status_code >= 400:
            raise MediaError(f"Media lookup failed ({meta.status_code}): {meta.text[:200]}")
        info = meta.json()
        if int(info.get("file_size") or 0) > MAX_MEDIA_BYTES:
            raise MediaError("Media file is too large")
        resp = await client.get(info["url"], headers=auth)
        if resp.status_code >= 400:
            raise MediaError(f"Media download failed ({resp.status_code})")
    mime = info.get("mime_type") or resp.headers.get("content-type", "application/octet-stream")
    return resp.content, mime


def _read_local(name: str, settings: Settings) -> tuple[bytes, str]:
    if not settings.dry_run:
        raise MediaError("local: media ids are only allowed when DRY_RUN=true")
    base = settings.local_media_path
    path = (base / name).resolve()
    if not path.is_relative_to(base):
        raise MediaError("local: media path is outside LOCAL_MEDIA_DIR")
    if not path.is_file():
        raise MediaError(f"local: media file not found: {name}")
    data = path.read_bytes()
    if len(data) > MAX_MEDIA_BYTES:
        raise MediaError("Media file is too large")
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return data, mime


async def upload_to_storage(path: str, data: bytes, mime: str,
                            settings: Settings) -> Optional[str]:
    """Upload to the Supabase Storage bucket and return its public URL.

    Returns None (and logs) if storage isn't configured yet, so local testing still works.
    """
    if not settings.storage_enabled:
        log.info("Supabase Storage not configured; skipping upload of %s", path)
        return None
    path = path.lstrip("/")
    base = settings.supabase_url.rstrip("/")
    url = f"{base}/storage/v1/object/{settings.supabase_bucket}/{path}"
    headers = {
        "Authorization": f"Bearer {settings.supabase_service_key}",
        "apikey": settings.supabase_service_key,
        "Content-Type": mime,
        "x-upsert": "true",
    }
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
        resp = await client.post(url, headers=headers, content=data)
    if resp.status_code >= 400:
        raise MediaError(f"Storage upload failed ({resp.status_code}): {resp.text[:200]}")
    return f"{base}/storage/v1/object/public/{settings.supabase_bucket}/{path}"


def save_dry_run_document(data: bytes, filename: str, settings: Settings) -> Optional[str]:
    """Keep a document on this computer (DRY_RUN only) and return a link that opens it."""
    name = f"doc_{uuid.uuid4().hex}{Path(filename).suffix}"
    try:
        settings.dry_run_media_path.mkdir(parents=True, exist_ok=True)
        (settings.dry_run_media_path / name).write_bytes(data)
    except OSError as e:
        log.warning("[DRY_RUN] could not save %s: %s", filename, e)
        return None
    return f"{settings.app_base_url.rstrip('/')}/dev/voice-chat/media/{name}"


def extension_for(mime: str) -> str:
    mime = (mime or "").split(";")[0].strip()
    return {"audio/ogg": ".ogg", "image/jpeg": ".jpg", "image/png": ".png",
            "image/webp": ".webp", "audio/mpeg": ".mp3", "audio/mp4": ".m4a",
            "application/pdf": ".pdf"}.get(mime) or mimetypes.guess_extension(mime) or ".bin"
