from __future__ import annotations

import unittest
from datetime import datetime, timezone
from decimal import Decimal

from app.db.sqlite_repo import SQLiteRepository
from app.domain.models import LogEntry
from app.scheduler.sunday_job import run_sunday_summary_dispatch
from app.summary.service import build_weekly_summary, format_weekly_summary


class TestSummaryAndScheduler(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.repo = SQLiteRepository(":memory:")
        self.user = await self.repo.upsert_user(
            telegram_user_id=101,
            chat_id=101,
            first_name="Asha",
            default_timezone="Asia/Kolkata",
            default_currency="INR",
        )
        await self.repo.update_user_settings(
            self.user.id, weekly_budget=Decimal("2000")
        )
        self.user = await self.repo.get_user_by_telegram_id(101)

    async def asyncTearDown(self) -> None:
        self.repo.close()

    async def test_weekly_summary_and_sunday_idempotency(self) -> None:
        assert self.user is not None and self.user.id is not None

        # Previous week expense: ₹1,000
        await self.repo.create_entries(
            [
                LogEntry(
                    user_id=self.user.id,
                    kind="expense",
                    raw_text="lunch 1000",
                    item="lunch",
                    category="food",
                    amount=Decimal("1000"),
                    currency="INR",
                    occurred_at=datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc),
                )
            ]
        )

        # Current week (Mon Dec 28, 2026 - Sun Jan 03, 2027)
        await self.repo.create_entries(
            [
                LogEntry(
                    user_id=self.user.id,
                    kind="expense",
                    raw_text="auto 140",
                    item="auto",
                    category="transport",
                    amount=Decimal("140"),
                    currency="INR",
                    occurred_at=datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc),
                ),
                LogEntry(
                    user_id=self.user.id,
                    kind="expense",
                    raw_text="dinner 460",
                    item="dinner",
                    category="food",
                    amount=Decimal("460"),
                    currency="INR",
                    occurred_at=datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc),
                ),
                LogEntry(
                    user_id=self.user.id,
                    kind="habit",
                    raw_text="gym 45m",
                    item="gym",
                    category="fitness",
                    value=45.0,
                    unit="min",
                    occurred_at=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
                ),
                LogEntry(
                    user_id=self.user.id,
                    kind="habit",
                    raw_text="gym 60m",
                    item="gym",
                    category="fitness",
                    value=60.0,
                    unit="min",
                    occurred_at=datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
                ),
                LogEntry(
                    user_id=self.user.id,
                    kind="habit",
                    raw_text="walk 5200",
                    item="walk",
                    category="fitness",
                    value=5200.0,
                    unit="steps",
                    occurred_at=datetime(2026, 12, 31, 6, 0, tzinfo=timezone.utc),
                ),
            ]
        )

        # Check summary formatting
        sunday_evening_ist = datetime(2027, 1, 3, 15, 0, tzinfo=timezone.utc)  # 20:30 IST
        summary = await build_weekly_summary(
            self.repo, self.user, reference_utc=sunday_evening_ist
        )
        self.assertEqual(summary.total_spent, Decimal("600"))
        self.assertEqual(summary.prev_week_spent, Decimal("1000"))
        self.assertEqual(summary.spending_days, 2)
        self.assertEqual(summary.habits[0].item, "gym")
        self.assertEqual(summary.habits[0].days_active, 2)
        self.assertEqual(summary.habits[0].total_value, 105.0)

        rendered = format_weekly_summary(summary)
        self.assertIn("Spending: ₹600", rendered)
        self.assertIn("-40% vs last wk", rendered)
        self.assertIn("Budget: ₹600 / ₹2,000 (30% of budget)", rendered)
        self.assertIn("gym: 2/7d · 105 min · ● ○ ● ○ ○ ○ ○", rendered)
        self.assertIn("walk: 1/7d · 5,200 steps", rendered)

        sent_messages: list[tuple[int, str]] = []

        async def fake_send(chat_id: int, text: str) -> None:
            sent_messages.append((chat_id, text))

        # Thursday -> should NOT send
        thursday_utc = datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)
        count_thu = await run_sunday_summary_dispatch(
            self.repo, fake_send, now_utc=thursday_utc
        )
        self.assertEqual(count_thu, 0)

        # Sunday 19:30 IST -> before 20:00 -> should NOT send
        sunday_early = datetime(2027, 1, 3, 14, 0, tzinfo=timezone.utc)
        count_early = await run_sunday_summary_dispatch(
            self.repo, fake_send, now_utc=sunday_early
        )
        self.assertEqual(count_early, 0)

        # Sunday 20:30 IST -> should send ONCE
        count_first = await run_sunday_summary_dispatch(
            self.repo, fake_send, now_utc=sunday_evening_ist
        )
        self.assertEqual(count_first, 1)
        self.assertEqual(len(sent_messages), 1)
        self.assertIn("Sunday Summary", sent_messages[0][1])

        # Running again same week -> idempotent (0 sent)
        count_second = await run_sunday_summary_dispatch(
            self.repo, fake_send, now_utc=sunday_evening_ist
        )
        self.assertEqual(count_second, 0)
        self.assertEqual(len(sent_messages), 1)


if __name__ == "__main__":
    unittest.main()
