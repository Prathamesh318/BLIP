from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol

from app.domain.models import (
    CategoryBudget,
    GroupEntry,
    GroupEntrySplit,
    GroupMember,
    GroupSettlement,
    GroupTrip,
    HabitGoal,
    LogEntry,
    PendingMediaLog,
    RecurringRule,
    SummaryDelivery,
    UserAlias,
    UserProfile,
    UserUpiProfile,
)

_UNSET: Any = object()


class TrackerRepository(Protocol):
    async def upsert_user(
        self,
        telegram_user_id: int,
        chat_id: int,
        username: str | None = None,
        first_name: str | None = None,
        default_timezone: str = "Asia/Kolkata",
        default_currency: str = "INR",
    ) -> UserProfile: ...

    async def get_user_by_telegram_id(
        self, telegram_user_id: int
    ) -> UserProfile | None: ...

    async def get_user_by_id(self, user_id: int) -> UserProfile | None: ...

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
    ) -> UserProfile: ...

    async def list_summary_enabled_users(self) -> list[UserProfile]: ...

    async def list_nudge_enabled_users(self) -> list[UserProfile]: ...

    async def mark_user_nudged(self, user_id: int, nudge_date: date) -> None: ...

    async def delete_user_account(self, user_id: int) -> bool: ...

    async def create_entries(self, entries: list[LogEntry]) -> list[LogEntry]: ...

    async def list_entries_between(
        self,
        user_id: int,
        start_utc: datetime,
        end_utc: datetime,
    ) -> list[LogEntry]: ...

    async def list_all_entries_for_user(self, user_id: int) -> list[LogEntry]: ...

    async def delete_last_entry(self, user_id: int) -> LogEntry | None: ...

    async def delete_entry_by_id(
        self, user_id: int, entry_id: int
    ) -> LogEntry | None: ...

    async def update_entry(
        self,
        user_id: int,
        entry_id: int,
        *,
        item: str | None = None,
        category: str | None = None,
        amount: Decimal | None | Any = _UNSET,
        value: float | None | Any = _UNSET,
    ) -> LogEntry | None: ...

    async def has_summary_delivery(self, user_id: int, week_start: date) -> bool: ...

    async def record_summary_delivery(
        self, user_id: int, week_start: date
    ) -> SummaryDelivery: ...

    async def upsert_habit_goal(
        self,
        user_id: int,
        item: str,
        target_value: float,
        period: str,
        unit: str | None = None,
    ) -> HabitGoal: ...

    async def list_habit_goals(self, user_id: int) -> list[HabitGoal]: ...

    async def delete_habit_goal(self, user_id: int, item: str) -> bool: ...

    async def create_recurring_rule(self, rule: RecurringRule) -> RecurringRule: ...

    async def list_recurring_rules(
        self, user_id: int | None = None, active_only: bool = True
    ) -> list[RecurringRule]: ...

    async def delete_recurring_rule(
        self, user_id: int, rule_id: int
    ) -> RecurringRule | None: ...

    async def mark_recurring_rule_run(self, rule_id: int, run_date: date) -> None: ...

    async def upsert_user_alias(
        self, user_id: int, alias_key: str, category: str
    ) -> UserAlias: ...

    async def list_user_aliases(self, user_id: int) -> list[UserAlias]: ...

    async def delete_user_alias(self, user_id: int, alias_key: str) -> bool: ...

    async def upsert_group_member(
        self, group_chat_id: int, telegram_user_id: int, display_name: str
    ) -> GroupMember: ...

    async def list_group_members(self, group_chat_id: int) -> list[GroupMember]: ...

    async def list_group_ids_for_user(self, telegram_user_id: int) -> list[int]: ...

    async def create_group_entries(
        self, entries: list[GroupEntry]
    ) -> list[GroupEntry]: ...

    async def list_group_entries(
        self,
        group_chat_id: int,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
    ) -> list[GroupEntry]: ...

    async def delete_group_entry_by_id(
        self,
        group_chat_id: int,
        entry_id: int,
        actor_tg_id: int | None = None,
    ) -> GroupEntry | None: ...

    async def delete_last_group_entry(
        self, group_chat_id: int, actor_tg_id: int
    ) -> GroupEntry | None: ...

    async def clear_group_entries(self, group_chat_id: int) -> int: ...

    # Tags
    async def add_entry_tags(self, user_id: int, entry_id: int, tags: list[str]) -> None: ...

    async def list_tags_for_entries(self, entry_ids: list[int]) -> dict[int, list[str]]: ...

    async def list_entry_ids_by_tag(self, user_id: int, tag: str) -> list[int]: ...

    async def list_user_tags(self, user_id: int) -> list[tuple[str, int]]: ...

    # Category budgets
    async def upsert_category_budget(
        self, user_id: int, category: str, limit_amount: Decimal, period: str = "month"
    ) -> CategoryBudget: ...

    async def list_category_budgets(self, user_id: int) -> list[CategoryBudget]: ...

    async def delete_category_budget(self, user_id: int, category: str) -> bool: ...

    # Pending media OCR/voice proposals
    async def save_pending_media_log(self, pending: PendingMediaLog) -> PendingMediaLog: ...

    async def get_pending_media_log(
        self, user_id: int, token: str
    ) -> PendingMediaLog | None: ...

    async def delete_pending_media_log(self, user_id: int, token: str) -> bool: ...

    # UPI profiles & group settlements
    async def upsert_upi_profile(
        self, telegram_user_id: int, upi_id: str, display_name: str
    ) -> UserUpiProfile: ...

    async def get_upi_profiles(
        self, telegram_user_ids: list[int]
    ) -> dict[int, UserUpiProfile]: ...

    async def create_group_settlement(
        self, settlement: GroupSettlement
    ) -> GroupSettlement: ...

    async def list_group_settlements(
        self, group_chat_id: int
    ) -> list[GroupSettlement]: ...

    # Selective / unequal group splits
    async def save_group_entry_splits(
        self, splits: list[GroupEntrySplit]
    ) -> None: ...

    async def list_group_entry_splits(
        self, entry_ids: list[int]
    ) -> dict[int, list[GroupEntrySplit]]: ...

    # Group trips & archiving
    async def get_or_create_active_trip(
        self, group_chat_id: int, default_name: str = "Current"
    ) -> GroupTrip: ...

    async def archive_and_start_trip(
        self, group_chat_id: int, new_name: str
    ) -> GroupTrip: ...

    async def list_group_trips(self, group_chat_id: int) -> list[GroupTrip]: ...

    async def assign_entries_to_trip(self, trip_id: int, entry_ids: list[int]) -> None: ...

    async def list_entry_ids_for_trip(self, trip_id: int) -> list[int]: ...

    # Group Sunday summary idempotency
    async def list_all_group_chat_ids(self) -> list[int]: ...

    async def has_group_summary_delivery(
        self, group_chat_id: int, week_start: date
    ) -> bool: ...

    async def record_group_summary_delivery(
        self, group_chat_id: int, week_start: date
    ) -> None: ...

    async def get_public_stats(self) -> dict[str, int]: ...

    async def ping(self) -> bool: ...
