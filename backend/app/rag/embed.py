"""Text → vectors with Gemini embeddings (model from GEMINI_EMBED_MODEL).

    embedder = create_embedder(settings)       # None if GEMINI_API_KEY/GEMINI_EMBED_MODEL unset
    vectors = await embedder.embed(texts, "document")   # or "query"

Vectors have EMBED_DIM numbers (the knowledge_chunks.embedding column is vector(768)).
On a rate limit (429) or server error we wait and try again a few times. While building the
knowledge base we wait as long as Gemini asks; her live questions only get the short waits.
"""

from __future__ import annotations

import asyncio
import math
import re
from typing import Literal, Optional, Protocol

from app.config import Settings
from app.log import get_logger

log = get_logger(__name__)

EMBED_DIM = 768
BATCH_SIZE = 50  # texts per request (the API takes 100, but the free tier counts each text)
MAX_QUOTA_WAIT = 90.0  # a longer wait means the daily quota is used up: give up instead
Task = Literal["document", "query"]
_TASK_TYPES = {"document": "RETRIEVAL_DOCUMENT", "query": "RETRIEVAL_QUERY"}


class EmbedderError(Exception):
    """Embedding failed (after retries)."""


class Embedder(Protocol):
    async def embed(self, texts: list[str], task: Task) -> list[list[float]]: ...


def normalize(vector: list[float]) -> list[float]:
    """Unit length (Gemini only normalises full-size vectors; we ask for 768)."""
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def _asked_wait(message: str) -> float:
    """Seconds from Gemini's "Please retry in 13.1s" (0 if it doesn't say)."""
    m = re.search(r"retry in (?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?", message)
    if not m:
        return 0.0
    hours, minutes, seconds = (float(x or 0) for x in m.groups())
    return hours * 3600 + minutes * 60 + seconds


class GeminiEmbedder:
    def __init__(self, api_key: str, model: str, timeout_seconds: float,
                 base_url: str = "https://generativelanguage.googleapis.com/",
                 api_version: str = "v1beta", retries: int = 4,
                 retry_delay: float = 5.0) -> None:
        import httpx
        from google import genai
        from google.genai import types

        self.model = model
        self.retries = retries
        self.retry_delay = retry_delay
        self.client = genai.Client(
            api_key=api_key, vertexai=False,
            http_options=types.HttpOptions(
                base_url=base_url, api_version=api_version,
                timeout=int(timeout_seconds * 1000),
                httpx_async_client=httpx.AsyncClient(timeout=timeout_seconds)))

    async def embed(self, texts: list[str], task: Task) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH_SIZE):
            out.extend(await self._batch(texts[i:i + BATCH_SIZE], task))
        return out

    async def _batch(self, texts: list[str], task: Task) -> list[list[float]]:
        import httpx
        from google.genai import errors, types

        config = types.EmbedContentConfig(task_type=_TASK_TYPES[task],
                                          output_dimensionality=EMBED_DIM)
        for attempt in range(1, self.retries + 1):
            asked = 0.0
            try:
                resp = await self.client.aio.models.embed_content(
                    model=self.model, contents=texts, config=config)
                vectors = [normalize(list(e.values or [])) for e in resp.embeddings or []]
                if len(vectors) != len(texts) or any(len(v) != EMBED_DIM for v in vectors):
                    raise EmbedderError(f"Gemini returned {len(vectors)} embeddings for "
                                        f"{len(texts)} texts (expected {EMBED_DIM} numbers each)")
                return vectors
            except errors.APIError as e:
                code = e.code or 0
                retryable = code == 429 or code >= 500
                if code == 429 and task == "document":
                    asked = _asked_wait(e.message or "")
                if not retryable or attempt == self.retries or asked > MAX_QUOTA_WAIT:
                    raise EmbedderError(f"Gemini embeddings {code}: {e.message}") from e
            except (httpx.TransportError, asyncio.TimeoutError) as e:
                if attempt == self.retries:
                    raise EmbedderError(f"Gemini embeddings network error: {e!r}") from e
            wait = max(self.retry_delay * 2 ** (attempt - 1), asked + 1 if asked else 0)
            log.warning("Embedding failed (attempt %d), waiting %.0fs", attempt, wait)
            await asyncio.sleep(wait)
        raise EmbedderError("unreachable")


def create_embedder(settings: Settings) -> Optional[Embedder]:
    if not (settings.gemini_api_key and settings.gemini_embed_model):
        return None
    return GeminiEmbedder(settings.gemini_api_key, settings.gemini_embed_model,
                          settings.llm_timeout_seconds, settings.gemini_base_url,
                          settings.gemini_api_version)
