from __future__ import annotations

import hashlib
import hmac
import json
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlencode

from app.bot.handler import TrackerBotHandler
from app.db.sqlite_repo import SQLiteRepository
from app.domain.models import LogEntry
from app.miniapp.auth import verify_telegram_init_data
from app.miniapp.service import build_miniapp_dashboard
from app.parser.hybrid import HybridParser
from app.query.service import is_probable_query


def _msg(text: str, user_id: int = 888, ts: datetime | None = None) -> dict:
    dt = ts or datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    return {
        "update_id": 1,
        "message": {
            "message_id": 9,
            "date": int(dt.timestamp()),
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "first_name": "Meera", "username": "meera"},
            "text": text,
        },
    }


def _sign_init_data(bot_token: str, user_obj: dict, auth_date: int) -> str:
    data = {
        "auth_date": str(auth_date),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user_obj, separators=(",", ":")),
    }
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    sig = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    data["hash"] = sig
    return urlencode(data)


class TestQueryAndMiniApp(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.repo = SQLiteRepository(":memory:")
        self.handler = TrackerBotHandler(
            repo=self.repo,
            parser=HybridParser(),
            default_timezone="Asia/Kolkata",
            default_currency="INR",
            miniapp_url="https://blip-tracker.onrender.com/miniapp",
        )

    async def asyncTearDown(self) -> None:
        self.repo.close()

    def test_query_detection_ignores_normal_logs(self) -> None:
        self.assertFalse(is_probable_query("auto 140"))
        self.assertFalse(is_probable_query("gym 45m"))
        self.assertFalse(is_probable_query("walk 5200"))
        self.assertFalse(is_probable_query("read 20 pages"))
        self.assertTrue(is_probable_query("how much did I spend on food this month?"))
        self.assertTrue(is_probable_query("last 5 expenses"))
        self.assertTrue(is_probable_query("biggest expense this month"))
        self.assertTrue(is_probable_query("how many days did I go to the gym this week?"))

    async def test_plain_english_qa_in_chat(self) -> None:
        # Log previous month expense (Nov 2026)
        user = await self.repo.upsert_user(888, 888, first_name="Meera")
        await self.repo.create_entries(
            [
                LogEntry(
                    user_id=user.id,
                    kind="expense",
                    raw_text="dinner 1000",
                    item="dinner",
                    category="food",
                    amount=Decimal("1000"),
                    currency="INR",
                    occurred_at=datetime(2026, 11, 15, 10, 0, tzinfo=timezone.utc),
                )
            ]
        )

        # Current week/month entries
        await self.handler.handle_update(
            _msg("lunch 250", ts=datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc))
        )
        await self.handler.handle_update(
            _msg("dinner 450", ts=datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc))
        )
        await self.handler.handle_update(
            _msg("uber 300", ts=datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc))
        )
        await self.handler.handle_update(
            _msg("gym 45m", ts=datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc))
        )
        await self.handler.handle_update(
            _msg("gym 60m", ts=datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc))
        )

        q1 = await self.handler.handle_update(
            _msg("how much did I spend on food this month?")
        )
        self.assertIn("₹700 on food this month (2 logs)", q1.text)

        q2 = await self.handler.handle_update(_msg("last 2 expenses"))
        self.assertIn("Last 2 expenses:", q2.text)
        self.assertIn("uber ₹300", q2.text)
        self.assertIn("dinner ₹450", q2.text)

        q3 = await self.handler.handle_update(
            _msg("how many days did I go to the gym this week?")
        )
        self.assertIn("gym on 2 days this week (105 min total)", q3.text)

        q4 = await self.handler.handle_update(_msg("biggest expense this month"))
        self.assertIn("dinner · ₹450 (food", q4.text)

        q5 = await self.handler.handle_update(_msg("compare this month vs last month"))
        self.assertIn("₹1,000 vs ₹1,000 (0%)", q5.text)

    def test_telegram_init_data_hmac_verification(self) -> None:
        token = "123456:TEST_BOT_TOKEN"
        now_ts = 1798710000
        signed = _sign_init_data(token, {"id": 42, "first_name": "Meera", "username": "meera"}, now_ts)

        verified = verify_telegram_init_data(signed, token, now_ts=now_ts + 60)
        self.assertIsNotNone(verified)
        self.assertEqual(verified.telegram_user_id, 42)
        self.assertEqual(verified.first_name, "Meera")

        # Wrong token fails
        self.assertIsNone(verify_telegram_init_data(signed, "999999:WRONG", now_ts=now_ts + 60))
        # Tampered payload fails
        self.assertIsNone(verify_telegram_init_data(signed + "x", token, now_ts=now_ts + 60))
        # Expired auth_date fails
        self.assertIsNone(verify_telegram_init_data(signed, token, max_age_seconds=300, now_ts=now_ts + 900))

    async def test_miniapp_dashboard_edit_isolation_and_command(self) -> None:
        await self.handler.handle_update(_msg("auto 140", user_id=888))
        await self.handler.handle_update(_msg("gym 45m", user_id=888))
        await self.handler.handle_update(_msg("/goal gym 3x/wk", user_id=888))
        await self.handler.handle_update(_msg("/recurring rent 18000 on 1st", user_id=888))

        # Different user cannot edit user 888's entry
        other = await self.repo.upsert_user(999, 999, first_name="Other")
        self.assertIsNone(
            await self.repo.update_entry(other.id, 1, item="hacked", amount=Decimal("1"))
        )

        # Owner can edit
        owner = await self.repo.get_user_by_telegram_id(888)
        updated = await self.repo.update_entry(
            owner.id, 1, category="commute", amount=Decimal("160")
        )
        self.assertIsNotNone(updated)
        self.assertEqual(updated.category, "commute")
        self.assertEqual(updated.amount, Decimal("160"))

        payload = await build_miniapp_dashboard(
            self.repo,
            owner,
            range_name="month",
            now_utc=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(payload["user"]["first_name"], "Meera")
        self.assertEqual(payload["summary"]["total_spent"], 160.0)
        self.assertEqual(len(payload["heatmap"]), 30)
        self.assertEqual(len(payload["goals"]), 1)
        self.assertEqual(payload["goals"][0]["current"], 1)
        self.assertEqual(len(payload["recurring"]), 1)
        self.assertEqual(len(payload["entries"]), 2)

        dash_cmd = await self.handler.handle_update(_msg("/dashboard", user_id=888))
        self.assertEqual(
            dash_cmd.reply_markup["inline_keyboard"][0][0]["web_app"]["url"],
            "https://blip-tracker.onrender.com/miniapp",
        )


if __name__ == "__main__":
    unittest.main()
