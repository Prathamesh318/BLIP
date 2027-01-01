from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

EntryKind = Literal["expense", "habit", "income"]
ParserSource = Literal["rule", "llm", "ocr", "voice"]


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
    nudge_enabled: bool = True
    nudge_hour_local: int = 21
    last_nudge_date: date | None = None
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
    goal_status: str | None = None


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
    total_income: Decimal = Decimal("0")
    coach_tip: str | None = None


@dataclass(slots=True)
class HabitGoal:
    user_id: int
    item: str
    target_value: float
    period: Literal["day", "week"]  # "week" = X days/wk, "day" = X units/day
    unit: str | None = None
    id: int | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(slots=True)
class RecurringRule:
    user_id: int
    kind: EntryKind
    item: str
    category: str
    cadence: Literal["daily", "weekly", "monthly"]
    amount: Decimal | None = None
    currency: str = "INR"
    value: float | None = None
    unit: str | None = None
    day_of_month: int | None = None
    day_of_week: int | None = None
    active: bool = True
    last_run_date: date | None = None
    id: int | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(slots=True)
class UserAlias:
    user_id: int
    alias_key: str
    category: str
    id: int | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(slots=True)
class MonthlyHabitStat:
    item: str
    category: str
    days_active: int
    days_in_month: int
    total_value: float
    unit: str | None
    entries_count: int
    goal_status: str | None = None


@dataclass(slots=True)
class MonthlySummary:
    year: int
    month: int
    days_in_month: int
    currency: str
    timezone: str
    total_spent: Decimal
    prev_month_spent: Decimal
    expense_count: int
    spending_days: int
    categories: list[CategorySpend]
    top_expense: LogEntry | None
    habits: list[MonthlyHabitStat]
    total_income: Decimal = Decimal("0")
    coach_tip: str | None = None


@dataclass(slots=True)
class GroupMember:
    group_chat_id: int
    telegram_user_id: int
    display_name: str
    id: int | None = None
    joined_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(slots=True)
class GroupEntry:
    group_chat_id: int
    paid_by_tg_id: int
    paid_by_name: str
    kind: EntryKind
    raw_text: str
    item: str
    category: str
    group_title: str | None = None
    amount: Decimal | None = None
    currency: str = "INR"
    value: float | None = None
    unit: str | None = None
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    id: int | None = None


@dataclass(slots=True)
class CategoryBudget:
    user_id: int
    category: str
    limit_amount: Decimal
    period: Literal["week", "month"] = "month"
    id: int | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(slots=True)
class PendingMediaLog:
    user_id: int
    token: str
    kind: EntryKind
    item: str
    category: str
    raw_text: str
    amount: Decimal | None = None
    currency: str = "INR"
    value: float | None = None
    unit: str | None = None
    date_label: str | None = None
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    id: int | None = None


@dataclass(slots=True)
class UserUpiProfile:
    telegram_user_id: int
    upi_id: str
    display_name: str
    id: int | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(slots=True)
class GroupSettlement:
    group_chat_id: int
    from_tg_id: int
    from_name: str
    to_tg_id: int
    to_name: str
    amount: Decimal
    currency: str = "INR"
    created_by_tg_id: int | None = None
    settled_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    id: int | None = None


@dataclass(slots=True)
class GroupEntrySplit:
    group_entry_id: int
    member_tg_id: int
    member_name: str
    share_amount: Decimal
    id: int | None = None


@dataclass(slots=True)
class GroupTrip:
    group_chat_id: int
    name: str
    is_active: bool = True
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    ended_at: datetime | None = None
    id: int | None = None
