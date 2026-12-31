from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol

from app.domain.models import LogEntry, SummaryDelivery, UserProfile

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

    async def update_user_settings(
        self,
        user_id: int,
        *,
        timezone: str | None = None,
        currency: str | None = None,
        weekly_budget: Decimal | None | Any = _UNSET,
        summary_enabled: bool | None = None,
    ) -> UserProfile: ...

    async def list_summary_enabled_users(self) -> list[UserProfile]: ...

    async def create_entries(self, entries: list[LogEntry]) -> list[LogEntry]: ...

    async def list_entries_between(
        self,
        user_id: int,
        start_utc: datetime,
        end_utc: datetime,
    ) -> list[LogEntry]: ...

    async def delete_last_entry(self, user_id: int) -> LogEntry | None: ...

    async def delete_entry_by_id(
        self, user_id: int, entry_id: int
    ) -> LogEntry | None: ...

    async def has_summary_delivery(self, user_id: int, week_start: date) -> bool: ...

    async def record_summary_delivery(
        self, user_id: int, week_start: date
    ) -> SummaryDelivery: ...

    async def get_public_stats(self) -> dict[str, int]: ...

    async def ping(self) -> bool: ...
