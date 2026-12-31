from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import desc, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.db.models import Base, LogEntryRow, SummaryDeliveryRow, UserRow
from app.db.repository_protocol import _UNSET
from app.domain.models import LogEntry, SummaryDelivery, UserProfile


def _row_to_user(row: UserRow) -> UserProfile:
    return UserProfile(
        id=row.id,
        telegram_user_id=row.telegram_user_id,
        chat_id=row.chat_id,
        username=row.username,
        first_name=row.first_name,
        timezone=row.timezone,
        currency=row.currency,
        weekly_budget=row.weekly_budget,
        summary_enabled=row.summary_enabled,
        summary_hour_local=row.summary_hour_local,
        created_at=row.created_at,
    )


def _row_to_entry(row: LogEntryRow) -> LogEntry:
    return LogEntry(
        id=row.id,
        user_id=row.user_id,
        kind=row.kind,  # type: ignore[arg-type]
        raw_text=row.raw_text,
        item=row.item,
        category=row.category,
        amount=row.amount,
        currency=row.currency,
        value=row.value,
        unit=row.unit,
        parser_source=row.parser_source,  # type: ignore[arg-type]
        confidence=row.confidence,
        occurred_at=row.occurred_at,
        created_at=row.created_at,
    )


def create_engine_and_sessionmaker(
    database_url: str,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, session_factory


async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


class PostgresRepository:
    """Async PostgreSQL repository backed by SQLAlchemy 2.0 + asyncpg."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def upsert_user(
        self,
        telegram_user_id: int,
        chat_id: int,
        username: str | None = None,
        first_name: str | None = None,
        default_timezone: str = "Asia/Kolkata",
        default_currency: str = "INR",
    ) -> UserProfile:
        async with self._session_factory() as session:
            stmt = (
                pg_insert(UserRow)
                .values(
                    telegram_user_id=telegram_user_id,
                    chat_id=chat_id,
                    username=username,
                    first_name=first_name,
                    timezone=default_timezone,
                    currency=default_currency,
                    summary_enabled=True,
                    summary_hour_local=20,
                    created_at=datetime.now(timezone.utc),
                )
                .on_conflict_do_update(
                    index_elements=[UserRow.telegram_user_id],
                    set_={
                        "chat_id": chat_id,
                        "username": username,
                        "first_name": first_name,
                    },
                )
                .returning(UserRow)
            )
            result = await session.execute(stmt)
            row = result.scalar_one()
            await session.commit()
            return _row_to_user(row)

    async def get_user_by_telegram_id(
        self, telegram_user_id: int
    ) -> UserProfile | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserRow).where(UserRow.telegram_user_id == telegram_user_id)
            )
            row = result.scalar_one_or_none()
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
        async with self._session_factory() as session:
            result = await session.execute(select(UserRow).where(UserRow.id == user_id))
            row = result.scalar_one()
            if timezone is not None:
                row.timezone = timezone
            if currency is not None:
                row.currency = currency
            if weekly_budget is not _UNSET:
                row.weekly_budget = weekly_budget
            if summary_enabled is not None:
                row.summary_enabled = summary_enabled
            await session.commit()
            await session.refresh(row)
            return _row_to_user(row)

    async def list_summary_enabled_users(self) -> list[UserProfile]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserRow).where(UserRow.summary_enabled.is_(True))
            )
            return [_row_to_user(r) for r in result.scalars().all()]

    async def create_entries(self, entries: list[LogEntry]) -> list[LogEntry]:
        if not entries:
            return []
        async with self._session_factory() as session:
            rows = [
                LogEntryRow(
                    user_id=entry.user_id,
                    kind=entry.kind,
                    raw_text=entry.raw_text,
                    item=entry.item,
                    category=entry.category,
                    amount=entry.amount,
                    currency=entry.currency,
                    value=entry.value,
                    unit=entry.unit,
                    parser_source=entry.parser_source,
                    confidence=entry.confidence,
                    occurred_at=entry.occurred_at,
                    created_at=entry.created_at,
                )
                for entry in entries
            ]
            session.add_all(rows)
            await session.commit()
            for r in rows:
                await session.refresh(r)
            return [_row_to_entry(r) for r in rows]

    async def list_entries_between(
        self,
        user_id: int,
        start_utc: datetime,
        end_utc: datetime,
    ) -> list[LogEntry]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(LogEntryRow)
                .where(
                    LogEntryRow.user_id == user_id,
                    LogEntryRow.occurred_at >= start_utc,
                    LogEntryRow.occurred_at < end_utc,
                )
                .order_by(LogEntryRow.occurred_at.asc(), LogEntryRow.id.asc())
            )
            return [_row_to_entry(r) for r in result.scalars().all()]

    async def delete_last_entry(self, user_id: int) -> LogEntry | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(LogEntryRow)
                .where(LogEntryRow.user_id == user_id)
                .order_by(desc(LogEntryRow.id))
                .limit(1)
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            entry = _row_to_entry(row)
            await session.delete(row)
            await session.commit()
            return entry

    async def delete_entry_by_id(
        self, user_id: int, entry_id: int
    ) -> LogEntry | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(LogEntryRow).where(
                    LogEntryRow.user_id == user_id,
                    LogEntryRow.id == entry_id,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            entry = _row_to_entry(row)
            await session.delete(row)
            await session.commit()
            return entry

    async def has_summary_delivery(self, user_id: int, week_start: date) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                select(SummaryDeliveryRow.id).where(
                    SummaryDeliveryRow.user_id == user_id,
                    SummaryDeliveryRow.week_start == week_start,
                )
            )
            return result.scalar_one_or_none() is not None

    async def record_summary_delivery(
        self, user_id: int, week_start: date
    ) -> SummaryDelivery:
        async with self._session_factory() as session:
            now = datetime.now(timezone.utc)
            stmt = (
                pg_insert(SummaryDeliveryRow)
                .values(user_id=user_id, week_start=week_start, sent_at=now)
                .on_conflict_do_nothing(constraint="uq_summary_user_week")
            )
            await session.execute(stmt)
            await session.commit()
            result = await session.execute(
                select(SummaryDeliveryRow).where(
                    SummaryDeliveryRow.user_id == user_id,
                    SummaryDeliveryRow.week_start == week_start,
                )
            )
            row = result.scalar_one()
            return SummaryDelivery(
                id=row.id,
                user_id=row.user_id,
                week_start=row.week_start,
                sent_at=row.sent_at,
            )

    async def get_public_stats(self) -> dict[str, int]:
        async with self._session_factory() as session:
            users_count = await session.scalar(select(func.count(UserRow.id)))
            entries_count = await session.scalar(select(func.count(LogEntryRow.id)))
            return {
                "users": int(users_count or 0),
                "entries": int(entries_count or 0),
            }

    async def ping(self) -> bool:
        async with self._session_factory() as session:
            await session.execute(text("SELECT 1"))
            return True
