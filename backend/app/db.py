"""Data access.

Two interchangeable stores with the same methods:
- `PostgresStore`: the real one (Supabase), used when DATABASE_URL is set.
- `MemoryStore`: an in-memory fake for tests and for trying the bot locally without a
  database. Data is lost on restart.
"""

from __future__ import annotations

import json
import math
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from app.log import get_logger

log = get_logger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class User:
    id: str
    wa_id: str
    name: Optional[str] = None
    language: Optional[str] = None  # 'kn' | 'hi' | 'en' | None
    journey_token: str = field(default_factory=lambda: secrets.token_hex(9))
    last_inbound_at: Optional[datetime] = None


class Store(Protocol):
    async def open(self) -> None: ...
    async def close(self) -> None: ...
    async def mark_processed(self, wa_message_id: str) -> bool:
        """Return True the first time an id is seen, False for duplicates."""
    async def get_or_create_user(self, wa_id: str, name: Optional[str] = None) -> User: ...
    async def get_user_by_journey_token(self, token: str) -> Optional[User]:
        """The user whose private journey link has this token (Phase 8), or None."""
    async def touch_inbound(self, user_id: str, at: Optional[datetime] = None) -> None:
        """Set last_inbound_at (default now). `at` is only for tests and the DRY_RUN demo."""
    async def set_language(self, user_id: str, language: str) -> None: ...
    async def reset_user(self, user_id: str) -> User:
        """Forget everything about her (chat, profile, roadmap, documents, language) and
        give her a new journey link. For starting a demo again (`scripts/seed_demo.py`)."""
    async def save_message(
        self, user_id: str, role: str, content: str, meta: Optional[dict] = None
    ) -> None: ...
    async def add_outbox(self, wa_id: str, payload: dict) -> int: ...
    async def list_outbox(self, wa_id: Optional[str] = None, after_id: int = 0) -> list[dict]: ...
    async def recent_messages(self, user_id: str, limit: int = 12) -> list[dict]:
        """Last `limit` user/assistant messages, oldest first: [{"role", "content"}]."""
    async def get_profile(self, user_id: str) -> dict: ...
    async def save_profile(self, user_id: str, data: dict, is_complete: bool) -> None: ...
    # Roadmap tasks. A task is {"rule_id", "stage", "position", "status", "due_date",
    # "notes", "updated_at", "reminder_sent_at"}; one per (user, rule).
    async def list_tasks(self, user_id: str) -> list[dict]:
        """Her tasks, by position."""
    async def upsert_task(self, user_id: str, rule_id: str, stage: str, position: int,
                          due_date: Optional[date] = None) -> None:
        """Add the task, or update its stage/position. Keeps status, notes and due date."""
    async def update_task(self, user_id: str, rule_id: str, status: Optional[str] = None,
                          notes: Optional[dict] = None) -> Optional[dict]:
        """Set the status and/or merge in notes. Returns the task, or None if not found."""
    async def delete_tasks(self, user_id: str, rule_ids: list[str]) -> None: ...

    # Reminders (Phase 9)
    async def users_with_tasks(self, statuses: list[str], rule_ids: Optional[list[str]] = None
                               ) -> list[tuple[User, list[dict]]]:
        """Users with at least one task in `statuses` (and, if given, `rule_ids`), each with
        ALL her tasks by position."""
    async def set_reminder_sent(self, user_id: str, rule_id: str,
                                at: Optional[datetime]) -> None:
        """Set (or clear, with None) a task's reminder_sent_at."""
    async def set_due_date(self, user_id: str, rule_id: str, due: Optional[date]) -> None: ...
    async def notified_user_ids(self, change_id: int) -> set[str]:
        """Users already told about this source change."""
    async def add_change_notice(self, change_id: int, user_id: str) -> None: ...
    async def set_change_notified(self, change_id: int) -> None:
        """Set users_notified_at: nobody else will be told about this change."""

    # Knowledge base (Phase 5). A source is {"id", "title", "url", "kind", "review_status",
    # "last_checked_at", "last_changed_at"}. Each download with new text is a version;
    # only the `active` version's chunks are searched.
    async def upsert_source(self, source_id: str, title: str, url: str,
                            kind: str = "document") -> None: ...
    async def list_sources(self) -> list[dict]: ...
    async def active_version(self, source_id: str) -> Optional[dict]:
        """{"id", "sha256", "fetched_at"} of the active version, or None."""
    async def touch_source(self, source_id: str) -> None:
        """Set last_checked_at = now (the text was checked and hasn't changed)."""
    async def save_version(self, source_id: str, sha256: str, text: str,
                           chunks: list[dict]) -> int:
        """Make this text the active version with these chunks ({"chunk_index",
        "content", "page", "embedding"}). Older versions become superseded and their
        chunks are deleted. `last_changed_at` is set only if the text differs from the
        old active version (saving the same text again just re-embeds it). Returns the
        version id."""
    async def search_chunks(self, embedding: list[float], k: int = 4) -> list[dict]:
        """Closest chunks of ACTIVE versions: {"source_id", "source_title", "source_url",
        "page", "content", "score", "review_status", "last_checked_at"}, best first."""
    async def knowledge_stats(self) -> dict:
        """{"sources": sources with an active version, "chunks": searchable chunks}"""
    async def get_cached_answer(self, key: str, max_age_days: int) -> Optional[str]: ...
    async def save_cached_answer(self, key: str, answer: str, source_ids: list[str]) -> None: ...
    async def delete_cached_answers(self, source_ids: list[str]) -> int:
        """Delete cached answers that used any of these sources. Returns how many."""

    # Freshness watcher (Phase 5b). A change is {"id", "source_id", "kind", "old_version_id",
    # "new_version_id", "new_url", "summary", "affected_rule_ids", "users_notified_at",
    # "reviewed_by", "reviewed_at", "created_at"}; kind is changed | new_document |
    # unreachable. A change is "open" until the team marks it reviewed.
    async def version_text(self, version_id: int) -> Optional[str]:
        """The extracted text of a version (to compare with a new download)."""
    async def set_review_status(self, source_id: str, status: str) -> None:
        """'ok' or 'needs_review'."""
    async def add_source_change(self, source_id: str, kind: str, *,
                                old_version_id: Optional[int] = None,
                                new_version_id: Optional[int] = None,
                                new_url: Optional[str] = None, summary: Optional[str] = None,
                                affected_rule_ids: Optional[list[str]] = None) -> int: ...
    async def list_source_changes(self, source_id: Optional[str] = None,
                                  open_only: bool = True) -> list[dict]:
        """Changes, oldest first."""
    async def mark_changes_reviewed(self, source_id: str, reviewed_by: str) -> int:
        """Close the open changes of a source. Returns how many."""

    # Files made for her (Phase 6): {"id", "kind", "title", "url", "created_at"}.
    # kind: label_pdf | label_png | listing | datasheet | checklist
    async def add_document(self, user_id: str, kind: str, title: str, url: str) -> str: ...
    async def list_documents(self, user_id: str) -> list[dict]:
        """Newest first."""


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class MemoryStore:
    def __init__(self, knowledge_file: Optional[Path] = None) -> None:
        # Knowledge-base tables are saved to this JSON file (if set), so the knowledge
        # base built by `python -m app.rag.ingest` survives without a database.
        self.knowledge_file = knowledge_file
        self.sources: dict[str, dict] = {}
        self.versions: list[dict] = []  # {"id", "source_id", "sha256", "fetched_at", "status", "text"}
        self.chunks: list[dict] = []    # {"version_id", "source_id", "chunk_index", "content", "page", "embedding"}
        self.answer_cache: dict[str, dict] = {}
        self.processed: set[str] = set()
        self.users: dict[str, User] = {}  # by wa_id
        self.messages: list[dict] = []
        self.outbox: list[dict] = []
        self.profiles: dict[str, dict] = {}  # by user_id: {"data", "is_complete"}
        self.tasks: dict[str, dict[str, dict]] = {}  # by user_id, then rule_id
        self.changes: list[dict] = []  # source_changes rows
        self.notices: set[tuple[int, str]] = set()  # (change_id, user_id) already told
        self.documents: list[dict] = []  # {"id", "user_id", "kind", "title", "url", "created_at"}

    async def open(self) -> None:
        log.warning("DATABASE_URL is empty: using the in-memory store (data is not saved)")
        if self.knowledge_file and Path(self.knowledge_file).exists():
            self._load_knowledge()

    async def close(self) -> None:
        pass

    # The knowledge file: {"sources", "versions", "chunks", "changes"}; datetimes as ISO text.
    _DATE_KEYS = ("last_checked_at", "last_changed_at", "fetched_at", "created_at",
                  "reviewed_at", "users_notified_at")

    def _load_knowledge(self) -> None:
        data = json.loads(Path(self.knowledge_file).read_text(encoding="utf-8"))

        def dates(row: dict) -> dict:
            return {k: (datetime.fromisoformat(v) if k in self._DATE_KEYS and v else v)
                    for k, v in row.items()}

        self.sources = {r["id"]: dates(r) for r in data.get("sources", [])}
        self.versions = [dates(r) for r in data.get("versions", [])]
        self.chunks = data.get("chunks", [])
        self.changes = [dates(r) for r in data.get("changes", [])]
        log.info("Loaded the local knowledge base: %d sources, %d chunks",
                 len(self.sources), len(self.chunks))

    def _save_knowledge(self) -> None:
        if not self.knowledge_file:
            return

        def plain(row: dict) -> dict:
            return {k: (v.isoformat() if isinstance(v, datetime) else v)
                    for k, v in row.items()}

        path = Path(self.knowledge_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "sources": [plain(r) for r in self.sources.values()],
            "versions": [plain(r) for r in self.versions],
            "chunks": self.chunks,
            "changes": [plain(r) for r in self.changes],
        }, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    async def mark_processed(self, wa_message_id: str) -> bool:
        if wa_message_id in self.processed:
            return False
        self.processed.add(wa_message_id)
        return True

    async def get_or_create_user(self, wa_id: str, name: Optional[str] = None) -> User:
        user = self.users.get(wa_id)
        if user is None:
            user = User(id=str(uuid.uuid4()), wa_id=wa_id, name=name)
            self.users[wa_id] = user
        elif name and not user.name:
            user.name = name
        return user

    def _by_id(self, user_id: str) -> User:
        return next(u for u in self.users.values() if u.id == user_id)

    async def get_user_by_journey_token(self, token: str) -> Optional[User]:
        return next((u for u in self.users.values() if u.journey_token == token), None)

    async def touch_inbound(self, user_id: str, at: Optional[datetime] = None) -> None:
        self._by_id(user_id).last_inbound_at = at or _now()

    async def set_language(self, user_id: str, language: str) -> None:
        self._by_id(user_id).language = language

    async def reset_user(self, user_id: str) -> User:
        user = self._by_id(user_id)
        self.messages = [m for m in self.messages if m["user_id"] != user_id]
        self.documents = [d for d in self.documents if d["user_id"] != user_id]
        self.profiles.pop(user_id, None)
        self.tasks.pop(user_id, None)
        self.notices = {(c, u) for c, u in self.notices if u != user_id}
        user.language = None
        user.journey_token = secrets.token_hex(9)
        return user

    async def save_message(
        self, user_id: str, role: str, content: str, meta: Optional[dict] = None
    ) -> None:
        self.messages.append(
            {"user_id": user_id, "role": role, "content": content, "meta": meta or {}}
        )

    async def add_outbox(self, wa_id: str, payload: dict) -> int:
        row = {"id": len(self.outbox) + 1, "wa_id": wa_id, "payload": payload,
               "created_at": _now().isoformat()}
        self.outbox.append(row)
        return row["id"]

    async def list_outbox(self, wa_id: Optional[str] = None, after_id: int = 0) -> list[dict]:
        return [r for r in self.outbox
                if r["id"] > after_id and (wa_id is None or r["wa_id"] == wa_id)]

    async def recent_messages(self, user_id: str, limit: int = 12) -> list[dict]:
        rows = [m for m in self.messages
                if m["user_id"] == user_id and m["role"] in ("user", "assistant")]
        return [{"role": m["role"], "content": m["content"]} for m in rows[-limit:]]

    async def get_profile(self, user_id: str) -> dict:
        return dict(self.profiles.get(user_id, {}).get("data", {}))

    async def save_profile(self, user_id: str, data: dict, is_complete: bool) -> None:
        self.profiles[user_id] = {"data": dict(data), "is_complete": is_complete}

    async def list_tasks(self, user_id: str) -> list[dict]:
        tasks = self.tasks.get(user_id, {}).values()
        return [{**t, "notes": dict(t["notes"])}
                for t in sorted(tasks, key=lambda t: t["position"])]

    async def upsert_task(self, user_id: str, rule_id: str, stage: str, position: int,
                          due_date: Optional[date] = None) -> None:
        tasks = self.tasks.setdefault(user_id, {})
        if rule_id in tasks:
            tasks[rule_id].update(stage=stage, position=position)
        else:
            tasks[rule_id] = {"rule_id": rule_id, "stage": stage, "position": position,
                              "status": "todo", "due_date": due_date, "notes": {},
                              "updated_at": _now(), "reminder_sent_at": None}

    async def update_task(self, user_id: str, rule_id: str, status: Optional[str] = None,
                          notes: Optional[dict] = None) -> Optional[dict]:
        task = self.tasks.get(user_id, {}).get(rule_id)
        if task is None:
            return None
        if status:
            task["status"] = status
        if notes:
            task["notes"] = {**task["notes"], **notes}
        task["updated_at"] = _now()
        return {**task, "notes": dict(task["notes"])}

    async def delete_tasks(self, user_id: str, rule_ids: list[str]) -> None:
        for rule_id in rule_ids:
            self.tasks.get(user_id, {}).pop(rule_id, None)

    async def users_with_tasks(self, statuses: list[str], rule_ids: Optional[list[str]] = None
                               ) -> list[tuple[User, list[dict]]]:
        out = []
        for user in self.users.values():
            tasks = await self.list_tasks(user.id)
            if any(tk["status"] in statuses and (rule_ids is None or tk["rule_id"] in rule_ids)
                   for tk in tasks):
                out.append((user, tasks))
        return out

    async def set_reminder_sent(self, user_id: str, rule_id: str,
                                at: Optional[datetime]) -> None:
        if task := self.tasks.get(user_id, {}).get(rule_id):
            task["reminder_sent_at"] = at

    async def set_due_date(self, user_id: str, rule_id: str, due: Optional[date]) -> None:
        if task := self.tasks.get(user_id, {}).get(rule_id):
            task["due_date"] = due

    async def notified_user_ids(self, change_id: int) -> set[str]:
        return {uid for cid, uid in self.notices if cid == change_id}

    async def add_change_notice(self, change_id: int, user_id: str) -> None:
        self.notices.add((change_id, user_id))

    async def set_change_notified(self, change_id: int) -> None:
        for c in self.changes:
            if c["id"] == change_id:
                c["users_notified_at"] = _now()
        self._save_knowledge()

    async def upsert_source(self, source_id: str, title: str, url: str,
                            kind: str = "document") -> None:
        row = self.sources.setdefault(source_id, {
            "id": source_id, "review_status": "ok", "last_checked_at": None,
            "last_changed_at": None})
        row.update(title=title, url=url, kind=kind)
        self._save_knowledge()

    async def list_sources(self) -> list[dict]:
        return [dict(r) for r in sorted(self.sources.values(), key=lambda r: r["id"])]

    async def active_version(self, source_id: str) -> Optional[dict]:
        v = next((v for v in self.versions
                  if v["source_id"] == source_id and v["status"] == "active"), None)
        return {"id": v["id"], "sha256": v["sha256"], "fetched_at": v["fetched_at"]} if v else None

    async def touch_source(self, source_id: str) -> None:
        self.sources[source_id]["last_checked_at"] = _now()
        self._save_knowledge()

    async def save_version(self, source_id: str, sha256: str, text: str,
                           chunks: list[dict]) -> int:
        now = _now()
        text_changed = any(v["source_id"] == source_id and v["status"] == "active"
                           and v["sha256"] != sha256 for v in self.versions)
        version = next((v for v in self.versions
                        if v["source_id"] == source_id and v["sha256"] == sha256), None)
        if version is None:
            version = {"id": max((v["id"] for v in self.versions), default=0) + 1,
                       "source_id": source_id, "sha256": sha256}
            self.versions.append(version)
        version.update(fetched_at=now, status="active", text=text)
        for v in self.versions:
            if v["source_id"] == source_id and v is not version:
                v["status"] = "superseded"
        self.chunks = [c for c in self.chunks if c["source_id"] != source_id]
        self.chunks += [{"version_id": version["id"], "source_id": source_id,
                         "chunk_index": c["chunk_index"], "content": c["content"],
                         "page": c.get("page"), "embedding": list(c["embedding"])}
                        for c in chunks]
        src = self.sources[source_id]
        src["last_checked_at"] = now
        if text_changed:
            src["last_changed_at"] = now
        self._save_knowledge()
        return version["id"]

    async def search_chunks(self, embedding: list[float], k: int = 4) -> list[dict]:
        active = {v["id"] for v in self.versions if v["status"] == "active"}
        scored = sorted(((_cosine(embedding, c["embedding"]), c) for c in self.chunks
                         if c["version_id"] in active), key=lambda x: -x[0])
        out = []
        for score, c in scored[:k]:
            src = self.sources[c["source_id"]]
            out.append({"source_id": c["source_id"], "source_title": src["title"],
                        "source_url": src["url"], "page": c["page"], "content": c["content"],
                        "score": round(score, 4), "review_status": src["review_status"],
                        "last_checked_at": src["last_checked_at"]})
        return out

    async def knowledge_stats(self) -> dict:
        active = {v["id"] for v in self.versions if v["status"] == "active"}
        live = [c for c in self.chunks if c["version_id"] in active]
        return {"sources": len({c["source_id"] for c in live}), "chunks": len(live)}

    async def get_cached_answer(self, key: str, max_age_days: int) -> Optional[str]:
        row = self.answer_cache.get(key)
        if row and row["created_at"] >= _now() - timedelta(days=max_age_days):
            return row["answer"]
        return None

    async def save_cached_answer(self, key: str, answer: str, source_ids: list[str]) -> None:
        self.answer_cache[key] = {"answer": answer, "source_ids": list(source_ids),
                                  "created_at": _now()}

    async def delete_cached_answers(self, source_ids: list[str]) -> int:
        gone = [k for k, r in self.answer_cache.items() if set(r["source_ids"]) & set(source_ids)]
        for k in gone:
            del self.answer_cache[k]
        return len(gone)

    async def version_text(self, version_id: int) -> Optional[str]:
        return next((v.get("text") for v in self.versions if v["id"] == version_id), None)

    async def set_review_status(self, source_id: str, status: str) -> None:
        self.sources[source_id]["review_status"] = status
        self._save_knowledge()

    async def add_source_change(self, source_id: str, kind: str, *,
                                old_version_id: Optional[int] = None,
                                new_version_id: Optional[int] = None,
                                new_url: Optional[str] = None, summary: Optional[str] = None,
                                affected_rule_ids: Optional[list[str]] = None) -> int:
        row = {"id": max((c["id"] for c in self.changes), default=0) + 1,
               "source_id": source_id, "kind": kind, "old_version_id": old_version_id,
               "new_version_id": new_version_id, "new_url": new_url, "summary": summary,
               "affected_rule_ids": list(affected_rule_ids or []),
               "users_notified_at": None, "reviewed_by": None, "reviewed_at": None,
               "created_at": _now()}
        self.changes.append(row)
        self._save_knowledge()
        return row["id"]

    async def list_source_changes(self, source_id: Optional[str] = None,
                                  open_only: bool = True) -> list[dict]:
        return [dict(c) for c in self.changes
                if (source_id is None or c["source_id"] == source_id)
                and not (open_only and c["reviewed_at"])]

    async def mark_changes_reviewed(self, source_id: str, reviewed_by: str) -> int:
        rows = [c for c in self.changes if c["source_id"] == source_id and not c["reviewed_at"]]
        for c in rows:
            c.update(reviewed_by=reviewed_by, reviewed_at=_now())
        self._save_knowledge()
        return len(rows)

    async def add_document(self, user_id: str, kind: str, title: str, url: str) -> str:
        doc = {"id": str(uuid.uuid4()), "user_id": user_id, "kind": kind, "title": title,
               "url": url, "created_at": _now()}
        self.documents.append(doc)
        return doc["id"]

    async def list_documents(self, user_id: str) -> list[dict]:
        rows = [d for d in self.documents if d["user_id"] == user_id]
        return [{k: v for k, v in d.items() if k != "user_id"} for d in reversed(rows)]


def _vector(v: list[float]) -> str:
    """pgvector's text format: '[0.1,0.2,...]'"""
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


class PostgresStore:
    def __init__(self, dsn: str) -> None:
        from psycopg_pool import AsyncConnectionPool

        # prepare_threshold=None: Supabase's connection pooler doesn't support
        # prepared statements.
        self.pool = AsyncConnectionPool(
            dsn, min_size=1, max_size=5, open=False,
            timeout=15,  # seconds to wait for a free connection
            kwargs={"autocommit": True, "prepare_threshold": None, "connect_timeout": 10},
        )

    async def open(self) -> None:
        await self.pool.open(wait=True, timeout=15)
        log.info("Connected to Postgres")

    async def close(self) -> None:
        await self.pool.close()

    async def _fetchone(self, sql: str, params: tuple = ()) -> Optional[tuple]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(sql, params)
            return await cur.fetchone()

    async def _execute(self, sql: str, params: tuple = ()) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(sql, params)

    async def mark_processed(self, wa_message_id: str) -> bool:
        row = await self._fetchone(
            "insert into processed_wa_messages (wa_message_id) values (%s) "
            "on conflict do nothing returning wa_message_id",
            (wa_message_id,),
        )
        return row is not None

    async def get_or_create_user(self, wa_id: str, name: Optional[str] = None) -> User:
        row = await self._fetchone(
            "insert into users (wa_id, name) values (%s, %s) "
            "on conflict (wa_id) do update set name = coalesce(users.name, excluded.name) "
            "returning id, wa_id, name, language, journey_token, last_inbound_at",
            (wa_id, name),
        )
        assert row is not None
        return User(id=str(row[0]), wa_id=row[1], name=row[2], language=row[3],
                    journey_token=row[4], last_inbound_at=row[5])

    async def get_user_by_journey_token(self, token: str) -> Optional[User]:
        row = await self._fetchone(
            "select id, wa_id, name, language, journey_token, last_inbound_at from users "
            "where journey_token = %s", (token,))
        if row is None:
            return None
        return User(id=str(row[0]), wa_id=row[1], name=row[2], language=row[3],
                    journey_token=row[4], last_inbound_at=row[5])

    async def touch_inbound(self, user_id: str, at: Optional[datetime] = None) -> None:
        await self._execute("update users set last_inbound_at = coalesce(%s::timestamptz, now()) "
                            "where id = %s", (at, user_id))

    async def set_language(self, user_id: str, language: str) -> None:
        await self._execute("update users set language = %s where id = %s", (language, user_id))

    async def reset_user(self, user_id: str) -> User:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                for table in ("messages", "business_profiles", "tasks", "documents",
                              "change_notices"):
                    await conn.execute(f"delete from {table} where user_id = %s", (user_id,))
                cur = await conn.execute(
                    "update users set language = null, "
                    "journey_token = encode(gen_random_bytes(9), 'hex') where id = %s "
                    "returning id, wa_id, name, language, journey_token, last_inbound_at",
                    (user_id,))
                row = await cur.fetchone()
        assert row is not None
        return User(id=str(row[0]), wa_id=row[1], name=row[2], language=row[3],
                    journey_token=row[4], last_inbound_at=row[5])

    async def save_message(
        self, user_id: str, role: str, content: str, meta: Optional[dict] = None
    ) -> None:
        await self._execute(
            "insert into messages (user_id, role, content, meta) values (%s, %s, %s, %s)",
            (user_id, role, content, json.dumps(meta or {})),
        )

    async def add_outbox(self, wa_id: str, payload: dict) -> int:
        row = await self._fetchone(
            "insert into outbox (wa_id, payload) values (%s, %s) returning id",
            (wa_id, json.dumps(payload)),
        )
        assert row is not None
        return int(row[0])

    async def list_outbox(self, wa_id: Optional[str] = None, after_id: int = 0) -> list[dict]:
        sql = "select id, wa_id, payload, created_at from outbox where id > %s"
        params: tuple[Any, ...] = (after_id,)
        if wa_id:
            sql += " and wa_id = %s"
            params += (wa_id,)
        sql += " order by id"
        async with self.pool.connection() as conn:
            cur = await conn.execute(sql, params)
            rows = await cur.fetchall()
        return [{"id": r[0], "wa_id": r[1], "payload": r[2], "created_at": r[3].isoformat()}
                for r in rows]

    async def recent_messages(self, user_id: str, limit: int = 12) -> list[dict]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "select role, content from ("
                "  select id, role, content from messages"
                "  where user_id = %s and role in ('user', 'assistant')"
                "  order by id desc limit %s"
                ") recent order by id",
                (user_id, limit),
            )
            rows = await cur.fetchall()
        return [{"role": r[0], "content": r[1]} for r in rows]

    async def get_profile(self, user_id: str) -> dict:
        row = await self._fetchone(
            "select data from business_profiles where user_id = %s", (user_id,))
        return dict(row[0]) if row and row[0] else {}

    async def save_profile(self, user_id: str, data: dict, is_complete: bool) -> None:
        await self._execute(
            "insert into business_profiles (user_id, data, is_complete, updated_at) "
            "values (%s, %s, %s, now()) "
            "on conflict (user_id) do update set data = excluded.data, "
            "is_complete = excluded.is_complete, updated_at = now()",
            (user_id, json.dumps(data), is_complete),
        )

    _TASK_COLUMNS = ("rule_id, stage, position, status, due_date, notes, updated_at, "
                     "reminder_sent_at")

    @staticmethod
    def _task(row: tuple) -> dict:
        return {"rule_id": row[0], "stage": row[1], "position": row[2], "status": row[3],
                "due_date": row[4], "notes": dict(row[5] or {}), "updated_at": row[6],
                "reminder_sent_at": row[7]}

    async def list_tasks(self, user_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                f"select {self._TASK_COLUMNS} from tasks where user_id = %s "
                "order by position", (user_id,))
            rows = await cur.fetchall()
        return [self._task(r) for r in rows]

    async def upsert_task(self, user_id: str, rule_id: str, stage: str, position: int,
                          due_date: Optional[date] = None) -> None:
        await self._execute(
            "insert into tasks (user_id, rule_id, stage, position, due_date) "
            "values (%s, %s, %s, %s, %s) "
            "on conflict (user_id, rule_id) do update set stage = excluded.stage, "
            "position = excluded.position, due_date = coalesce(tasks.due_date, excluded.due_date)",
            (user_id, rule_id, stage, position, due_date),
        )

    async def update_task(self, user_id: str, rule_id: str, status: Optional[str] = None,
                          notes: Optional[dict] = None) -> Optional[dict]:
        row = await self._fetchone(
            "update tasks set status = coalesce(%s, status), "
            "notes = coalesce(notes, '{}'::jsonb) || %s::jsonb, updated_at = now() "
            f"where user_id = %s and rule_id = %s returning {self._TASK_COLUMNS}",
            (status or None, json.dumps(notes or {}), user_id, rule_id),
        )
        return self._task(row) if row else None

    async def delete_tasks(self, user_id: str, rule_ids: list[str]) -> None:
        if rule_ids:
            await self._execute(
                "delete from tasks where user_id = %s and rule_id = any(%s)",
                (user_id, list(rule_ids)))

    async def users_with_tasks(self, statuses: list[str], rule_ids: Optional[list[str]] = None
                               ) -> list[tuple[User, list[dict]]]:
        task_cols = ", ".join(f"t.{c.strip()}" for c in self._TASK_COLUMNS.split(","))
        sql = ("select u.id, u.wa_id, u.name, u.language, u.journey_token, u.last_inbound_at, "
               f"{task_cols} from users u join tasks t on t.user_id = u.id "
               "where u.id in (select user_id from tasks where status = any(%s)")
        params: tuple[Any, ...] = (list(statuses),)
        if rule_ids is not None:
            sql += " and rule_id = any(%s)"
            params += (list(rule_ids),)
        async with self.pool.connection() as conn:
            cur = await conn.execute(sql + ") order by u.id, t.position", params)
            rows = await cur.fetchall()
        users: dict[str, tuple[User, list[dict]]] = {}
        for r in rows:
            uid = str(r[0])
            if uid not in users:
                users[uid] = (User(id=uid, wa_id=r[1], name=r[2], language=r[3],
                                   journey_token=r[4], last_inbound_at=r[5]), [])
            users[uid][1].append(self._task(r[6:]))
        return list(users.values())

    async def set_reminder_sent(self, user_id: str, rule_id: str,
                                at: Optional[datetime]) -> None:
        await self._execute(
            "update tasks set reminder_sent_at = %s where user_id = %s and rule_id = %s",
            (at, user_id, rule_id))

    async def set_due_date(self, user_id: str, rule_id: str, due: Optional[date]) -> None:
        await self._execute(
            "update tasks set due_date = %s where user_id = %s and rule_id = %s",
            (due, user_id, rule_id))

    async def notified_user_ids(self, change_id: int) -> set[str]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "select user_id from change_notices where change_id = %s", (change_id,))
            return {str(r[0]) for r in await cur.fetchall()}

    async def add_change_notice(self, change_id: int, user_id: str) -> None:
        await self._execute(
            "insert into change_notices (change_id, user_id) values (%s, %s) "
            "on conflict do nothing", (change_id, user_id))

    async def set_change_notified(self, change_id: int) -> None:
        await self._execute(
            "update source_changes set users_notified_at = now() where id = %s", (change_id,))


    _SOURCE_COLUMNS = "id, title, url, kind, review_status, last_checked_at, last_changed_at"

    async def upsert_source(self, source_id: str, title: str, url: str,
                            kind: str = "document") -> None:
        await self._execute(
            "insert into sources (id, title, url, kind) values (%s, %s, %s, %s) "
            "on conflict (id) do update set title = excluded.title, url = excluded.url, "
            "kind = excluded.kind", (source_id, title, url, kind))

    async def list_sources(self) -> list[dict]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(f"select {self._SOURCE_COLUMNS} from sources order by id")
            rows = await cur.fetchall()
        keys = [k.strip() for k in self._SOURCE_COLUMNS.split(",")]
        return [dict(zip(keys, r)) for r in rows]

    async def active_version(self, source_id: str) -> Optional[dict]:
        row = await self._fetchone(
            "select id, sha256, fetched_at from source_versions "
            "where source_id = %s and status = 'active' order by id desc limit 1", (source_id,))
        return {"id": row[0], "sha256": row[1], "fetched_at": row[2]} if row else None

    async def touch_source(self, source_id: str) -> None:
        await self._execute("update sources set last_checked_at = now() where id = %s",
                            (source_id,))

    async def save_version(self, source_id: str, sha256: str, text: str,
                           chunks: list[dict]) -> int:
        async with self.pool.connection() as conn:
            async with conn.transaction():
                cur = await conn.execute(
                    "select exists (select 1 from source_versions where source_id = %s "
                    "and status = 'active' and sha256 <> %s)", (source_id, sha256))
                text_changed = (await cur.fetchone())[0]
                cur = await conn.execute(
                    "insert into source_versions (source_id, sha256, status, text) "
                    "values (%s, %s, 'active', %s) "
                    "on conflict (source_id, sha256) do update set status = 'active', "
                    "text = excluded.text, fetched_at = now() returning id",
                    (source_id, sha256, text))
                version_id = (await cur.fetchone())[0]
                await conn.execute(
                    "update source_versions set status = 'superseded' "
                    "where source_id = %s and id <> %s", (source_id, version_id))
                await conn.execute("delete from knowledge_chunks where source_id = %s",
                                   (source_id,))
                cur = await conn.execute("select title, url from sources where id = %s",
                                         (source_id,))
                title, url = await cur.fetchone()
                async with conn.cursor() as c:
                    await c.executemany(
                        "insert into knowledge_chunks (source_id, version_id, source_title, "
                        "source_url, page, chunk_index, content, embedding) "
                        "values (%s, %s, %s, %s, %s, %s, %s, %s::vector)",
                        [(source_id, version_id, title, url, ch.get("page"), ch["chunk_index"],
                          ch["content"], _vector(ch["embedding"])) for ch in chunks])
                await conn.execute(
                    "update sources set last_checked_at = now(), last_changed_at = "
                    "case when %s then now() else last_changed_at end where id = %s",
                    (text_changed, source_id))
        return int(version_id)

    async def search_chunks(self, embedding: list[float], k: int = 4) -> list[dict]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "select c.source_id, s.title, s.url, c.page, c.content, "
                "1 - (c.embedding <=> %s::vector) as score, s.review_status, "
                "s.last_checked_at "
                "from knowledge_chunks c "
                "join source_versions v on v.id = c.version_id and v.status = 'active' "
                "join sources s on s.id = c.source_id "
                "order by c.embedding <=> %s::vector limit %s",
                (_vector(embedding), _vector(embedding), k))
            rows = await cur.fetchall()
        keys = ("source_id", "source_title", "source_url", "page", "content", "score",
                "review_status", "last_checked_at")
        return [{**dict(zip(keys, r)), "score": round(float(r[5]), 4)} for r in rows]

    async def knowledge_stats(self) -> dict:
        row = await self._fetchone(
            "select count(distinct c.source_id), count(*) from knowledge_chunks c "
            "join source_versions v on v.id = c.version_id and v.status = 'active'")
        return {"sources": int(row[0]), "chunks": int(row[1])}

    async def get_cached_answer(self, key: str, max_age_days: int) -> Optional[str]:
        row = await self._fetchone(
            "select answer from answer_cache where key = %s "
            "and created_at >= now() - make_interval(days => %s)", (key, max_age_days))
        return row[0] if row else None

    async def save_cached_answer(self, key: str, answer: str, source_ids: list[str]) -> None:
        await self._execute(
            "insert into answer_cache (key, answer, source_ids) values (%s, %s, %s) "
            "on conflict (key) do update set answer = excluded.answer, "
            "source_ids = excluded.source_ids, created_at = now()",
            (key, answer, list(source_ids)))

    async def delete_cached_answers(self, source_ids: list[str]) -> int:
        if not source_ids:
            return 0
        async with self.pool.connection() as conn:
            cur = await conn.execute("delete from answer_cache where source_ids && %s",
                                     (list(source_ids),))
            return cur.rowcount

    async def version_text(self, version_id: int) -> Optional[str]:
        row = await self._fetchone("select text from source_versions where id = %s",
                                   (version_id,))
        return row[0] if row else None

    async def set_review_status(self, source_id: str, status: str) -> None:
        await self._execute("update sources set review_status = %s where id = %s",
                            (status, source_id))

    async def add_source_change(self, source_id: str, kind: str, *,
                                old_version_id: Optional[int] = None,
                                new_version_id: Optional[int] = None,
                                new_url: Optional[str] = None, summary: Optional[str] = None,
                                affected_rule_ids: Optional[list[str]] = None) -> int:
        row = await self._fetchone(
            "insert into source_changes (source_id, kind, old_version_id, new_version_id, "
            "new_url, summary, affected_rule_ids) values (%s, %s, %s, %s, %s, %s, %s) "
            "returning id",
            (source_id, kind, old_version_id, new_version_id, new_url, summary,
             list(affected_rule_ids or [])))
        assert row is not None
        return int(row[0])

    _CHANGE_COLUMNS = ("id, source_id, kind, old_version_id, new_version_id, new_url, "
                       "summary, affected_rule_ids, users_notified_at, reviewed_by, "
                       "reviewed_at, created_at")

    async def list_source_changes(self, source_id: Optional[str] = None,
                                  open_only: bool = True) -> list[dict]:
        sql = f"select {self._CHANGE_COLUMNS} from source_changes where true"
        params: tuple[Any, ...] = ()
        if source_id:
            sql += " and source_id = %s"
            params += (source_id,)
        if open_only:
            sql += " and reviewed_at is null"
        async with self.pool.connection() as conn:
            cur = await conn.execute(sql + " order by id", params)
            rows = await cur.fetchall()
        keys = [k.strip() for k in self._CHANGE_COLUMNS.split(",")]
        return [{**dict(zip(keys, r)), "affected_rule_ids": list(r[7] or [])} for r in rows]

    async def mark_changes_reviewed(self, source_id: str, reviewed_by: str) -> int:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "update source_changes set reviewed_by = %s, reviewed_at = now() "
                "where source_id = %s and reviewed_at is null", (reviewed_by, source_id))
            return cur.rowcount

    async def add_document(self, user_id: str, kind: str, title: str, url: str) -> str:
        row = await self._fetchone(
            "insert into documents (user_id, kind, title, url) values (%s, %s, %s, %s) "
            "returning id", (user_id, kind, title, url))
        assert row is not None
        return str(row[0])

    async def list_documents(self, user_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "select id, kind, title, url, created_at from documents where user_id = %s "
                "order by created_at desc", (user_id,))
            rows = await cur.fetchall()
        return [{"id": str(r[0]), "kind": r[1], "title": r[2], "url": r[3],
                 "created_at": r[4]} for r in rows]


def create_store(database_url: str, knowledge_file: Optional[Path] = None) -> Store:
    """Postgres if DATABASE_URL is set, else the in-memory store (whose knowledge base
    is kept in `knowledge_file`, if given)."""
    return PostgresStore(database_url) if database_url else MemoryStore(knowledge_file)
