"""A fake LLM that returns scripted replies, so the agent is tested without the network."""

from __future__ import annotations

from typing import Any, Callable, Optional, Union

from app.agent.llm import LLMResponse, ToolCall

Step = Union[str, LLMResponse, Exception, Callable[..., Any]]


def reply(text: str) -> LLMResponse:
    return LLMResponse(text=text, provider="fake")


def calls(*tool_calls: tuple[str, dict], text: str = "") -> LLMResponse:
    """calls(("update_profile", {"product": "pickle"}), ("ask_with_buttons", {...}))"""
    return LLMResponse(
        text=text, provider="fake",
        tool_calls=[ToolCall(id=f"call_{i}", name=n, args=a)
                    for i, (n, a) in enumerate(tool_calls)])


class FakeLLM:
    """Returns the scripted steps in order, then `default` forever.

    A step may be a string (plain reply), an LLMResponse, an exception (raised) or a
    function (system, messages) → step.
    """

    def __init__(self, *script: Step, default: Step = "(fake reply)") -> None:
        self.script = list(script)
        self.default = default
        self.calls: list[dict] = []
        # Speech-to-text: transcripts returned in order (str, or an exception to raise).
        self.transcripts: list[Union[str, Exception]] = []
        self.transcribe_calls: list[dict] = []

    async def transcribe(self, audio: bytes, mime: str, prompt: str,
                         language: Optional[str] = None) -> str:
        self.transcribe_calls.append({"audio": audio, "mime": mime, "prompt": prompt,
                                      "language": language})
        result = self.transcripts.pop(0) if self.transcripts else "(fake transcript)"
        if isinstance(result, Exception):
            raise result
        return result

    async def generate(self, system: str, messages: list[dict], tools: list[dict],
                       must_call: bool = False) -> LLMResponse:
        self.calls.append({"system": system, "messages": list(messages), "tools": tools,
                           "must_call": must_call})
        step = self.script.pop(0) if self.script else self.default
        if callable(step) and not isinstance(step, LLMResponse):
            step = step(system, messages)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            return reply(step)
        return step


class FakeEmbedder:
    """Deterministic 'embeddings' without the network: a bag of words hashed into
    EMBED_DIM buckets. Texts that share words get similar vectors."""

    def __init__(self, fail: Optional[Exception] = None) -> None:
        self.calls: list[tuple[list[str], str]] = []
        self.fail = fail

    async def embed(self, texts: list[str], task: str) -> list[list[float]]:
        import hashlib
        import re

        from app.rag.embed import EMBED_DIM, normalize

        self.calls.append((list(texts), task))
        if self.fail:
            raise self.fail
        out = []
        for text in texts:
            v = [0.0] * EMBED_DIM
            for word in re.findall(r"\w+", text.lower()):
                v[int(hashlib.md5(word.encode()).hexdigest(), 16) % EMBED_DIM] += 1.0
            out.append(normalize(v))
        return out
