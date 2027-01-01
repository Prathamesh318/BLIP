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

from app.db.models import (
    Base,
    GroupEntryRow,
    GroupMemberRow,
    HabitGoalRow,
    LogEntryRow,
    RecurringRuleRow,
    SummaryDeliveryRow,
    UserAliasRow,
    UserRow,
)
from app.db.repository_protocol import _UNSET
from app.db.url_utils import normalize_asyncpg_url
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
        nudge_enabled=row.nudge_enabled,
        nudge_hour_local=row.nudge_hour_local,
        last_nudge_date=row.last_nudge_date,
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


def _row_to_goal(row: HabitGoalRow) -> HabitGoal:
    return HabitGoal(
        id=row.id,
        user_id=row.user_id,
        item=row.item,
        target_value=row.target_value,
        period=row.period,  # type: ignore[arg-type]
        unit=row.unit,
        created_at=row.created_at,
    )


def _row_to_recurring(row: RecurringRuleRow) -> RecurringRule:
    return RecurringRule(
        id=row.id,
        user_id=row.user_id,
        kind=row.kind,  # type: ignore[arg-type]
        item=row.item,
        category=row.category,
        cadence=row.cadence,  # type: ignore[arg-type]
        amount=row.amount,
        currency=row.currency,
        value=row.value,
        unit=row.unit,
        day_of_month=row.day_of_month,
        day_of_week=row.day_of_week,
        active=row.active,
        last_run_date=row.last_run_date,
        created_at=row.created_at,
    )


def _row_to_alias(row: UserAliasRow) -> UserAlias:
    return UserAlias(
        id=row.id,
        user_id=row.user_id,
        alias_key=row.alias_key,
        category=row.category,
        created_at=row.created_at,
    )


def _row_to_group_member(row: GroupMemberRow) -> GroupMember:
    return GroupMember(
        id=row.id,
        group_chat_id=row.group_chat_id,
        telegram_user_id=row.telegram_user_id,
        display_name=row.display_name,
        joined_at=row.joined_at,
    )


def _row_to_group_entry(row: GroupEntryRow) -> GroupEntry:
    return GroupEntry(
        id=row.id,
        group_chat_id=row.group_chat_id,
        group_title=row.group_title,
        paid_by_tg_id=row.paid_by_tg_id,
        paid_by_name=row.paid_by_name,
        kind=row.kind,  # type: ignore[arg-type]
        raw_text=row.raw_text,
        item=row.item,
        category=row.category,
        amount=row.amount,
        currency=row.currency,
        value=row.value,
        unit=row.unit,
        occurred_at=row.occurred_at,
        created_at=row.created_at,
    )


def create_engine_and_sessionmaker(
    database_url: str,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    normalized = normalize_asyncpg_url(database_url)
    engine = create_async_engine(normalized, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, session_factory


async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Idempotent column upgrades for existing Neon/PostgreSQL databases
        await conn.execute(
            text("ALTER TABLE users ADD COLUMN IF NOT EXISTS nudge_enabled BOOLEAN NOT NULL DEFAULT TRUE")
        )
        await conn.execute(
            text("ALTER TABLE users ADD COLUMN IF NOT EXISTS nudge_hour_local INTEGER NOT NULL DEFAULT 21")
        )
        await conn.execute(
            text("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_nudge_date DATE")
        )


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

    async def get_user_by_id(self, user_id: int) -> UserProfile | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserRow).where(UserRow.id == user_id)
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
        nudge_enabled: bool | None = None,
        nudge_hour_local: int | None = None,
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
            if nudge_enabled is not None:
                row.nudge_enabled = nudge_enabled
            if nudge_hour_local is not None:
                row.nudge_hour_local = nudge_hour_local
            await session.commit()
            await session.refresh(row)
            return _row_to_user(row)

    async def list_summary_enabled_users(self) -> list[UserProfile]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserRow).where(UserRow.summary_enabled.is_(True))
            )
            return [_row_to_user(r) for r in result.scalars().all()]

    async def list_nudge_enabled_users(self) -> list[UserProfile]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserRow).where(UserRow.nudge_enabled.is_(True))
            )
            return [_row_to_user(r) for r in result.scalars().all()]

    async def mark_user_nudged(self, user_id: int, nudge_date: date) -> None:
        async with self._session_factory() as session:
            result = await session.execute(select(UserRow).where(UserRow.id == user_id))
            row = result.scalar_one_or_none()
            if row is not None:
                row.last_nudge_date = nudge_date
                await session.commit()

    async def delete_user_account(self, user_id: int) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(select(UserRow).where(UserRow.id == user_id))
            row = result.scalar_one_or_none()
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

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

    async def list_all_entries_for_user(self, user_id: int) -> list[LogEntry]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(LogEntryRow)
                .where(LogEntryRow.user_id == user_id)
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
            if item is not None:
                row.item = item.strip().lower()[:64]
            if category is not None:
                row.category = category.strip().lower()[:32]
            if amount is not _UNSET:
                row.amount = amount
            if value is not _UNSET:
                row.value = value
            await session.commit()
            await session.refresh(row)
            return _row_to_entry(row)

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

    async def upsert_habit_goal(
        self,
        user_id: int,
        item: str,
        target_value: float,
        period: str,
        unit: str | None = None,
    ) -> HabitGoal:
        async with self._session_factory() as session:
            key = item.lower().strip()
            stmt = (
                pg_insert(HabitGoalRow)
                .values(
                    user_id=user_id,
                    item=key,
                    target_value=target_value,
                    period=period,
                    unit=unit,
                    created_at=datetime.now(timezone.utc),
                )
                .on_conflict_do_update(
                    constraint="uq_habit_goals_user_item",
                    set_={
                        "target_value": target_value,
                        "period": period,
                        "unit": unit,
                    },
                )
                .returning(HabitGoalRow)
            )
            result = await session.execute(stmt)
            row = result.scalar_one()
            await session.commit()
            return _row_to_goal(row)

    async def list_habit_goals(self, user_id: int) -> list[HabitGoal]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(HabitGoalRow)
                .where(HabitGoalRow.user_id == user_id)
                .order_by(HabitGoalRow.item.asc())
            )
            return [_row_to_goal(r) for r in result.scalars().all()]

    async def delete_habit_goal(self, user_id: int, item: str) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                select(HabitGoalRow).where(
                    HabitGoalRow.user_id == user_id,
                    HabitGoalRow.item == item.lower().strip(),
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def create_recurring_rule(self, rule: RecurringRule) -> RecurringRule:
        async with self._session_factory() as session:
            row = RecurringRuleRow(
                user_id=rule.user_id,
                kind=rule.kind,
                item=rule.item,
                category=rule.category,
                cadence=rule.cadence,
                amount=rule.amount,
                currency=rule.currency,
                value=rule.value,
                unit=rule.unit,
                day_of_month=rule.day_of_month,
                day_of_week=rule.day_of_week,
                active=rule.active,
                last_run_date=rule.last_run_date,
                created_at=rule.created_at,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return _row_to_recurring(row)

    async def list_recurring_rules(
        self, user_id: int | None = None, active_only: bool = True
    ) -> list[RecurringRule]:
        async with self._session_factory() as session:
            stmt = select(RecurringRuleRow)
            if user_id is not None:
                stmt = stmt.where(RecurringRuleRow.user_id == user_id)
            if active_only:
                stmt = stmt.where(RecurringRuleRow.active.is_(True))
            stmt = stmt.order_by(RecurringRuleRow.id.asc())
            result = await session.execute(stmt)
            return [_row_to_recurring(r) for r in result.scalars().all()]

    async def delete_recurring_rule(
        self, user_id: int, rule_id: int
    ) -> RecurringRule | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(RecurringRuleRow).where(
                    RecurringRuleRow.user_id == user_id,
                    RecurringRuleRow.id == rule_id,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            model = _row_to_recurring(row)
            await session.delete(row)
            await session.commit()
            return model

    async def mark_recurring_rule_run(self, rule_id: int, run_date: date) -> None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(RecurringRuleRow).where(RecurringRuleRow.id == rule_id)
            )
            row = result.scalar_one_or_none()
            if row is not None:
                row.last_run_date = run_date
                await session.commit()

    async def upsert_user_alias(
        self, user_id: int, alias_key: str, category: str
    ) -> UserAlias:
        async with self._session_factory() as session:
            key = alias_key.lower().strip()
            cat = category.lower().strip()
            stmt = (
                pg_insert(UserAliasRow)
                .values(
                    user_id=user_id,
                    alias_key=key,
                    category=cat,
                    created_at=datetime.now(timezone.utc),
                )
                .on_conflict_do_update(
                    constraint="uq_user_aliases_user_key",
                    set_={"category": cat},
                )
                .returning(UserAliasRow)
            )
            result = await session.execute(stmt)
            row = result.scalar_one()
            await session.commit()
            return _row_to_alias(row)

    async def list_user_aliases(self, user_id: int) -> list[UserAlias]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserAliasRow)
                .where(UserAliasRow.user_id == user_id)
                .order_by(UserAliasRow.alias_key.asc())
            )
            return [_row_to_alias(r) for r in result.scalars().all()]

    async def delete_user_alias(self, user_id: int, alias_key: str) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserAliasRow).where(
                    UserAliasRow.user_id == user_id,
                    UserAliasRow.alias_key == alias_key.lower().strip(),
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def upsert_group_member(
        self, group_chat_id: int, telegram_user_id: int, display_name: str
    ) -> GroupMember:
        async with self._session_factory() as session:
            name = (display_name or "Member").strip()[:128]
            stmt = (
                pg_insert(GroupMemberRow)
                .values(
                    group_chat_id=group_chat_id,
                    telegram_user_id=telegram_user_id,
                    display_name=name,
                    joined_at=datetime.now(timezone.utc),
                )
                .on_conflict_do_update(
                    constraint="uq_group_member",
                    set_={"display_name": name},
                )
                .returning(GroupMemberRow)
            )
            result = await session.execute(stmt)
            row = result.scalar_one()
            await session.commit()
            return _row_to_group_member(row)

    async def list_group_members(self, group_chat_id: int) -> list[GroupMember]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupMemberRow)
                .where(GroupMemberRow.group_chat_id == group_chat_id)
                .order_by(GroupMemberRow.joined_at.asc(), GroupMemberRow.id.asc())
            )
            return [_row_to_group_member(r) for r in result.scalars().all()]

    async def list_group_ids_for_user(self, telegram_user_id: int) -> list[int]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupMemberRow.group_chat_id)
                .where(GroupMemberRow.telegram_user_id == telegram_user_id)
                .order_by(desc(GroupMemberRow.joined_at))
            )
            seen: set[int] = set()
            ids: list[int] = []
            for gid in result.scalars().all():
                val = int(gid)
                if val not in seen:
                    seen.add(val)
                    ids.append(val)
            return ids

    async def create_group_entries(
        self, entries: list[GroupEntry]
    ) -> list[GroupEntry]:
        if not entries:
            return []
        async with self._session_factory() as session:
            rows = [
                GroupEntryRow(
                    group_chat_id=e.group_chat_id,
                    group_title=e.group_title,
                    paid_by_tg_id=e.paid_by_tg_id,
                    paid_by_name=e.paid_by_name,
                    kind=e.kind,
                    raw_text=e.raw_text,
                    item=e.item,
                    category=e.category,
                    amount=e.amount,
                    currency=e.currency,
                    value=e.value,
                    unit=e.unit,
                    occurred_at=e.occurred_at,
                    created_at=e.created_at,
                )
                for e in entries
            ]
            session.add_all(rows)
            await session.commit()
            for r in rows:
                await session.refresh(r)
            return [_row_to_group_entry(r) for r in rows]

    async def list_group_entries(
        self,
        group_chat_id: int,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
    ) -> list[GroupEntry]:
        async with self._session_factory() as session:
            stmt = select(GroupEntryRow).where(
                GroupEntryRow.group_chat_id == group_chat_id
            )
            if start_utc is not None:
                stmt = stmt.where(GroupEntryRow.occurred_at >= start_utc)
            if end_utc is not None:
                stmt = stmt.where(GroupEntryRow.occurred_at < end_utc)
            stmt = stmt.order_by(GroupEntryRow.occurred_at.asc(), GroupEntryRow.id.asc())
            result = await session.execute(stmt)
            return [_row_to_group_entry(r) for r in result.scalars().all()]

    async def delete_group_entry_by_id(
        self,
        group_chat_id: int,
        entry_id: int,
        actor_tg_id: int | None = None,
    ) -> GroupEntry | None:
        async with self._session_factory() as session:
            stmt = select(GroupEntryRow).where(
                GroupEntryRow.group_chat_id == group_chat_id,
                GroupEntryRow.id == entry_id,
            )
            if actor_tg_id is not None:
                stmt = stmt.where(GroupEntryRow.paid_by_tg_id == actor_tg_id)
            result = await session.execute(stmt)
            row = result.scalar_one_or_none()
            if row is None:
                return None
            model = _row_to_group_entry(row)
            await session.delete(row)
            await session.commit()
            return model

    async def delete_last_group_entry(
        self, group_chat_id: int, actor_tg_id: int
    ) -> GroupEntry | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupEntryRow)
                .where(
                    GroupEntryRow.group_chat_id == group_chat_id,
                    GroupEntryRow.paid_by_tg_id == actor_tg_id,
                )
                .order_by(desc(GroupEntryRow.id))
                .limit(1)
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            model = _row_to_group_entry(row)
            await session.delete(row)
            await session.commit()
            return model

    async def clear_group_entries(self, group_chat_id: int) -> int:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupEntryRow).where(GroupEntryRow.group_chat_id == group_chat_id)
            )
            rows = result.scalars().all()
            for r in rows:
                await session.delete(r)
            await session.commit()
            return len(rows)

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
