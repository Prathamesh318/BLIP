from __future__ import annotations

import asyncio
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from app.db.repository_protocol import _UNSET
from app.domain.models import LogEntry, SummaryDelivery, UserProfile

_SQLITE_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_user_id INTEGER UNIQUE NOT NULL,
    chat_id INTEGER NOT NULL,
    username TEXT,
    first_name TEXT,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    currency TEXT NOT NULL DEFAULT 'INR',
    weekly_budget TEXT,
    summary_enabled INTEGER NOT NULL DEFAULT 1,
    summary_hour_local INTEGER NOT NULL DEFAULT 20,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS log_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    item TEXT NOT NULL,
    category TEXT NOT NULL,
    amount TEXT,
    currency TEXT NOT NULL DEFAULT 'INR',
    value REAL,
    unit TEXT,
    parser_source TEXT NOT NULL DEFAULT 'rule',
    confidence REAL NOT NULL DEFAULT 1.0,
    occurred_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_log_entries_user_occurred
    ON log_entries(user_id, occurred_at);

CREATE TABLE IF NOT EXISTS summary_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    week_start TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    UNIQUE(user_id, week_start)
);
"""


def _dt_to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _iso_to_dt(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _row_to_user(row: sqlite3.Row) -> UserProfile:
    return UserProfile(
        id=row["id"],
        telegram_user_id=row["telegram_user_id"],
        chat_id=row["chat_id"],
        username=row["username"],
        first_name=row["first_name"],
        timezone=row["timezone"],
        currency=row["currency"],
        weekly_budget=Decimal(row["weekly_budget"]) if row["weekly_budget"] is not None else None,
        summary_enabled=bool(row["summary_enabled"]),
        summary_hour_local=row["summary_hour_local"],
        created_at=_iso_to_dt(row["created_at"]),
    )


def _row_to_entry(row: sqlite3.Row) -> LogEntry:
    return LogEntry(
        id=row["id"],
        user_id=row["user_id"],
        kind=row["kind"],
        raw_text=row["raw_text"],
        item=row["item"],
        category=row["category"],
        amount=Decimal(row["amount"]) if row["amount"] is not None else None,
        currency=row["currency"],
        value=row["value"],
        unit=row["unit"],
        parser_source=row["parser_source"],
        confidence=row["confidence"],
        occurred_at=_iso_to_dt(row["occurred_at"]),
        created_at=_iso_to_dt(row["created_at"]),
    )


class SQLiteRepository:
    """Zero-dependency SQLite repository implementing TrackerRepository (for tests & local dev)."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = asyncio.Lock()
        self._conn.executescript(_SQLITE_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    async def upsert_user(
        self,
        telegram_user_id: int,
        chat_id: int,
        username: str | None = None,
        first_name: str | None = None,
        default_timezone: str = "Asia/Kolkata",
        default_currency: str = "INR",
    ) -> UserProfile:
        async with self._lock:
            now = _dt_to_iso(datetime.now(timezone.utc))
            self._conn.execute(
                """
                INSERT INTO users (
                    telegram_user_id, chat_id, username, first_name,
                    timezone, currency, summary_enabled, summary_hour_local, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 1, 20, ?)
                ON CONFLICT(telegram_user_id) DO UPDATE SET
                    chat_id = excluded.chat_id,
                    username = excluded.username,
                    first_name = excluded.first_name
                """,
                (
                    telegram_user_id,
                    chat_id,
                    username,
                    first_name,
                    default_timezone,
                    default_currency,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM users WHERE telegram_user_id = ?",
                (telegram_user_id,),
            ).fetchone()
            return _row_to_user(row)

    async def get_user_by_telegram_id(
        self, telegram_user_id: int
    ) -> UserProfile | None:
        async with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE telegram_user_id = ?",
                (telegram_user_id,),
            ).fetchone()
            return _row_to_user(row) if row else None

    async def update_user_settings(
        self,
        user_id: int,
        *,
        timezone: str | None = None,
        currency: str | None = None,
        weekly_budget: Decimal | None | Any = _UNSET,
        summary_enabled: bool | None = None,
    ) -> UserProfile:
        async with self._lock:
            updates: list[str] = []
            params: list[Any] = []
            if timezone is not None:
                updates.append("timezone = ?")
                params.append(timezone)
            if currency is not None:
                updates.append("currency = ?")
                params.append(currency)
            if weekly_budget is not _UNSET:
                updates.append("weekly_budget = ?")
                params.append(str(weekly_budget) if weekly_budget is not None else None)
            if summary_enabled is not None:
                updates.append("summary_enabled = ?")
                params.append(1 if summary_enabled else 0)
            if updates:
                params.append(user_id)
                self._conn.execute(
                    f"UPDATE users SET {', '.join(updates)} WHERE id = ?",
                    params,
                )
                self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            return _row_to_user(row)

    async def list_summary_enabled_users(self) -> list[UserProfile]:
        async with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM users WHERE summary_enabled = 1"
            ).fetchall()
            return [_row_to_user(r) for r in rows]

    async def create_entries(self, entries: list[LogEntry]) -> list[LogEntry]:
        if not entries:
            return []
        async with self._lock:
            created: list[LogEntry] = []
            for entry in entries:
                cur = self._conn.execute(
                    """
                    INSERT INTO log_entries (
                        user_id, kind, raw_text, item, category,
                        amount, currency, value, unit,
                        parser_source, confidence, occurred_at, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.user_id,
                        entry.kind,
                        entry.raw_text,
                        entry.item,
                        entry.category,
                        str(entry.amount) if entry.amount is not None else None,
                        entry.currency,
                        entry.value,
                        entry.unit,
                        entry.parser_source,
                        entry.confidence,
                        _dt_to_iso(entry.occurred_at),
                        _dt_to_iso(entry.created_at),
                    ),
                )
                row = self._conn.execute(
                    "SELECT * FROM log_entries WHERE id = ?", (cur.lastrowid,)
                ).fetchone()
                created.append(_row_to_entry(row))
            self._conn.commit()
            return created

    async def list_entries_between(
        self,
        user_id: int,
        start_utc: datetime,
        end_utc: datetime,
    ) -> list[LogEntry]:
        async with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM log_entries
                WHERE user_id = ? AND occurred_at >= ? AND occurred_at < ?
                ORDER BY occurred_at ASC, id ASC
                """,
                (user_id, _dt_to_iso(start_utc), _dt_to_iso(end_utc)),
            ).fetchall()
            return [_row_to_entry(r) for r in rows]

    async def delete_last_entry(self, user_id: int) -> LogEntry | None:
        async with self._lock:
            row = self._conn.execute(
                "SELECT * FROM log_entries WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if row is None:
                return None
            entry = _row_to_entry(row)
            self._conn.execute("DELETE FROM log_entries WHERE id = ?", (row["id"],))
            self._conn.commit()
            return entry

    async def delete_entry_by_id(
        self, user_id: int, entry_id: int
    ) -> LogEntry | None:
        async with self._lock:
            row = self._conn.execute(
                "SELECT * FROM log_entries WHERE user_id = ? AND id = ?",
                (user_id, entry_id),
            ).fetchone()
            if row is None:
                return None
            entry = _row_to_entry(row)
            self._conn.execute("DELETE FROM log_entries WHERE id = ?", (entry_id,))
            self._conn.commit()
            return entry

    async def has_summary_delivery(self, user_id: int, week_start: date) -> bool:
        async with self._lock:
            row = self._conn.execute(
                "SELECT id FROM summary_deliveries WHERE user_id = ? AND week_start = ?",
                (user_id, week_start.isoformat()),
            ).fetchone()
            return row is not None

    async def record_summary_delivery(
        self, user_id: int, week_start: date
    ) -> SummaryDelivery:
        async with self._lock:
            now = _dt_to_iso(datetime.now(timezone.utc))
            self._conn.execute(
                """
                INSERT OR IGNORE INTO summary_deliveries (user_id, week_start, sent_at)
                VALUES (?, ?, ?)
                """,
                (user_id, week_start.isoformat(), now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM summary_deliveries WHERE user_id = ? AND week_start = ?",
                (user_id, week_start.isoformat()),
            ).fetchone()
            return SummaryDelivery(
                id=row["id"],
                user_id=row["user_id"],
                week_start=date.fromisoformat(row["week_start"]),
                sent_at=_iso_to_dt(row["sent_at"]),
            )

    async def get_public_stats(self) -> dict[str, int]:
        async with self._lock:
            users_count = self._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            entries_count = self._conn.execute("SELECT COUNT(*) FROM log_entries").fetchone()[0]
            return {
                "users": int(users_count),
                "entries": int(entries_count),
            }

    async def ping(self) -> bool:
        async with self._lock:
            self._conn.execute("SELECT 1").fetchone()
            return True
