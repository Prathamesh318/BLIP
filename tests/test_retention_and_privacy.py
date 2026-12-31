from __future__ import annotations

import unittest
from datetime import datetime, timezone

from app.bot.handler import TrackerBotHandler
from app.db.sqlite_repo import SQLiteRepository
from app.parser.hybrid import HybridParser
from app.scheduler.nudge_job import run_daily_nudge_dispatch
from app.summary.service import compute_habit_streaks


def _msg(text: str, user_id: int = 444, ts: datetime | None = None) -> dict:
    dt = ts or datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    return {
        "update_id": 1,
        "message": {
            "message_id": 11,
            "date": int(dt.timestamp()),
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "first_name": "Anvi"},
            "text": text,
        },
    }


def _cb(data: str, user_id: int = 444, msg_id: int = 12) -> dict:
    return {
        "update_id": 2,
        "callback_query": {
            "id": "cbq-r1",
            "from": {"id": user_id, "first_name": "Anvi"},
            "message": {
                "message_id": msg_id,
                "chat": {"id": user_id, "type": "private"},
            },
            "data": data,
        },
    }


class TestRetentionAndPrivacy(unittest.IsolatedAsyncioTestCase):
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

    async def test_streaks_and_evening_nudge_rules(self) -> None:
        # Log walk on Dec 28, 29, 30 (3-day streak ending yesterday)
        for day in (28, 29, 30):
            await self.handler.handle_update(
                _msg("walk 5200", ts=datetime(2026, 12, day, 10, 0, tzinfo=timezone.utc))
            )

        user = await self.repo.get_user_by_telegram_id(444)
        all_entries = await self.repo.list_all_entries_for_user(user.id)
        ref_dec31 = datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc)  # 21:30 IST
        streaks = compute_habit_streaks(all_entries, "Asia/Kolkata", ref_dec31)
        self.assertEqual(streaks.get("walk"), 3)

        sent: list[tuple[int, str]] = []

        async def fake_send(chat_id: int, text: str) -> None:
            sent.append((chat_id, text))

        # Before 21:00 IST (20:30 IST = 15:00 UTC) -> should NOT nudge
        n_early = await run_daily_nudge_dispatch(
            self.repo, fake_send, now_utc=datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(n_early, 0)

        # At 21:30 IST -> sends nudge mentioning 3-day walk streak
        n_ok = await run_daily_nudge_dispatch(self.repo, fake_send, now_utc=ref_dec31)
        self.assertEqual(n_ok, 1)
        self.assertIn("3-day walk streak", sent[0][1])

        # Re-running same evening -> idempotent (0 sent)
        n_dup = await run_daily_nudge_dispatch(self.repo, fake_send, now_utc=ref_dec31)
        self.assertEqual(n_dup, 0)

        # Change hour & pause
        r_hr = await self.handler.handle_update(_msg("/nudge 20"))
        self.assertIn("20:00", r_hr.text)
        r_off = await self.handler.handle_update(_msg("/nudge off"))
        self.assertIn("paused", r_off.text)

        # Logging on Jan 1 suppresses Jan 1 nudge even if re-enabled
        await self.handler.handle_update(_msg("/nudge on"))
        await self.handler.handle_update(
            _msg("auto 140", ts=datetime(2027, 1, 1, 5, 0, tzinfo=timezone.utc))
        )
        n_logged_day = await run_daily_nudge_dispatch(
            self.repo, fake_send, now_utc=datetime(2027, 1, 1, 16, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(n_logged_day, 0)

    async def test_inline_category_switcher_and_one_tap_alias(self) -> None:
        r_log = await self.handler.handle_update(_msg("canteen 120"))
        self.assertIn("canteen · ₹120 (other)", r_log.text)
        buttons = r_log.reply_markup["inline_keyboard"][0]
        self.assertTrue(any(b["text"] == "🏷 Category" for b in buttons))

        # Open category menu
        r_menu = await self.handler.handle_update(_cb("catmenu:1"))
        self.assertIn("Pick a category", r_menu.text)

        # Select food
        r_set = await self.handler.handle_update(_cb("setcat:1:food"))
        self.assertIn("Updated #1: canteen · ₹120 (food)", r_set.text)
        self.assertEqual(
            r_set.reply_markup["inline_keyboard"][0][0]["callback_data"],
            "mkalias:1:food",
        )

        # Save one-tap alias
        r_alias = await self.handler.handle_update(_cb("mkalias:1:food"))
        self.assertIn("Saved shortcut: canteen → food", r_alias.text)

        # Next time "canteen 90" auto-maps to food!
        r_next = await self.handler.handle_update(_msg("canteen 90"))
        self.assertIn("canteen · ₹90 (food)", r_next.text)

    async def test_deletedata_confirm_and_cancel(self) -> None:
        await self.handler.handle_update(_msg("auto 140"))
        await self.handler.handle_update(_msg("/goal gym 3x/wk"))

        prompt = await self.handler.handle_update(_msg("/deletedata"))
        self.assertIn("permanently delete", prompt.text)

        # Cancel keeps data intact
        cancel = await self.handler.handle_update(_cb("delme:cancel"))
        self.assertIn("safe", cancel.text)
        self.assertEqual((await self.repo.get_public_stats())["entries"], 1)

        # Confirm wipes user + all entries cleanly
        confirm = await self.handler.handle_update(_cb("delme:confirm"))
        self.assertIn("permanently deleted", confirm.text)
        self.assertEqual(await self.repo.get_public_stats(), {"users": 0, "entries": 0})


if __name__ == "__main__":
    unittest.main()
