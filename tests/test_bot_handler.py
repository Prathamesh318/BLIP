from __future__ import annotations

import unittest
from datetime import datetime, timezone

from app.bot.handler import TrackerBotHandler
from app.db.sqlite_repo import SQLiteRepository
from app.parser.hybrid import HybridParser


def _tg_update(text: str, user_id: int = 555, ts: int | None = None) -> dict:
    msg_ts = ts or int(datetime(2026, 12, 31, 9, 0, tzinfo=timezone.utc).timestamp())
    return {
        "update_id": 1,
        "message": {
            "message_id": 10,
            "date": msg_ts,
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "username": "asha", "first_name": "Asha"},
            "text": text,
        },
    }


class TestTrackerBotHandler(unittest.IsolatedAsyncioTestCase):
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

    async def test_end_to_end_chat_flow(self) -> None:
        # /start
        r_start = await self.handler.handle_update(_tg_update("/start"))
        self.assertIsNotNone(r_start)
        self.assertIn("auto 140", r_start.text)

        # Log expense & habits
        r_log1 = await self.handler.handle_update(_tg_update("auto 140"))
        self.assertIn("Logged #1: auto · ₹140 (transport)", r_log1.text)

        r_log2 = await self.handler.handle_update(_tg_update("gym 45m\nwalk 5200"))
        self.assertIn("gym · 45 min (fitness)", r_log2.text)
        self.assertIn("walk · 5,200 steps (fitness)", r_log2.text)

        # /today
        r_today = await self.handler.handle_update(_tg_update("/today"))
        self.assertIn("Spent: ₹140", r_today.text)
        self.assertIn("gym: 45 min", r_today.text)

        # /undo removes walk (#3)
        r_undo = await self.handler.handle_update(_tg_update("/undo"))
        self.assertIn("Removed #3: walk", r_undo.text)

        # /budget & /week
        r_budget = await self.handler.handle_update(_tg_update("/budget 1000"))
        self.assertIn("Weekly budget set to ₹1,000", r_budget.text)

        r_week = await self.handler.handle_update(_tg_update("/week"))
        self.assertIn("Spending: ₹140", r_week.text)
        self.assertIn("Budget: ₹140 / ₹1,000 (14% of budget)", r_week.text)
        self.assertIn("gym: 1/7d · 45 min", r_week.text)

        # Settings commands
        r_tz = await self.handler.handle_update(_tg_update("/tz America/New_York"))
        self.assertIn("Timezone set to America/New_York", r_tz.text)

        r_bad_tz = await self.handler.handle_update(_tg_update("/tz Mars/Olympus"))
        self.assertIn("Unknown timezone", r_bad_tz.text)

        r_cur = await self.handler.handle_update(_tg_update("/currency USD"))
        self.assertIn("Default currency set to USD", r_cur.text)

        r_digest = await self.handler.handle_update(_tg_update("/digest off"))
        self.assertIn("Sunday summary paused", r_digest.text)

        # Public aggregate stats (1 user, 2 remaining entries after /undo)
        stats = await self.repo.get_public_stats()
        self.assertEqual(stats, {"users": 1, "entries": 2})


if __name__ == "__main__":
    unittest.main()
