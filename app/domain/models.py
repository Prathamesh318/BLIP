from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

EntryKind = Literal["expense", "habit"]
ParserSource = Literal["rule", "llm"]


@dataclass(slots=True)
class UserProfile:
    telegram_user_id: int
    chat_id: int
    id: int | None = None
    username: str | None = None
    first_name: str | None = None
    timezone: str = "Asia/Kolkata"
    currency: str = "INR"
    weekly_budget: Decimal | None = None
    summary_enabled: bool = True
    summary_hour_local: int = 20
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(slots=True)
class ParsedEntry:
    kind: EntryKind
    item: str
    category: str
    amount: Decimal | None = None
    currency: str | None = None
    value: float | None = None
    unit: str | None = None
    note: str | None = None
    parser_source: ParserSource = "rule"
    confidence: float = 1.0


@dataclass(slots=True)
class LogEntry:
    user_id: int
    kind: EntryKind
    raw_text: str
    item: str
    category: str
    amount: Decimal | None = None
    currency: str = "INR"
    value: float | None = None
    unit: str | None = None
    parser_source: ParserSource = "rule"
    confidence: float = 1.0
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    id: int | None = None


@dataclass(slots=True)
class SummaryDelivery:
    user_id: int
    week_start: date
    sent_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    id: int | None = None


@dataclass(slots=True)
class CategorySpend:
    category: str
    total: Decimal
    count: int
    share_pct: float


@dataclass(slots=True)
class HabitConsistency:
    item: str
    category: str
    days_active: int
    total_days: int
    day_mask: list[bool]
    total_value: float
    unit: str | None
    entries_count: int
    prev_days_active: int = 0


@dataclass(slots=True)
class WeeklySummary:
    week_start: date
    week_end: date
    currency: str
    timezone: str
    total_spent: Decimal
    prev_week_spent: Decimal
    weekly_budget: Decimal | None
    expense_count: int
    spending_days: int
    categories: list[CategorySpend]
    top_expense: LogEntry | None
    habits: list[HabitConsistency]
