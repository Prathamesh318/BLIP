from __future__ import annotations

import asyncio
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from app.db.repository_protocol import _UNSET
from app.domain.models import (
    GroupEntry,
    GroupMember,
    HabitGoal,
    LogEntry,
    RecurringRule,
    SummaryDelivery,
    UserAlias,
    UserProfile,
)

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
    nudge_enabled INTEGER NOT NULL DEFAULT 1,
    nudge_hour_local INTEGER NOT NULL DEFAULT 21,
    last_nudge_date TEXT,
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

CREATE TABLE IF NOT EXISTS habit_goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item TEXT NOT NULL,
    target_value REAL NOT NULL,
    period TEXT NOT NULL,
    unit TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, item)
);

CREATE TABLE IF NOT EXISTS recurring_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    item TEXT NOT NULL,
    category TEXT NOT NULL,
    cadence TEXT NOT NULL,
    amount TEXT,
    currency TEXT NOT NULL DEFAULT 'INR',
    value REAL,
    unit TEXT,
    day_of_month INTEGER,
    day_of_week INTEGER,
    active INTEGER NOT NULL DEFAULT 1,
    last_run_date TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    alias_key TEXT NOT NULL,
    category TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, alias_key)
);

CREATE TABLE IF NOT EXISTS group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_chat_id INTEGER NOT NULL,
    telegram_user_id INTEGER NOT NULL,
    display_name TEXT NOT NULL,
    joined_at TEXT NOT NULL,
    UNIQUE(group_chat_id, telegram_user_id)
);

CREATE TABLE IF NOT EXISTS group_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_chat_id INTEGER NOT NULL,
    group_title TEXT,
    paid_by_tg_id INTEGER NOT NULL,
    paid_by_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    item TEXT NOT NULL,
    category TEXT NOT NULL,
    amount TEXT,
    currency TEXT NOT NULL DEFAULT 'INR',
    value REAL,
    unit TEXT,
    occurred_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_group_entries_chat_occurred
    ON group_entries(group_chat_id, occurred_at);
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
        nudge_enabled=bool(row["nudge_enabled"]),
        nudge_hour_local=row["nudge_hour_local"],
        last_nudge_date=date.fromisoformat(row["last_nudge_date"]) if row["last_nudge_date"] else None,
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


def _row_to_goal(row: sqlite3.Row) -> HabitGoal:
    return HabitGoal(
        id=row["id"],
        user_id=row["user_id"],
        item=row["item"],
        target_value=row["target_value"],
        period=row["period"],
        unit=row["unit"],
        created_at=_iso_to_dt(row["created_at"]),
    )


def _row_to_recurring(row: sqlite3.Row) -> RecurringRule:
    return RecurringRule(
        id=row["id"],
        user_id=row["user_id"],
        kind=row["kind"],
        item=row["item"],
        category=row["category"],
        cadence=row["cadence"],
        amount=Decimal(row["amount"]) if row["amount"] is not None else None,
        currency=row["currency"],
        value=row["value"],
        unit=row["unit"],
        day_of_month=row["day_of_month"],
        day_of_week=row["day_of_week"],
        active=bool(row["active"]),
        last_run_date=date.fromisoformat(row["last_run_date"]) if row["last_run_date"] else None,
        created_at=_iso_to_dt(row["created_at"]),
    )


def _row_to_alias(row: sqlite3.Row) -> UserAlias:
    return UserAlias(
        id=row["id"],
        user_id=row["user_id"],
        alias_key=row["alias_key"],
        category=row["category"],
        created_at=_iso_to_dt(row["created_at"]),
    )


def _row_to_group_member(row: sqlite3.Row) -> GroupMember:
    return GroupMember(
        id=row["id"],
        group_chat_id=row["group_chat_id"],
        telegram_user_id=row["telegram_user_id"],
        display_name=row["display_name"],
        joined_at=_iso_to_dt(row["joined_at"]),
    )


def _row_to_group_entry(row: sqlite3.Row) -> GroupEntry:
    return GroupEntry(
        id=row["id"],
        group_chat_id=row["group_chat_id"],
        group_title=row["group_title"],
        paid_by_tg_id=row["paid_by_tg_id"],
        paid_by_name=row["paid_by_name"],
        kind=row["kind"],
        raw_text=row["raw_text"],
        item=row["item"],
        category=row["category"],
        amount=Decimal(row["amount"]) if row["amount"] is not None else None,
        currency=row["currency"],
        value=row["value"],
        unit=row["unit"],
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

    async def get_user_by_id(self, user_id: int) -> UserProfile | None:
        async with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE id = ?",
                (user_id,),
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
        nudge_enabled: bool | None = None,
        nudge_hour_local: int | None = None,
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
            if nudge_enabled is not None:
                updates.append("nudge_enabled = ?")
                params.append(1 if nudge_enabled else 0)
            if nudge_hour_local is not None:
                updates.append("nudge_hour_local = ?")
                params.append(nudge_hour_local)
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

    async def list_nudge_enabled_users(self) -> list[UserProfile]:
        async with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM users WHERE nudge_enabled = 1"
            ).fetchall()
            return [_row_to_user(r) for r in rows]

    async def mark_user_nudged(self, user_id: int, nudge_date: date) -> None:
        async with self._lock:
            self._conn.execute(
                "UPDATE users SET last_nudge_date = ? WHERE id = ?",
                (nudge_date.isoformat(), user_id),
            )
            self._conn.commit()

    async def delete_user_account(self, user_id: int) -> bool:
        async with self._lock:
            cur = self._conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            self._conn.commit()
            return cur.rowcount > 0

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

    async def list_all_entries_for_user(self, user_id: int) -> list[LogEntry]:
        async with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM log_entries
                WHERE user_id = ?
                ORDER BY occurred_at ASC, id ASC
                """,
                (user_id,),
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

    async def update_entry(
        self,
        user_id: int,
        entry_id: int,
        *,
        item: str | None = None,
        category: str | None = None,
        amount: Decimal | None | Any = _UNSET,
        value: float | None | Any = _UNSET,
    ) -> LogEntry | None:
        async with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM log_entries WHERE user_id = ? AND id = ?",
                (user_id, entry_id),
            ).fetchone()
            if existing is None:
                return None
            updates: list[str] = []
            params: list[Any] = []
            if item is not None:
                updates.append("item = ?")
                params.append(item.strip().lower()[:64])
            if category is not None:
                updates.append("category = ?")
                params.append(category.strip().lower()[:32])
            if amount is not _UNSET:
                updates.append("amount = ?")
                params.append(str(amount) if amount is not None else None)
            if value is not _UNSET:
                updates.append("value = ?")
                params.append(value)
            if updates:
                params.extend([user_id, entry_id])
                self._conn.execute(
                    f"UPDATE log_entries SET {', '.join(updates)} WHERE user_id = ? AND id = ?",
                    params,
                )
                self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM log_entries WHERE user_id = ? AND id = ?",
                (user_id, entry_id),
            ).fetchone()
            return _row_to_entry(row)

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

    async def upsert_habit_goal(
        self,
        user_id: int,
        item: str,
        target_value: float,
        period: str,
        unit: str | None = None,
    ) -> HabitGoal:
        async with self._lock:
            key = item.lower().strip()
            now = _dt_to_iso(datetime.now(timezone.utc))
            self._conn.execute(
                """
                INSERT INTO habit_goals (user_id, item, target_value, period, unit, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, item) DO UPDATE SET
                    target_value = excluded.target_value,
                    period = excluded.period,
                    unit = excluded.unit
                """,
                (user_id, key, target_value, period, unit, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM habit_goals WHERE user_id = ? AND item = ?",
                (user_id, key),
            ).fetchone()
            return _row_to_goal(row)

    async def list_habit_goals(self, user_id: int) -> list[HabitGoal]:
        async with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM habit_goals WHERE user_id = ? ORDER BY item ASC",
                (user_id,),
            ).fetchall()
            return [_row_to_goal(r) for r in rows]

    async def delete_habit_goal(self, user_id: int, item: str) -> bool:
        async with self._lock:
            cur = self._conn.execute(
                "DELETE FROM habit_goals WHERE user_id = ? AND item = ?",
                (user_id, item.lower().strip()),
            )
            self._conn.commit()
            return cur.rowcount > 0

    async def create_recurring_rule(self, rule: RecurringRule) -> RecurringRule:
        async with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO recurring_rules (
                    user_id, kind, item, category, cadence,
                    amount, currency, value, unit,
                    day_of_month, day_of_week, active, last_run_date, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule.user_id,
                    rule.kind,
                    rule.item,
                    rule.category,
                    rule.cadence,
                    str(rule.amount) if rule.amount is not None else None,
                    rule.currency,
                    rule.value,
                    rule.unit,
                    rule.day_of_month,
                    rule.day_of_week,
                    1 if rule.active else 0,
                    rule.last_run_date.isoformat() if rule.last_run_date else None,
                    _dt_to_iso(rule.created_at),
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM recurring_rules WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return _row_to_recurring(row)

    async def list_recurring_rules(
        self, user_id: int | None = None, active_only: bool = True
    ) -> list[RecurringRule]:
        async with self._lock:
            clauses: list[str] = []
            params: list[Any] = []
            if user_id is not None:
                clauses.append("user_id = ?")
                params.append(user_id)
            if active_only:
                clauses.append("active = 1")
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = self._conn.execute(
                f"SELECT * FROM recurring_rules {where} ORDER BY id ASC",
                params,
            ).fetchall()
            return [_row_to_recurring(r) for r in rows]

    async def delete_recurring_rule(
        self, user_id: int, rule_id: int
    ) -> RecurringRule | None:
        async with self._lock:
            row = self._conn.execute(
                "SELECT * FROM recurring_rules WHERE user_id = ? AND id = ?",
                (user_id, rule_id),
            ).fetchone()
            if row is None:
                return None
            model = _row_to_recurring(row)
            self._conn.execute("DELETE FROM recurring_rules WHERE id = ?", (rule_id,))
            self._conn.commit()
            return model

    async def mark_recurring_rule_run(self, rule_id: int, run_date: date) -> None:
        async with self._lock:
            self._conn.execute(
                "UPDATE recurring_rules SET last_run_date = ? WHERE id = ?",
                (run_date.isoformat(), rule_id),
            )
            self._conn.commit()

    async def upsert_user_alias(
        self, user_id: int, alias_key: str, category: str
    ) -> UserAlias:
        async with self._lock:
            key = alias_key.lower().strip()
            cat = category.lower().strip()
            now = _dt_to_iso(datetime.now(timezone.utc))
            self._conn.execute(
                """
                INSERT INTO user_aliases (user_id, alias_key, category, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, alias_key) DO UPDATE SET category = excluded.category
                """,
                (user_id, key, cat, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM user_aliases WHERE user_id = ? AND alias_key = ?",
                (user_id, key),
            ).fetchone()
            return _row_to_alias(row)

    async def list_user_aliases(self, user_id: int) -> list[UserAlias]:
        async with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM user_aliases WHERE user_id = ? ORDER BY alias_key ASC",
                (user_id,),
            ).fetchall()
            return [_row_to_alias(r) for r in rows]

    async def delete_user_alias(self, user_id: int, alias_key: str) -> bool:
        async with self._lock:
            cur = self._conn.execute(
                "DELETE FROM user_aliases WHERE user_id = ? AND alias_key = ?",
                (user_id, alias_key.lower().strip()),
            )
            self._conn.commit()
            return cur.rowcount > 0

    async def upsert_group_member(
        self, group_chat_id: int, telegram_user_id: int, display_name: str
    ) -> GroupMember:
        async with self._lock:
            name = (display_name or "Member").strip()[:128]
            now = _dt_to_iso(datetime.now(timezone.utc))
            self._conn.execute(
                """
                INSERT INTO group_members (group_chat_id, telegram_user_id, display_name, joined_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(group_chat_id, telegram_user_id) DO UPDATE SET
                    display_name = excluded.display_name
                """,
                (group_chat_id, telegram_user_id, name, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM group_members WHERE group_chat_id = ? AND telegram_user_id = ?",
                (group_chat_id, telegram_user_id),
            ).fetchone()
            return _row_to_group_member(row)

    async def list_group_members(self, group_chat_id: int) -> list[GroupMember]:
        async with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM group_members WHERE group_chat_id = ? ORDER BY joined_at ASC, id ASC",
                (group_chat_id,),
            ).fetchall()
            return [_row_to_group_member(r) for r in rows]

    async def list_group_ids_for_user(self, telegram_user_id: int) -> list[int]:
        async with self._lock:
            rows = self._conn.execute(
                """
                SELECT group_chat_id FROM group_members
                WHERE telegram_user_id = ?
                ORDER BY joined_at DESC, id DESC
                """,
                (telegram_user_id,),
            ).fetchall()
            seen: set[int] = set()
            ids: list[int] = []
            for r in rows:
                val = int(r["group_chat_id"])
                if val not in seen:
                    seen.add(val)
                    ids.append(val)
            return ids

    async def create_group_entries(
        self, entries: list[GroupEntry]
    ) -> list[GroupEntry]:
        if not entries:
            return []
        async with self._lock:
            created: list[GroupEntry] = []
            for e in entries:
                cur = self._conn.execute(
                    """
                    INSERT INTO group_entries (
                        group_chat_id, group_title, paid_by_tg_id, paid_by_name,
                        kind, raw_text, item, category, amount, currency,
                        value, unit, occurred_at, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        e.group_chat_id,
                        e.group_title,
                        e.paid_by_tg_id,
                        e.paid_by_name,
                        e.kind,
                        e.raw_text,
                        e.item,
                        e.category,
                        str(e.amount) if e.amount is not None else None,
                        e.currency,
                        e.value,
                        e.unit,
                        _dt_to_iso(e.occurred_at),
                        _dt_to_iso(e.created_at),
                    ),
                )
                row = self._conn.execute(
                    "SELECT * FROM group_entries WHERE id = ?", (cur.lastrowid,)
                ).fetchone()
                created.append(_row_to_group_entry(row))
            self._conn.commit()
            return created

    async def list_group_entries(
        self,
        group_chat_id: int,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
    ) -> list[GroupEntry]:
        async with self._lock:
            clauses = ["group_chat_id = ?"]
            params: list[Any] = [group_chat_id]
            if start_utc is not None:
                clauses.append("occurred_at >= ?")
                params.append(_dt_to_iso(start_utc))
            if end_utc is not None:
                clauses.append("occurred_at < ?")
                params.append(_dt_to_iso(end_utc))
            rows = self._conn.execute(
                f"SELECT * FROM group_entries WHERE {' AND '.join(clauses)} ORDER BY occurred_at ASC, id ASC",
                params,
            ).fetchall()
            return [_row_to_group_entry(r) for r in rows]

    async def delete_group_entry_by_id(
        self,
        group_chat_id: int,
        entry_id: int,
        actor_tg_id: int | None = None,
    ) -> GroupEntry | None:
        async with self._lock:
            if actor_tg_id is not None:
                row = self._conn.execute(
                    "SELECT * FROM group_entries WHERE group_chat_id = ? AND id = ? AND paid_by_tg_id = ?",
                    (group_chat_id, entry_id, actor_tg_id),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM group_entries WHERE group_chat_id = ? AND id = ?",
                    (group_chat_id, entry_id),
                ).fetchone()
            if row is None:
                return None
            model = _row_to_group_entry(row)
            self._conn.execute("DELETE FROM group_entries WHERE id = ?", (entry_id,))
            self._conn.commit()
            return model

    async def delete_last_group_entry(
        self, group_chat_id: int, actor_tg_id: int
    ) -> GroupEntry | None:
        async with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM group_entries
                WHERE group_chat_id = ? AND paid_by_tg_id = ?
                ORDER BY id DESC LIMIT 1
                """,
                (group_chat_id, actor_tg_id),
            ).fetchone()
            if row is None:
                return None
            model = _row_to_group_entry(row)
            self._conn.execute("DELETE FROM group_entries WHERE id = ?", (row["id"],))
            self._conn.commit()
            return model

    async def clear_group_entries(self, group_chat_id: int) -> int:
        async with self._lock:
            cur = self._conn.execute(
                "DELETE FROM group_entries WHERE group_chat_id = ?",
                (group_chat_id,),
            )
            self._conn.commit()
            return cur.rowcount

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
