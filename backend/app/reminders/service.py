"""Reminders and "a rule changed" notices (plan §6.12, §6.13 step 5, Phase 9).

`run()` is called once a day by `POST /cron/reminders` (GitHub Actions). It:
1. Reminds her about a step that is due within REMINDER_DUE_DAYS (or overdue), or nudges
   her about her next step if she hasn't written for REMINDER_INACTIVE_DAYS.
2. Tells users whose roadmap has a step affected by a changed official source.

WhatsApp only allows free text within 24 hours of her last message. Outside that window
we need an approved template (WA_REMINDER_TEMPLATE); without one, the message is skipped
and logged. Nobody gets more than one reminder in 24 hours, and each user hears about a
source change at most once.

The reminder texts are fixed strings (`app/i18n/strings.py`) filled with the step's title
and dates; no LLM and no legal facts here (hard rules 4 and 5).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from app.config import Settings
from app.db import Store, User
from app.i18n.strings import DEFAULT_LANGUAGE, t
from app.log import get_logger
from app.rag.sources import get_sources
from app.roadmap import service as roadmap
from app.rules import engine

log = get_logger(__name__)

WINDOW = timedelta(hours=24)
# A message sent right at the end of the window could arrive after it closes.
WINDOW_MARGIN = timedelta(minutes=30)
ONCE_PER = timedelta(hours=24)
IST = timezone(timedelta(hours=5, minutes=30))  # due dates are Indian calendar dates


def _now() -> datetime:
    return datetime.now(timezone.utc)


def in_window(user: User, now: datetime) -> bool:
    """Can we send her free text? (She wrote to us in the last 24 hours.)"""
    last = user.last_inbound_at
    return last is not None and now - last < WINDOW - WINDOW_MARGIN


def _fmt(d: date) -> str:
    return d.strftime("%d-%m-%Y")


def _title(rule_id: str, lang: str) -> str:
    rule = engine.get_rule(rule_id)
    return rule.title.get(lang) if rule else rule_id


@dataclass
class Message:
    rule_id: str
    text: str  # free text, inside the 24-hour window
    template_param: str  # the template's {{1}}, outside it


def plan_reminder(user: User, tasks: list[dict], now: datetime, s: Settings
                  ) -> tuple[Optional[Message], str]:
    """What to remind her about, if anything: (message, reason). Pure, for tests."""
    if any(tk.get("reminder_sent_at") and now - tk["reminder_sent_at"] < ONCE_PER
           for tk in tasks):
        return None, "recent"
    lang = user.language or DEFAULT_LANGUAGE
    today = now.astimezone(IST).date()
    repeat = timedelta(days=s.reminder_repeat_days)
    open_tasks = [tk for tk in roadmap.open_tasks(tasks)
                  if not (tk.get("reminder_sent_at") and now - tk["reminder_sent_at"] < repeat)]

    due_soon = sorted((tk for tk in open_tasks if tk.get("due_date")
                       and tk["due_date"] <= today + timedelta(days=s.reminder_due_days)),
                      key=lambda tk: (tk["due_date"], tk["position"]))
    if due_soon:
        tk = due_soon[0]
        title, when = _title(tk["rule_id"], lang), _fmt(tk["due_date"])
        key = "reminder_overdue" if tk["due_date"] < today else "reminder_due"
        return Message(tk["rule_id"], t(key, lang, title=title, date=when),
                       t("reminder_tpl_due", lang, title=title, date=when)), "due"

    last = user.last_inbound_at
    if open_tasks and last and now - last > timedelta(days=s.reminder_inactive_days):
        tk = open_tasks[0]
        title, p = _title(tk["rule_id"], lang), roadmap.progress(tasks)
        return Message(tk["rule_id"],
                       t("reminder_next", lang, title=title, done=str(p["done"]),
                         total=str(p["total"])),
                       t("reminder_tpl_next", lang, title=title)), "inactive"
    return None, "nothing_due"


async def _deliver(store: Store, sender, s: Settings, user: User, msg: Message,
                   now: datetime) -> str:
    """Send it the allowed way. Returns text | template | no_template | failed."""
    lang = user.language or DEFAULT_LANGUAGE
    try:
        if in_window(user, now):
            await sender.send_text(user.wa_id, msg.text)
            sent, how = msg.text, "text"
        elif s.wa_reminder_template:
            await sender.send_template(user.wa_id, s.wa_reminder_template, lang,
                                       [msg.template_param])
            sent, how = msg.template_param, "template"
        else:
            log.info("No WA_REMINDER_TEMPLATE: skipped a message to %s (outside the "
                     "24-hour window)", user.wa_id)
            return "no_template"
    except Exception as e:  # one failed send must not stop the others
        log.warning("Reminder to %s failed: %s", user.wa_id, e)
        return "failed"
    # So the agent knows what she's replying to.
    await store.save_message(user.id, "assistant", sent, {"kind": "reminder", "via": how})
    return how


async def send_reminders(store: Store, sender, s: Settings, now: datetime) -> Counter:
    counts: Counter = Counter()
    for user, tasks in await store.users_with_tasks(list(roadmap.OPEN)):
        msg, reason = plan_reminder(user, tasks, now, s)
        if msg is None:
            counts[reason] += 1
            continue
        result = await _deliver(store, sender, s, user, msg, now)
        counts[result] += 1
        if result in ("text", "template"):
            await store.set_reminder_sent(user.id, msg.rule_id, now)
    return counts


def _notice(user: User, tasks: list[dict], rule_ids: list[str], source: str
            ) -> Optional[Message]:
    """The "a rule changed" message for one user, or None if no step of hers is affected."""
    lang = user.language or DEFAULT_LANGUAGE
    hit = [tk for tk in tasks
           if tk["status"] != "skipped"
           and (tk["rule_id"] in rule_ids or f"form:{tk['rule_id']}" in rule_ids)]
    if not hit:
        return None
    title = _title(hit[0]["rule_id"], lang)
    text = t("notice_changed", lang, source=source, title=title)
    if any(tk["rule_id"] == "create_label" and tk["notes"].get("label") for tk in hit):
        text += "\n\n" + t("notice_label", lang)
    return Message(hit[0]["rule_id"], text, t("notice_tpl", lang, source=source, title=title))


async def send_change_notices(store: Store, sender, s: Settings, now: datetime) -> Counter:
    counts: Counter = Counter()
    titles = {src.id: src.title for src in get_sources()}
    changes = [c for c in await store.list_source_changes(open_only=False)
               if c["kind"] == "changed" and c["affected_rule_ids"]
               and not c["users_notified_at"]]
    for change in changes:
        rule_ids = list(change["affected_rule_ids"])
        task_ids = [r.removeprefix("form:") for r in rule_ids if not r.startswith("scheme:")]
        done = await store.notified_user_ids(change["id"])
        waiting = 0
        for user, tasks in await store.users_with_tasks(
                ["todo", "in_progress", "done"], task_ids):
            if user.id in done:
                continue
            msg = _notice(user, tasks, rule_ids,
                          titles.get(change["source_id"], change["source_id"]))
            if msg is None:
                continue
            result = await _deliver(store, sender, s, user, msg, now)
            counts[result] += 1
            if result in ("text", "template"):
                await store.add_change_notice(change["id"], user.id)
            else:
                waiting += 1
        # Users outside the window are tried again on later runs, for a while.
        too_old = now - change["created_at"] > timedelta(days=s.rule_notice_days)
        if not waiting or too_old:
            await store.set_change_notified(change["id"])
            counts["changes_closed"] += 1
    return counts


async def run(store: Store, sender, s: Settings, now: Optional[datetime] = None) -> dict:
    now = now or _now()
    reminders = await send_reminders(store, sender, s, now)
    notices = await send_change_notices(store, sender, s, now)
    report = {"reminders": dict(reminders), "notices": dict(notices)}
    log.info("Reminders run: %s", report)
    return report
