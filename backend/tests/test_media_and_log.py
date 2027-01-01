import httpx
import pytest
import respx

from app.config import get_settings
from app.log import mask_phone
from app.whatsapp import media


@pytest.mark.anyio
async def test_download_two_step():
    with respx.mock() as mock:
        mock.get("https://graph.facebook.com/v21.0/555").mock(return_value=httpx.Response(
            200, json={"url": "https://lookaside.example/file", "mime_type": "audio/ogg",
                       "file_size": 4}))
        dl = mock.get("https://lookaside.example/file").mock(
            return_value=httpx.Response(200, content=b"OggS"))
        data, mime = await media.download_media("555", get_settings())
    assert (data, mime) == (b"OggS", "audio/ogg")
    assert dl.calls.last.request.headers["Authorization"] == "Bearer test-access-token"


@pytest.mark.anyio
async def test_download_too_large():
    with respx.mock() as mock:
        mock.get("https://graph.facebook.com/v21.0/555").mock(return_value=httpx.Response(
            200, json={"url": "https://x/f", "file_size": 100 * 1024 * 1024}))
        with pytest.raises(media.MediaError):
            await media.download_media("555", get_settings())


@pytest.mark.anyio
async def test_local_media_ok():
    data, mime = await media.download_media("local:tiny.png", get_settings())
    assert data.startswith(b"\x89PNG") and mime == "image/png"


@pytest.mark.anyio
async def test_local_media_cannot_escape_folder():
    with pytest.raises(media.MediaError):
        await media.download_media("local:../payloads/text.json", get_settings())
    with pytest.raises(media.MediaError):
        await media.download_media("local:/etc/hosts", get_settings())


@pytest.mark.anyio
async def test_local_media_refused_in_real_mode(set_env):
    s = set_env(DRY_RUN="false")
    with pytest.raises(media.MediaError):
        await media.download_media("local:tiny.png", s)


@pytest.mark.anyio
async def test_storage_skipped_when_not_configured():
    assert await media.upload_to_storage("a/b.png", b"x", "image/png", get_settings()) is None


@pytest.mark.anyio
async def test_storage_upload(set_env):
    s = set_env(SUPABASE_URL="https://proj.supabase.co", SUPABASE_SERVICE_KEY="svc")
    with respx.mock() as mock:
        route = mock.post("https://proj.supabase.co/storage/v1/object/media/inbound/u/m.png") \
            .mock(return_value=httpx.Response(200, json={}))
        url = await media.upload_to_storage("inbound/u/m.png", b"x", "image/png", s)
    assert url == "https://proj.supabase.co/storage/v1/object/public/media/inbound/u/m.png"
    assert route.calls.last.request.headers["x-upsert"] == "true"


def test_extension_for():
    assert media.extension_for("audio/ogg; codecs=opus") == ".ogg"
    assert media.extension_for("image/jpeg") == ".jpg"


def test_phone_masking():
    assert mask_phone("from 919876543210 ok") == "from 91XXXXXX3210 ok"
    assert mask_phone("id 12345") == "id 12345"  # short numbers untouched


def test_masking_formatter_works_with_tuple_args():
    """uvicorn's access logger passes a tuple of args; masking must not break it."""
    import logging
    from app.log import MaskingFormatter

    fmt = MaskingFormatter(logging.Formatter("%(message)s"))
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                            '%s - "%s %s"', ("127.0.0.1", "GET", "/x?wa_id=919876543210"), None)
    assert fmt.format(rec) == '127.0.0.1 - "GET /x?wa_id=91XXXXXX3210"'


def test_only_successful_health_checks_are_hidden():
    import logging

    from app.log import _not_a_health_check

    def shown(path, status):
        return _not_a_health_check(logging.LogRecord(
            "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:1", "GET", path, "1.1", status), None))

    assert not shown("/health", 200)
    assert shown("/health", 500)
    assert shown("/dev/state", 200)
