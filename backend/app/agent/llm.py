"""One simple interface over the LLMs: Gemini first, Groq as the backup.

    llm = create_llm(settings)
    resp = await llm.generate(system, messages, tools)   # → LLMResponse(text, tool_calls)

Messages use a small provider-neutral format:
    {"role": "user", "content": "text", "image": (bytes, mime)}       # image optional
    {"role": "assistant", "content": "text", "tool_calls": [ToolCall], "raw": ...}
    {"role": "tool", "tool_call_id": "...", "name": "tool_name", "content": {...}}
Tools are {"name", "description", "parameters": <JSON schema>}.

Rules (plan §6.3):
- Manual tool calling: the SDKs never run tools themselves.
- On a rate limit (429), server error (5xx) or network error: retry once, then use the
  next provider. A provider that keeps failing is skipped for a short cool-down.
- Groq can't read images, so a turn with an image only goes to Gemini.
- Speech-to-text (`transcribe`) uses the same retry/fallback: Gemini listens to the
  audio; Groq Whisper is used only if GROQ_STT_MODEL is set.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional, Protocol, TypeVar

from app.config import Settings
from app.log import get_logger

log = get_logger(__name__)

COOLDOWN_SECONDS = 60.0
T = TypeVar("T")


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    provider: str = ""
    # Provider's own copy of the reply, so it can be sent back unchanged in the next
    # step (Gemini needs this for its "thought signatures").
    raw: Any = None


class LLMError(Exception):
    def __init__(self, message: str, retryable: bool, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status = status


class LLMUnavailable(Exception):
    """No LLM could answer (no keys set, or every provider failed)."""


class Provider(Protocol):
    name: str
    supports_images: bool
    supports_audio: bool

    async def generate(self, system: str, messages: list[dict],
                       tools: list[dict], must_call: bool = False) -> LLMResponse: ...

    async def transcribe(self, audio: bytes, mime: str, prompt: str,
                         language: Optional[str]) -> str: ...


def _new_call_id() -> str:
    return f"call_{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------- Gemini

def to_gemini_contents(messages: list[dict]) -> list:
    from google.genai import types

    contents: list[types.Content] = []

    def add(content: types.Content) -> None:
        # Gemini prefers alternating turns: merge neighbours with the same role.
        if contents and contents[-1].role == content.role:
            prev = contents[-1]
            contents[-1] = types.Content(role=prev.role,
                                         parts=[*(prev.parts or []), *(content.parts or [])])
        else:
            contents.append(content)

    for m in messages:
        role = m["role"]
        if role == "user":
            parts = [types.Part.from_text(text=m.get("content") or "")]
            if m.get("image"):
                data, mime = m["image"]
                parts.append(types.Part.from_bytes(data=data, mime_type=mime))
            add(types.Content(role="user", parts=parts))
        elif role == "assistant":
            raw = m.get("raw")
            if isinstance(raw, dict) and raw.get("provider") == "gemini" and raw.get("content"):
                add(raw["content"])
                continue
            parts = []
            if m.get("content"):
                parts.append(types.Part.from_text(text=m["content"]))
            for call in m.get("tool_calls") or []:
                parts.append(types.Part(function_call=types.FunctionCall(
                    name=call.name, args=call.args)))
            if parts:
                add(types.Content(role="model", parts=parts))
        elif role == "tool":
            result = m.get("content")
            if not isinstance(result, dict):
                result = {"result": result}
            add(types.Content(role="user", parts=[types.Part(
                function_response=types.FunctionResponse(name=m["name"], response=result))]))
    return contents


def parse_gemini_response(resp: Any) -> LLMResponse:
    candidates = getattr(resp, "candidates", None) or []
    content = candidates[0].content if candidates else None
    texts: list[str] = []
    calls: list[ToolCall] = []
    for part in (content.parts or []) if content else []:
        if getattr(part, "thought", False):
            continue
        if part.function_call:
            fc = part.function_call
            calls.append(ToolCall(id=fc.id or _new_call_id(), name=fc.name or "",
                                  args=dict(fc.args or {})))
        elif part.text:
            texts.append(part.text)
    if not content:
        reason = candidates[0].finish_reason if candidates else "no candidates"
        log.warning("Gemini returned no content (%s)", reason)
    raw = {"provider": "gemini", "content": content} if content else None
    return LLMResponse(text="".join(texts).strip(), tool_calls=calls, provider="gemini", raw=raw)


class GeminiProvider:
    name = "gemini"
    supports_images = True
    supports_audio = True

    def __init__(self, api_key: str, model: str, timeout_seconds: float,
                 base_url: str = "https://generativelanguage.googleapis.com/",
                 api_version: str = "v1beta") -> None:
        import httpx
        from google import genai
        from google.genai import types

        self.model = model
        # Everything is set explicitly (not read from GOOGLE_* env vars), and the SDK gets
        # a plain httpx client. Our own retry/fallback logic handles errors.
        self.client = genai.Client(
            api_key=api_key,
            vertexai=False,
            http_options=types.HttpOptions(
                base_url=base_url,
                api_version=api_version,
                timeout=int(timeout_seconds * 1000),  # milliseconds
                httpx_async_client=httpx.AsyncClient(timeout=timeout_seconds),
            ),
        )

    async def generate(self, system: str, messages: list[dict],
                       tools: list[dict], must_call: bool = False) -> LLMResponse:
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.4,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(name=t["name"], description=t["description"],
                                          parameters_json_schema=t["parameters"])
                for t in tools
            ])] if tools else None,
            tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(
                mode="ANY")) if tools and must_call else None,
        )
        return parse_gemini_response(await self._call(to_gemini_contents(messages), config))

    async def transcribe(self, audio: bytes, mime: str, prompt: str,
                         language: Optional[str]) -> str:
        from google.genai import types

        contents = [types.Content(role="user", parts=[
            types.Part.from_text(text=prompt),
            types.Part.from_bytes(data=audio, mime_type=mime),
        ])]
        config = types.GenerateContentConfig(temperature=0.0)
        return parse_gemini_response(await self._call(contents, config)).text

    async def _call(self, contents: list, config: Any) -> Any:
        import httpx
        from google.genai import errors

        try:
            return await self.client.aio.models.generate_content(
                model=self.model, contents=contents, config=config)
        except errors.APIError as e:
            code = e.code or 0
            raise LLMError(f"Gemini {code}: {e.message}", retryable=code == 429 or code >= 500,
                           status=code) from e
        except (httpx.TransportError, asyncio.TimeoutError) as e:
            raise LLMError(f"Gemini network error: {e!r}", retryable=True) from e


# ---------------------------------------------------------------- Groq

def to_groq_messages(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    for m in messages:
        role = m["role"]
        if role == "user":
            text = m.get("content") or ""
            if m.get("image"):
                text += "\n[a photo was attached, but you can't see it]"
            out.append({"role": "user", "content": text})
        elif role == "assistant":
            msg: dict = {"role": "assistant", "content": m.get("content") or None}
            calls = m.get("tool_calls") or []
            if calls:
                msg["tool_calls"] = [{
                    "id": c.id, "type": "function",
                    "function": {"name": c.name,
                                 "arguments": json.dumps(c.args, ensure_ascii=False)},
                } for c in calls]
            elif not msg["content"]:
                continue
            out.append(msg)
        elif role == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"],
                        "content": json.dumps(m.get("content"), ensure_ascii=False)})
    return out


def parse_groq_response(resp: Any) -> LLMResponse:
    msg = resp.choices[0].message
    calls: list[ToolCall] = []
    for tc in msg.tool_calls or []:
        try:
            args = json.loads(tc.function.arguments or "{}")
        except json.JSONDecodeError:
            args = {"_invalid_json": tc.function.arguments}
        calls.append(ToolCall(id=tc.id or _new_call_id(), name=tc.function.name,
                              args=args if isinstance(args, dict) else {"_value": args}))
    return LLMResponse(text=(msg.content or "").strip(), tool_calls=calls, provider="groq")


class GroqProvider:
    name = "groq"
    supports_images = False

    def __init__(self, api_key: str, model: str, timeout_seconds: float,
                 stt_model: str = "") -> None:
        from groq import AsyncGroq

        self.model = model
        self.stt_model = stt_model
        self.supports_audio = bool(stt_model)
        self.client = AsyncGroq(api_key=api_key, base_url="https://api.groq.com",
                                timeout=timeout_seconds, max_retries=0)

    async def generate(self, system: str, messages: list[dict],
                       tools: list[dict], must_call: bool = False) -> LLMResponse:
        kwargs: dict = {}
        if tools:
            kwargs["tools"] = [{"type": "function", "function": {
                "name": t["name"], "description": t["description"],
                "parameters": t["parameters"]}} for t in tools]
            kwargs["tool_choice"] = "required" if must_call else "auto"
        resp = await self._call(self.client.chat.completions.create(
            model=self.model, messages=to_groq_messages(system, messages),
            temperature=0.4, **kwargs))
        return parse_groq_response(resp)

    async def transcribe(self, audio: bytes, mime: str, prompt: str,
                         language: Optional[str]) -> str:
        """Whisper. `prompt` is for Gemini; Whisper only gets the language code."""
        kwargs: dict = {"language": language} if language else {}
        ext = mime.split("/")[-1].replace("mpeg", "mp3")
        resp = await self._call(self.client.audio.transcriptions.create(
            file=(f"voice.{ext}", audio), model=self.stt_model, temperature=0.0, **kwargs))
        return (getattr(resp, "text", "") or "").strip()

    @staticmethod
    async def _call(request: Awaitable[T]) -> T:
        import groq

        try:
            return await request
        except groq.APIStatusError as e:
            code = e.status_code
            raise LLMError(f"Groq {code}: {e.message}", retryable=code == 429 or code >= 500,
                           status=code) from e
        except groq.APIConnectionError as e:  # includes timeouts
            raise LLMError(f"Groq network error: {e!r}", retryable=True) from e


# ---------------------------------------------------------------- router

class LLMClient:
    """Tries each provider in order (Gemini, then Groq)."""

    def __init__(self, providers: list[Provider], retry_delay: float = 1.0) -> None:
        self.providers = providers
        self.retry_delay = retry_delay
        self._cooldown_until: dict[str, float] = {}

    async def generate(self, system: str, messages: list[dict],
                       tools: list[dict], must_call: bool = False) -> LLMResponse:
        """`must_call`: the answer has to be one of `tools`, not text."""
        if not self.providers:
            raise LLMUnavailable("No LLM configured: set GEMINI_API_KEY + GEMINI_MODEL "
                                 "and/or GROQ_API_KEY + GROQ_MODEL")
        has_image = any(m.get("image") for m in messages)
        candidates = [p for p in self.providers if p.supports_images or not has_image]
        if not candidates:
            raise LLMUnavailable("This turn has a photo, but only text-only LLMs are set up")
        return await self._first_working(
            candidates, lambda p: p.generate(system, messages, tools, must_call))

    async def transcribe(self, audio: bytes, mime: str, prompt: str,
                         language: Optional[str] = None) -> str:
        """Speech → text with the first provider that can listen to audio."""
        candidates = [p for p in self.providers if getattr(p, "supports_audio", False)]
        if not candidates:
            raise LLMUnavailable("No speech-to-text configured: set GEMINI_API_KEY + "
                                 "GEMINI_MODEL (or GROQ_STT_MODEL)")
        return await self._first_working(
            candidates, lambda p: p.transcribe(audio, mime, prompt, language))

    async def _first_working(self, candidates: list[Provider],
                             call: Callable[[Provider], Awaitable[T]]) -> T:
        # Skip providers that just failed, unless that leaves nothing to try.
        now = time.monotonic()
        ready = [p for p in candidates if self._cooldown_until.get(p.name, 0) <= now]
        errors: list[str] = []

        for p in ready or candidates:
            for attempt in (1, 2):
                try:
                    result = await call(p)
                    self._cooldown_until.pop(p.name, None)
                    return result
                except LLMError as e:
                    errors.append(str(e))
                    log.warning("%s failed (attempt %d): %s", p.name, attempt, e)
                    if e.retryable and attempt == 1:
                        await asyncio.sleep(self.retry_delay)
                        continue
                    if e.retryable:
                        self._cooldown_until[p.name] = time.monotonic() + COOLDOWN_SECONDS
                    break

        raise LLMUnavailable("All LLM providers failed: " + " | ".join(errors))


def create_llm(settings: Settings) -> LLMClient:
    providers: list[Provider] = []
    timeout = settings.llm_timeout_seconds
    if settings.gemini_api_key and settings.gemini_model:
        providers.append(GeminiProvider(settings.gemini_api_key, settings.gemini_model, timeout,
                                        settings.gemini_base_url, settings.gemini_api_version))
    if settings.groq_api_key and settings.groq_model:
        providers.append(GroqProvider(settings.groq_api_key, settings.groq_model, timeout,
                                      settings.groq_stt_model))
    if not providers:
        log.warning("No LLM keys set: the bot can't reply to normal messages yet")
    else:
        log.info("LLM providers: %s", ", ".join(p.name for p in providers))
    return LLMClient(providers)
