"""The agent: a small tool-calling loop (plan §6.3).

Each step asks the LLM what to do. If it calls tools, we run them and loop again with
the results. It stops when the LLM writes a plain reply, when a question tool has
shown her a question (we wait for her answer), or after MAX_STEPS.

Common knowledge questions can be answered from the answer cache (see app/rag/cache.py)
without calling the LLM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from app.agent import prompts, tools
from app.agent.llm import LLMClient
from app.i18n.strings import t
from app.log import get_logger
from app.profile import service as profile_service
from app.rag import cache
from app.roadmap import service as roadmap

log = get_logger(__name__)

MAX_STEPS = 6
HISTORY_MESSAGES = 12


@dataclass
class AgentResult:
    text: str
    attachments: list[dict] = field(default_factory=list)
    steps: int = 0
    tools_used: list[str] = field(default_factory=list)
    hit_step_limit: bool = False
    from_cache: bool = False


async def run_agent(
    ctx: tools.ToolContext,
    user_text: str,
    history: list[dict],
    llm: LLMClient,
    image: Optional[tuple[bytes, str]] = None,
    max_steps: int = MAX_STEPS,
) -> AgentResult:
    """`history` is the earlier conversation: [{"role": "user"|"assistant", "content"}]."""
    turn: dict = {"role": "user", "content": user_text}
    if image:
        turn["image"] = image
    messages: list[dict] = [{"role": m["role"], "content": m["content"]}
                            for m in history[-HISTORY_MESSAGES:]] + [turn]
    attachments: list[dict] = []
    tools_used: list[str] = []

    key = None
    if image is None and profile_service.is_complete(ctx.profile):
        tasks = await ctx.store.list_tasks(ctx.user.id)
        key = cache.cache_key(ctx.user.language, user_text,
                              [f"{tk['rule_id']}:{tk['status']}" for tk in tasks])
        if cached := await cache.lookup(ctx.store, ctx.settings, key):
            log.info("Answered from the answer cache")
            return AgentResult(text=cached, steps=0, from_cache=True)

    checked = checking = False
    for step in range(1, max_steps + 1):
        # Rebuilt each step: the profile or the roadmap may have changed.
        tasks = await ctx.store.list_tasks(ctx.user.id)
        system = prompts.build(ctx.user, ctx.profile,
                               roadmap_summary=roadmap.summary_for_prompt(tasks))
        resp = await llm.generate(system, messages, _SAVE_TOOLS if checking else tools.TOOL_SCHEMAS,
                                  must_call=checking)
        checking = False

        if (not resp.tool_calls and not checked and step < max_steps - 1 and tasks
                and "mark_task" not in tools_used and _SAYS_FINISHED.search(user_text)):
            # Models sometimes say "I've recorded it" without calling the tool.
            checked = checking = True
            log.info("She may have finished a step, but nothing was saved: checking")
            messages += [{"role": "assistant", "content": resp.text},
                         {"role": "user", "content": _SAVE_CHECK}]
            continue

        if not resp.tool_calls:
            text, question = await _tidy(ctx, resp.text, attachments)
            attachments.extend(question)
            if not text and not attachments:
                log.warning("LLM gave an empty reply")
                text = t("try_again", ctx.user.language)
            elif await cache.remember(ctx.store, ctx.settings, key, text, cache.safe_sources(
                    tools_used, ctx.knowledge_results, attachments)):
                log.info("Answer saved in the answer cache")
            return AgentResult(text=text, attachments=attachments, steps=step,
                               tools_used=tools_used)

        messages.append({"role": "assistant", "content": resp.text,
                         "tool_calls": resp.tool_calls, "raw": resp.raw})
        asked = False
        for call in resp.tool_calls:
            if call.name == _NOTHING_TO_SAVE["name"]:
                messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                                 "content": {"ok": True, "saved": "nothing, so don't say it was"}})
                continue
            tools_used.append(call.name)
            if asked and call.name in tools.QUESTION_TOOLS:
                result: dict = {"error": "only one question at a time; this one was not shown"}
            else:
                result = await tools.dispatch(ctx, call.name, call.args)
            attachments.extend(result.pop("attachments", []))
            asked = result.pop("ends_turn", False) or asked
            log.info("tool %s → %s", call.name, _short(result))
            messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                             "content": result})

        if asked:
            # The question is already on her screen: send any text that came with it
            # (e.g. "Wonderful!") and wait for her answer.
            text, _ = await _tidy(ctx, resp.text, attachments)
            return AgentResult(text=text, attachments=attachments, steps=step,
                               tools_used=tools_used)

    log.warning("Agent hit the %d-step limit", max_steps)
    return AgentResult(text="" if attachments else t("try_again", ctx.user.language),
                       attachments=attachments, steps=max_steps, tools_used=tools_used,
                       hit_step_limit=True)


_SAYS_FINISHED = re.compile(
    r"\b(done|finished|completed?|started|skip|got my|received)\b"
    r"|हो गय|हो गई|पूरा|पूरी|कर लिय|कर दिय|मिल गय|मिल गई|शुरू कर|छोड़"
    r"|ಮುಗಿ|ಆಯಿತು|ಆಗಿದೆ|ಪೂರ್ಣ|ಸಿಕ್ಕಿ|ಬಂದಿದೆ|ಮಾಡಿದ್ದೇನೆ|ಶುರು", re.IGNORECASE)
_SAVE_CHECK = (
    "[system check: she has not seen your reply yet, and nothing was saved. If her last message "
    "says she started, finished or wants to skip a roadmap step, call mark_task now. Otherwise "
    "call nothing_to_save. Don't mention this check.]")
# For the check, the model must pick one of these two (asked in words only, it sometimes
# answered "I've updated your plan" again without saving).
_NOTHING_TO_SAVE = {
    "name": "nothing_to_save",
    "description": "Her last message doesn't say she started, finished or wants to skip a step.",
    "parameters": {"type": "object", "properties": {}},
}
_SAVE_TOOLS = [s for s in tools.TOOL_SCHEMAS if s["name"] == "mark_task"] + [_NOTHING_TO_SAVE]

# Past questions are in the history as "question\n[options: Yes | No]", and models sometimes
# copy that as text instead of calling a question tool.
_OPTIONS_NOTE = re.compile(r"\s*\[options:([^\]]*)\]\s*", re.IGNORECASE)


async def _tidy(ctx: tools.ToolContext, text: str, attachments: list[dict]
                ) -> tuple[str, list[dict]]:
    """WhatsApp bold (*x*, not **x**), and "[options: …]" text as real buttons.

    Returns (text, the question to attach). No question is added if one is already there.
    """
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text or "")
    text = re.sub(r"\s*\([a-z]+(?:_[a-z]+)+\)", "", text)  # a tool's field name, "(who_can_apply)"
    # Gemini sometimes starts a Hindi reply with a word in Urdu letters, e.g. "بہت बढ़िया!".
    text = re.sub(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]+[ \t]*", "",
                  text.replace("بہت", "बहुत"))
    lang = ctx.user.language
    text = re.sub(r"^Source:", t("source_line", lang), text, flags=re.MULTILINE)
    text = re.sub(r"\(checked (\d{4}-\d\d-\d\d)\)", rf"({t('source_checked', lang)} \1)", text)
    note = _OPTIONS_NOTE.search(text)
    if not note:
        return text, []
    before = text[:note.start()].strip()
    text = _OPTIONS_NOTE.sub("\n\n", text).strip()
    if any(a["type"] in ("buttons", "list") for a in attachments):
        return text, []
    intro, _, question = before.rpartition("\n\n")
    result = await tools.dispatch(ctx, "ask_with_buttons", {
        "question": question, "options": [o.strip() for o in note.group(1).split("|") if o.strip()]})
    if not result.get("attachments"):
        return text, []
    after = text[len(before):].strip()
    return "\n\n".join(part for part in (intro.strip(), after) if part), result["attachments"]


def _short(result: dict, limit: int = 300) -> str:
    s = str(result)
    return s if len(s) <= limit else s[:limit] + "…"
