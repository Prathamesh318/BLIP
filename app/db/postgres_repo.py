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
    CategoryBudgetRow,
    EntryTagRow,
    GroupEntryRow,
    GroupEntrySplitRow,
    GroupMemberRow,
    GroupSettlementRow,
    GroupSummaryDeliveryRow,
    GroupTripEntryRow,
    GroupTripRow,
    HabitGoalRow,
    LogEntryRow,
    PendingMediaLogRow,
    RecurringRuleRow,
    SummaryDeliveryRow,
    UserAliasRow,
    UserRow,
    UserUpiProfileRow,
)
from app.db.repository_protocol import _UNSET
from app.db.url_utils import normalize_asyncpg_url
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

    async def add_entry_tags(self, user_id: int, entry_id: int, tags: list[str]) -> None:
        cleaned = sorted({t.lower().strip().lstrip("#")[:48] for t in tags if t.strip()})
        if not cleaned:
            return
        async with self._session_factory() as session:
            for tag in cleaned:
                stmt = (
                    pg_insert(EntryTagRow)
                    .values(entry_id=entry_id, user_id=user_id, tag=tag)
                    .on_conflict_do_nothing(constraint="uq_entry_tag")
                )
                await session.execute(stmt)
            await session.commit()

    async def list_tags_for_entries(self, entry_ids: list[int]) -> dict[int, list[str]]:
        if not entry_ids:
            return {}
        async with self._session_factory() as session:
            result = await session.execute(
                select(EntryTagRow)
                .where(EntryTagRow.entry_id.in_(entry_ids))
                .order_by(EntryTagRow.tag.asc())
            )
            out: dict[int, list[str]] = {}
            for r in result.scalars().all():
                out.setdefault(r.entry_id, []).append(r.tag)
            return out

    async def list_entry_ids_by_tag(self, user_id: int, tag: str) -> list[int]:
        key = tag.lower().strip().lstrip("#")
        async with self._session_factory() as session:
            result = await session.execute(
                select(EntryTagRow.entry_id).where(
                    EntryTagRow.user_id == user_id,
                    EntryTagRow.tag == key,
                )
            )
            return [int(x) for x in result.scalars().all()]

    async def list_user_tags(self, user_id: int) -> list[tuple[str, int]]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(EntryTagRow.tag, func.count(EntryTagRow.id))
                .where(EntryTagRow.user_id == user_id)
                .group_by(EntryTagRow.tag)
                .order_by(desc(func.count(EntryTagRow.id)), EntryTagRow.tag.asc())
            )
            return [(str(t), int(c)) for t, c in result.all()]

    async def upsert_category_budget(
        self, user_id: int, category: str, limit_amount: Decimal, period: str = "month"
    ) -> CategoryBudget:
        async with self._session_factory() as session:
            cat = category.lower().strip()[:32]
            per = "week" if period == "week" else "month"
            stmt = (
                pg_insert(CategoryBudgetRow)
                .values(
                    user_id=user_id,
                    category=cat,
                    limit_amount=limit_amount,
                    period=per,
                    created_at=datetime.now(timezone.utc),
                )
                .on_conflict_do_update(
                    constraint="uq_cat_budget_user_cat",
                    set_={"limit_amount": limit_amount, "period": per},
                )
                .returning(CategoryBudgetRow)
            )
            result = await session.execute(stmt)
            row = result.scalar_one()
            await session.commit()
            return CategoryBudget(
                id=row.id,
                user_id=row.user_id,
                category=row.category,
                limit_amount=row.limit_amount,
                period=row.period,  # type: ignore[arg-type]
                created_at=row.created_at,
            )

    async def list_category_budgets(self, user_id: int) -> list[CategoryBudget]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(CategoryBudgetRow)
                .where(CategoryBudgetRow.user_id == user_id)
                .order_by(CategoryBudgetRow.category.asc())
            )
            return [
                CategoryBudget(
                    id=r.id,
                    user_id=r.user_id,
                    category=r.category,
                    limit_amount=r.limit_amount,
                    period=r.period,  # type: ignore[arg-type]
                    created_at=r.created_at,
                )
                for r in result.scalars().all()
            ]

    async def delete_category_budget(self, user_id: int, category: str) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                select(CategoryBudgetRow).where(
                    CategoryBudgetRow.user_id == user_id,
                    CategoryBudgetRow.category == category.lower().strip(),
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def save_pending_media_log(self, pending: PendingMediaLog) -> PendingMediaLog:
        async with self._session_factory() as session:
            row = PendingMediaLogRow(
                user_id=pending.user_id,
                token=pending.token,
                kind=pending.kind,
                item=pending.item,
                category=pending.category,
                raw_text=pending.raw_text,
                amount=pending.amount,
                currency=pending.currency,
                value=pending.value,
                unit=pending.unit,
                date_label=pending.date_label,
                occurred_at=pending.occurred_at,
                created_at=pending.created_at,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return PendingMediaLog(
                id=row.id,
                user_id=row.user_id,
                token=row.token,
                kind=row.kind,  # type: ignore[arg-type]
                item=row.item,
                category=row.category,
                raw_text=row.raw_text,
                amount=row.amount,
                currency=row.currency,
                value=row.value,
                unit=row.unit,
                date_label=row.date_label,
                occurred_at=row.occurred_at,
                created_at=row.created_at,
            )

    async def get_pending_media_log(
        self, user_id: int, token: str
    ) -> PendingMediaLog | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(PendingMediaLogRow).where(
                    PendingMediaLogRow.user_id == user_id,
                    PendingMediaLogRow.token == token,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            return PendingMediaLog(
                id=row.id,
                user_id=row.user_id,
                token=row.token,
                kind=row.kind,  # type: ignore[arg-type]
                item=row.item,
                category=row.category,
                raw_text=row.raw_text,
                amount=row.amount,
                currency=row.currency,
                value=row.value,
                unit=row.unit,
                date_label=row.date_label,
                occurred_at=row.occurred_at,
                created_at=row.created_at,
            )

    async def delete_pending_media_log(self, user_id: int, token: str) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                select(PendingMediaLogRow).where(
                    PendingMediaLogRow.user_id == user_id,
                    PendingMediaLogRow.token == token,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def upsert_upi_profile(
        self, telegram_user_id: int, upi_id: str, display_name: str
    ) -> UserUpiProfile:
        async with self._session_factory() as session:
            now = datetime.now(timezone.utc)
            stmt = (
                pg_insert(UserUpiProfileRow)
                .values(
                    telegram_user_id=telegram_user_id,
                    upi_id=upi_id.strip()[:128],
                    display_name=(display_name or "Member").strip()[:128],
                    updated_at=now,
                )
                .on_conflict_do_update(
                    index_elements=[UserUpiProfileRow.telegram_user_id],
                    set_={
                        "upi_id": upi_id.strip()[:128],
                        "display_name": (display_name or "Member").strip()[:128],
                        "updated_at": now,
                    },
                )
                .returning(UserUpiProfileRow)
            )
            result = await session.execute(stmt)
            row = result.scalar_one()
            await session.commit()
            return UserUpiProfile(
                id=row.id,
                telegram_user_id=row.telegram_user_id,
                upi_id=row.upi_id,
                display_name=row.display_name,
                updated_at=row.updated_at,
            )

    async def get_upi_profiles(
        self, telegram_user_ids: list[int]
    ) -> dict[int, UserUpiProfile]:
        if not telegram_user_ids:
            return {}
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserUpiProfileRow).where(
                    UserUpiProfileRow.telegram_user_id.in_(telegram_user_ids)
                )
            )
            return {
                r.telegram_user_id: UserUpiProfile(
                    id=r.id,
                    telegram_user_id=r.telegram_user_id,
                    upi_id=r.upi_id,
                    display_name=r.display_name,
                    updated_at=r.updated_at,
                )
                for r in result.scalars().all()
            }

    async def create_group_settlement(
        self, settlement: GroupSettlement
    ) -> GroupSettlement:
        async with self._session_factory() as session:
            row = GroupSettlementRow(
                group_chat_id=settlement.group_chat_id,
                from_tg_id=settlement.from_tg_id,
                from_name=settlement.from_name,
                to_tg_id=settlement.to_tg_id,
                to_name=settlement.to_name,
                amount=settlement.amount,
                currency=settlement.currency,
                created_by_tg_id=settlement.created_by_tg_id,
                settled_at=settlement.settled_at,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return GroupSettlement(
                id=row.id,
                group_chat_id=row.group_chat_id,
                from_tg_id=row.from_tg_id,
                from_name=row.from_name,
                to_tg_id=row.to_tg_id,
                to_name=row.to_name,
                amount=row.amount,
                currency=row.currency,
                created_by_tg_id=row.created_by_tg_id,
                settled_at=row.settled_at,
            )

    async def list_group_settlements(
        self, group_chat_id: int
    ) -> list[GroupSettlement]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupSettlementRow)
                .where(GroupSettlementRow.group_chat_id == group_chat_id)
                .order_by(GroupSettlementRow.settled_at.asc(), GroupSettlementRow.id.asc())
            )
            return [
                GroupSettlement(
                    id=r.id,
                    group_chat_id=r.group_chat_id,
                    from_tg_id=r.from_tg_id,
                    from_name=r.from_name,
                    to_tg_id=r.to_tg_id,
                    to_name=r.to_name,
                    amount=r.amount,
                    currency=r.currency,
                    created_by_tg_id=r.created_by_tg_id,
                    settled_at=r.settled_at,
                )
                for r in result.scalars().all()
            ]

    async def save_group_entry_splits(self, splits: list[GroupEntrySplit]) -> None:
        if not splits:
            return
        async with self._session_factory() as session:
            for s in splits:
                stmt = (
                    pg_insert(GroupEntrySplitRow)
                    .values(
                        group_entry_id=s.group_entry_id,
                        member_tg_id=s.member_tg_id,
                        member_name=s.member_name,
                        share_amount=s.share_amount,
                    )
                    .on_conflict_do_update(
                        constraint="uq_group_entry_split",
                        set_={"share_amount": s.share_amount, "member_name": s.member_name},
                    )
                )
                await session.execute(stmt)
            await session.commit()

    async def list_group_entry_splits(
        self, entry_ids: list[int]
    ) -> dict[int, list[GroupEntrySplit]]:
        if not entry_ids:
            return {}
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupEntrySplitRow).where(
                    GroupEntrySplitRow.group_entry_id.in_(entry_ids)
                )
            )
            out: dict[int, list[GroupEntrySplit]] = {}
            for r in result.scalars().all():
                out.setdefault(r.group_entry_id, []).append(
                    GroupEntrySplit(
                        id=r.id,
                        group_entry_id=r.group_entry_id,
                        member_tg_id=r.member_tg_id,
                        member_name=r.member_name,
                        share_amount=r.share_amount,
                    )
                )
            return out

    async def get_or_create_active_trip(
        self, group_chat_id: int, default_name: str = "Current"
    ) -> GroupTrip:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupTripRow)
                .where(
                    GroupTripRow.group_chat_id == group_chat_id,
                    GroupTripRow.is_active.is_(True),
                )
                .order_by(desc(GroupTripRow.id))
                .limit(1)
            )
            row = result.scalar_one_or_none()
            if row is None:
                row = GroupTripRow(
                    group_chat_id=group_chat_id,
                    name=default_name[:80],
                    is_active=True,
                    started_at=datetime.now(timezone.utc),
                )
                session.add(row)
                await session.commit()
                await session.refresh(row)
            return GroupTrip(
                id=row.id,
                group_chat_id=row.group_chat_id,
                name=row.name,
                is_active=row.is_active,
                started_at=row.started_at,
                ended_at=row.ended_at,
            )

    async def archive_and_start_trip(
        self, group_chat_id: int, new_name: str
    ) -> GroupTrip:
        async with self._session_factory() as session:
            now = datetime.now(timezone.utc)
            active_res = await session.execute(
                select(GroupTripRow).where(
                    GroupTripRow.group_chat_id == group_chat_id,
                    GroupTripRow.is_active.is_(True),
                )
            )
            for old in active_res.scalars().all():
                old.is_active = False
                old.ended_at = now
            new_row = GroupTripRow(
                group_chat_id=group_chat_id,
                name=new_name.strip()[:80],
                is_active=True,
                started_at=now,
            )
            session.add(new_row)
            await session.commit()
            await session.refresh(new_row)
            return GroupTrip(
                id=new_row.id,
                group_chat_id=new_row.group_chat_id,
                name=new_row.name,
                is_active=new_row.is_active,
                started_at=new_row.started_at,
                ended_at=new_row.ended_at,
            )

    async def list_group_trips(self, group_chat_id: int) -> list[GroupTrip]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupTripRow)
                .where(GroupTripRow.group_chat_id == group_chat_id)
                .order_by(desc(GroupTripRow.started_at), desc(GroupTripRow.id))
            )
            return [
                GroupTrip(
                    id=r.id,
                    group_chat_id=r.group_chat_id,
                    name=r.name,
                    is_active=r.is_active,
                    started_at=r.started_at,
                    ended_at=r.ended_at,
                )
                for r in result.scalars().all()
            ]

    async def assign_entries_to_trip(self, trip_id: int, entry_ids: list[int]) -> None:
        if not entry_ids:
            return
        async with self._session_factory() as session:
            for eid in entry_ids:
                stmt = (
                    pg_insert(GroupTripEntryRow)
                    .values(group_entry_id=eid, trip_id=trip_id)
                    .on_conflict_do_update(
                        index_elements=[GroupTripEntryRow.group_entry_id],
                        set_={"trip_id": trip_id},
                    )
                )
                await session.execute(stmt)
            await session.commit()

    async def list_entry_ids_for_trip(self, trip_id: int) -> list[int]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupTripEntryRow.group_entry_id).where(
                    GroupTripEntryRow.trip_id == trip_id
                )
            )
            return [int(x) for x in result.scalars().all()]

    async def list_all_group_chat_ids(self) -> list[int]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupMemberRow.group_chat_id).distinct()
            )
            return [int(x) for x in result.scalars().all()]

    async def has_group_summary_delivery(
        self, group_chat_id: int, week_start: date
    ) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                select(GroupSummaryDeliveryRow.id).where(
                    GroupSummaryDeliveryRow.group_chat_id == group_chat_id,
                    GroupSummaryDeliveryRow.week_start == week_start,
                )
            )
            return result.scalar_one_or_none() is not None

    async def record_group_summary_delivery(
        self, group_chat_id: int, week_start: date
    ) -> None:
        async with self._session_factory() as session:
            stmt = (
                pg_insert(GroupSummaryDeliveryRow)
                .values(
                    group_chat_id=group_chat_id,
                    week_start=week_start,
                    sent_at=datetime.now(timezone.utc),
                )
                .on_conflict_do_nothing(constraint="uq_group_summary_week")
            )
            await session.execute(stmt)
            await session.commit()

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
