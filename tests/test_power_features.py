from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from decimal import Decimal

from app.bot.handler import TrackerBotHandler
from app.db.sqlite_repo import SQLiteRepository
from app.domain.models import LogEntry
from app.parser.hybrid import HybridParser
from app.scheduler.recurring_job import is_rule_due_today, run_recurring_dispatch


def _msg(text: str, user_id: int = 321, ts: datetime | None = None) -> dict:
    dt = ts or datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    return {
        "update_id": 1,
        "message": {
            "message_id": 5,
            "date": int(dt.timestamp()),
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "first_name": "Tara"},
            "text": text,
        },
    }


class TestPowerUserFeatures(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.repo = SQLiteRepository(":memory:")
        self.handler = TrackerBotHandler(
            repo=self.repo,
            parser=HybridParser(),
            default_timezone="Asia/Kolkata",
            default_currency="INR",
        )

    async def asyncTearDown(self) -> None:
        self.repo.close()

    async def test_aliases_override_category_and_manage_lifecycle(self) -> None:
        r_set = await self.handler.handle_update(_msg("/alias canteen -> food"))
        self.assertIn("Saved alias: canteen → food", r_set.text)

        r_list = await self.handler.handle_update(_msg("/alias"))
        self.assertIn("canteen → food", r_list.text)

        # Unknown keyword "canteen" now logs under "food" instead of "other"
        r_log = await self.handler.handle_update(_msg("canteen 120"))
        self.assertIn("canteen · ₹120 (food)", r_log.text)

        # Remove alias
        r_off = await self.handler.handle_update(_msg("/alias off canteen"))
        self.assertIn("Removed alias 'canteen'", r_off.text)

        r_log2 = await self.handler.handle_update(_msg("canteen 80"))
        self.assertIn("canteen · ₹80 (other)", r_log2.text)

    async def test_goals_appear_in_weekly_and_monthly_recap(self) -> None:
        g1 = await self.handler.handle_update(_msg("/goal gym 3x/wk"))
        self.assertIn("Goal saved: gym · 3x/week", g1.text)
        g2 = await self.handler.handle_update(_msg("/goal walk 7000/day"))
        self.assertIn("Goal saved: walk · 7,000/day", g2.text)

        # Previous month expense (Nov 2026)
        user = await self.repo.get_user_by_telegram_id(321)
        await self.repo.create_entries(
            [
                LogEntry(
                    user_id=user.id,
                    kind="expense",
                    raw_text="rent 1000",
                    item="rent",
                    category="bills",
                    amount=Decimal("1000"),
                    currency="INR",
                    occurred_at=datetime(2026, 11, 10, 10, 0, tzinfo=timezone.utc),
                )
            ]
        )

        # Current week & month logs (Dec 2026)
        await self.handler.handle_update(
            _msg("gym 45m", ts=datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc))
        )
        await self.handler.handle_update(
            _msg("gym 50m", ts=datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc))
        )
        await self.handler.handle_update(
            _msg("gym 40m", ts=datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc))
        )
        await self.handler.handle_update(
            _msg("walk 8000", ts=datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc))
        )
        await self.handler.handle_update(
            _msg("lunch 500", ts=datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc))
        )

        week = await self.handler.handle_update(
            _msg("/week", ts=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc))
        )
        self.assertIn("goal 3x/wk: ✓", week.text)
        self.assertIn("goal 7,000/d:", week.text)

        month = await self.handler.handle_update(
            _msg("/month", ts=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc))
        )
        self.assertIn("Monthly Recap (December 2026)", month.text)
        self.assertIn("Spending: ₹500", month.text)
        self.assertIn("-50% vs last mo", month.text)
        self.assertIn("gym: 3/31d · 135 min", month.text)
        self.assertIn("monthly goal:", month.text)

    async def test_recurring_rules_and_idempotent_dispatch(self) -> None:
        r_add = await self.handler.handle_update(_msg("/recurring rent 18000 on 1st"))
        self.assertIn("Saved recurring rule #1 rent · ₹18,000 (bills) — monthly on day 1", r_add.text)

        r_add2 = await self.handler.handle_update(_msg("/recurring spotify 119 monthly"))
        self.assertIn("spotify · ₹119", r_add2.text)

        r_add3 = await self.handler.handle_update(_msg("/recurring gym 45m daily"))
        self.assertIn("gym · 45 min (fitness) — daily", r_add3.text)

        r_list = await self.handler.handle_update(_msg("/recurring"))
        self.assertIn("rent", r_list.text)
        self.assertIn("spotify", r_list.text)

        sent: list[tuple[int, str]] = []

        async def fake_send(chat_id: int, text: str) -> None:
            sent.append((chat_id, text))

        # On Jan 1, 2027 (IST): rent (day 1) + gym (daily) fire; spotify (day 31) does NOT
        jan1_utc = datetime(2027, 1, 1, 4, 0, tzinfo=timezone.utc)
        count1 = await run_recurring_dispatch(self.repo, fake_send, now_utc=jan1_utc)
        self.assertEqual(count1, 2)
        self.assertTrue(any("rent" in text for _, text in sent))
        self.assertTrue(any("gym" in text for _, text in sent))

        # Re-running on same day -> idempotent (0 sent)
        count2 = await run_recurring_dispatch(self.repo, fake_send, now_utc=jan1_utc)
        self.assertEqual(count2, 0)

        # Short-month clamping: day_of_month=31 fires on Feb 28 in non-leap year 2027
        rules = await self.repo.list_recurring_rules()
        spotify_rule = next(r for r in rules if r.item == "spotify")
        self.assertTrue(is_rule_due_today(spotify_rule, date(2027, 2, 28)))
        self.assertFalse(is_rule_due_today(spotify_rule, date(2027, 2, 27)))

        # Delete rule #1
        r_del = await self.handler.handle_update(_msg("/recurring off 1"))
        self.assertIn("Removed recurring rule #1: rent", r_del.text)


if __name__ == "__main__":
    unittest.main()
