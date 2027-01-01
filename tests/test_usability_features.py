from __future__ import annotations

import unittest
from datetime import datetime, timezone

from app.bot.delivery import deliver_bot_reply
from app.bot.handler import TrackerBotHandler
from app.db.sqlite_repo import SQLiteRepository
from app.parser.dates import extract_relative_date
from app.parser.hybrid import HybridParser


def _tg_msg(text: str, user_id: int = 999, ts: int | None = None) -> dict:
    msg_ts = ts or int(datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc).timestamp())
    return {
        "update_id": 1,
        "message": {
            "message_id": 20,
            "date": msg_ts,
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "username": "blipuser", "first_name": "Kiran"},
            "text": text,
        },
    }


def _tg_callback(data: str, user_id: int = 999, msg_id: int = 21) -> dict:
    return {
        "update_id": 2,
        "callback_query": {
            "id": "cbq-1",
            "from": {"id": user_id, "first_name": "Kiran"},
            "message": {
                "message_id": msg_id,
                "chat": {"id": user_id, "type": "private"},
            },
            "data": data,
        },
    }


class _FakeTelegramClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def send_message(self, chat_id: int, text: str, reply_markup=None) -> None:
        self.calls.append(
            ("send_message", {"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        )

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, reply_markup=None
    ) -> None:
        self.calls.append(
            (
                "edit_message_text",
                {
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "text": text,
                    "reply_markup": reply_markup,
                },
            )
        )

    async def answer_callback_query(self, callback_query_id: str, text=None) -> None:
        self.calls.append(
            ("answer_callback_query", {"callback_query_id": callback_query_id, "text": text})
        )

    async def send_document(
        self, chat_id: int, filename: str, content: bytes, caption=None, mime_type="text/csv"
    ) -> None:
        self.calls.append(
            (
                "send_document",
                {
                    "chat_id": chat_id,
                    "filename": filename,
                    "content": content,
                    "caption": caption,
                },
            )
        )


class TestUsabilityFeatures(unittest.IsolatedAsyncioTestCase):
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

    def test_extract_relative_date(self) -> None:
        # Thu Dec 31, 2026 15:30 IST (10:00 UTC)
        ref = datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)

        r1 = extract_relative_date("yesterday auto 180", ref, "Asia/Kolkata")
        self.assertEqual(r1.cleaned_text, "auto 180")
        self.assertEqual(r1.date_label, "Yesterday")
        self.assertEqual(r1.occurred_at.date().isoformat(), "2026-12-30")

        r2 = extract_relative_date("gym 40m yesterday", ref, "Asia/Kolkata")
        self.assertEqual(r2.cleaned_text, "gym 40m")
        self.assertEqual(r2.date_label, "Yesterday")

        r3 = extract_relative_date("last night dinner 420", ref, "Asia/Kolkata")
        self.assertEqual(r3.cleaned_text, "dinner 420")
        self.assertEqual(r3.date_label, "Yesterday")

        r4 = extract_relative_date("2 days ago run 5km", ref, "Asia/Kolkata")
        self.assertEqual(r4.cleaned_text, "run 5km")
        self.assertEqual(r4.date_label, "Tue, 29 Dec")

        r5 = extract_relative_date("monday coffee 120", ref, "Asia/Kolkata")
        self.assertEqual(r5.cleaned_text, "coffee 120")
        self.assertEqual(r5.date_label, "Mon, 28 Dec")

        r6 = extract_relative_date("today chai 20", ref, "Asia/Kolkata")
        self.assertEqual(r6.cleaned_text, "chai 20")
        self.assertIsNone(r6.date_label)

        r7 = extract_relative_date("auto 140", ref, "Asia/Kolkata")
        self.assertEqual(r7.cleaned_text, "auto 140")
        self.assertIsNone(r7.date_label)

    async def test_inline_undo_and_today_buttons(self) -> None:
        fake_tg = _FakeTelegramClient()

        reply = await self.handler.handle_update(_tg_msg("auto 140\ngym 45m"))
        self.assertIsNotNone(reply.reply_markup)
        btn = reply.reply_markup["inline_keyboard"][0][0]
        self.assertEqual(btn["text"], "↩ Undo")
        self.assertEqual(btn["callback_data"], "undo:1,2")

        await deliver_bot_reply(fake_tg, reply)
        self.assertEqual(fake_tg.calls[-1][0], "send_message")

        # Tap Undo button
        undo_reply = await self.handler.handle_update(_tg_callback("undo:1,2"))
        self.assertIn("Removed #1: auto", undo_reply.text)
        self.assertIn("Removed #2: gym", undo_reply.text)
        self.assertEqual(undo_reply.callback_toast, "Undone!")
        self.assertEqual(undo_reply.edit_message_id, 21)
        await deliver_bot_reply(fake_tg, undo_reply)
        self.assertEqual(fake_tg.calls[-2][0], "answer_callback_query")
        self.assertEqual(fake_tg.calls[-1][0], "edit_message_text")

        # Second tap on stale button is safe
        dup_reply = await self.handler.handle_update(_tg_callback("undo:1,2"))
        self.assertEqual(dup_reply.text, "Already removed.")

        # Confirm entries are gone
        stats = await self.repo.get_public_stats()
        self.assertEqual(stats, {"users": 1, "entries": 0})

    async def test_budget_alerts_only_on_threshold_crossing(self) -> None:
        await self.handler.handle_update(_tg_msg("/budget 1000"))

        r1 = await self.handler.handle_update(_tg_msg("lunch 500"))
        self.assertNotIn("Heads up", r1.text)
        self.assertNotIn("Over budget", r1.text)

        # Crosses 80% (850 / 1000)
        r2 = await self.handler.handle_update(_tg_msg("dinner 350"))
        self.assertIn("Heads up: ₹850 / ₹1,000 (85% of weekly budget)", r2.text)

        # Still between 80% and 100% (900 / 1000) -> no duplicate alert
        r3 = await self.handler.handle_update(_tg_msg("chai 50"))
        self.assertNotIn("Heads up", r3.text)
        self.assertNotIn("Over budget", r3.text)

        # Crosses 100% (1100 / 1000)
        r4 = await self.handler.handle_update(_tg_msg("uber 200"))
        self.assertIn("Over budget: ₹1,100 / ₹1,000 (110%)", r4.text)

        # Already over budget -> no repeat spam
        r5 = await self.handler.handle_update(_tg_msg("auto 40"))
        self.assertNotIn("Over budget", r5.text)

    async def test_retroactive_logging_and_csv_export(self) -> None:
        # Empty export
        empty_exp = await self.handler.handle_update(_tg_msg("/export"))
        self.assertEqual(empty_exp.text, "Nothing to export yet.")

        r_yday = await self.handler.handle_update(_tg_msg("yesterday dinner 420"))
        self.assertIn("(Yesterday)", r_yday.text)
        self.assertIn("dinner · ₹420 (food)", r_yday.text)

        await self.handler.handle_update(_tg_msg("gym 45m"))

        exp = await self.handler.handle_update(_tg_msg("/export"))
        self.assertIsNotNone(exp.document_bytes)
        self.assertTrue(exp.document_filename.endswith(".csv"))

        csv_text = exp.document_bytes.decode("utf-8-sig")
        self.assertIn("id,date_local,time_local,kind,item,category,amount,currency,value,unit,tags,raw_text", csv_text)
        self.assertIn("2026-12-30", csv_text)
        self.assertIn("dinner,food,420,INR", csv_text)
        self.assertIn("2026-12-31", csv_text)
        self.assertIn("gym,fitness,,,45.0,min", csv_text)

        fake_tg = _FakeTelegramClient()
        await deliver_bot_reply(fake_tg, exp)
        self.assertEqual(fake_tg.calls[-1][0], "send_document")


if __name__ == "__main__":
    unittest.main()
