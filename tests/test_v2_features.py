from __future__ import annotations

import unittest
from datetime import datetime, timezone
from decimal import Decimal

from app.bot.group_handler import compute_group_settlements
from app.bot.handler import TrackerBotHandler
from app.currency.converter import convert_amount
from app.db.sqlite_repo import SQLiteRepository
from app.domain.models import LogEntry, ParsedEntry
from app.miniapp.service import build_group_miniapp_dashboard, build_miniapp_dashboard
from app.parser.hybrid import HybridParser
from app.parser.tags import extract_tags
from app.payments.upi import build_upi_uri, is_valid_upi_id, render_qr_png, render_qr_svg
from app.scheduler.group_summary_job import run_group_sunday_summary_dispatch


def _dm(text: str = "", user_id: int = 501, name: str = "Asha", ts: datetime | None = None, **extra) -> dict:
    dt = ts or datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    msg = {
        "message_id": 10,
        "date": int(dt.timestamp()),
        "chat": {"id": user_id, "type": "private"},
        "from": {"id": user_id, "first_name": name},
    }
    if text:
        msg["text"] = text
    msg.update(extra)
    return {"update_id": 1, "message": msg}


def _grp(text: str, user_id: int, name: str, gid: int = -100777, title: str = "Goa", ts: datetime | None = None) -> dict:
    dt = ts or datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    return {
        "update_id": 2,
        "message": {
            "message_id": 20,
            "date": int(dt.timestamp()),
            "chat": {"id": gid, "type": "supergroup", "title": title},
            "from": {"id": user_id, "first_name": name},
            "text": text,
        },
    }


def _cb(data: str, chat_id: int, user_id: int, chat_type: str = "private", name: str = "Asha") -> dict:
    return {
        "update_id": 3,
        "callback_query": {
            "id": "cb-v2",
            "from": {"id": user_id, "first_name": name},
            "message": {
                "message_id": 21,
                "chat": {"id": chat_id, "type": chat_type, "title": "Goa"},
            },
            "data": data,
        },
    }


class _FakeTelegramClient:
    async def get_file_bytes(self, file_id: str) -> tuple[bytes, str]:
        return b"fake-bytes", "voice/note.ogg"


class _FakeMediaParser:
    is_enabled = True

    async def transcribe_voice_note(self, audio_bytes: bytes, filename: str = "voice.ogg", mime_type: str = "audio/ogg") -> str:
        return "auto 140"

    async def extract_receipt_entry(self, image_bytes: bytes, mime_type: str = "image/jpeg", default_currency: str = "INR") -> ParsedEntry:
        return ParsedEntry(
            kind="expense",
            item="swiggy",
            category="food",
            amount=Decimal("420"),
            currency=default_currency,
            parser_source="ocr",
            confidence=0.9,
        )


class TestV2Features(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.repo = SQLiteRepository(":memory:")
        self.handler = TrackerBotHandler(
            repo=self.repo,
            parser=HybridParser(),
            default_timezone="Asia/Kolkata",
            default_currency="INR",
            miniapp_url="https://blip-tracker.onrender.com/miniapp",
            public_base_url="https://blip-tracker.onrender.com",
            bot_username="myblip_bot",
            media_parser=_FakeMediaParser(),  # type: ignore[arg-type]
            tg_client=_FakeTelegramClient(),
        )

    async def asyncTearDown(self) -> None:
        self.repo.close()

    def test_currency_tags_and_upi_qr_generation(self) -> None:
        self.assertEqual(convert_amount(Decimal("10"), "USD", "INR"), Decimal("840.00"))
        self.assertEqual(convert_amount(Decimal("100"), "INR", "INR"), Decimal("100.00"))

        cleaned, tags = extract_tags("dinner 800 #Goa #friends #goa")
        self.assertEqual(cleaned, "dinner 800")
        self.assertEqual(tags, ["goa", "friends"])

        self.assertTrue(is_valid_upi_id("asha.k@okicici"))
        self.assertFalse(is_valid_upi_id("not-a-upi-id"))
        uri = build_upi_uri("asha.k@okicici", "Asha", amount=Decimal("600"), note="Goa split")
        self.assertTrue(uri.startswith("upi://pay?pa=asha.k@okicici"))

        svg = render_qr_svg(uri, scale=4, border=2)
        self.assertIn("<svg", svg)
        self.assertIn("</svg>", svg)

        png = render_qr_png(uri, scale=4, border=2)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png), 200)

    async def test_income_fx_tags_category_budgets_quick_and_wrapped(self) -> None:
        # Income + multi-currency expense + tagged expenses
        r_sal = await self.handler.handle_update(_dm("salary 60000"))
        self.assertIn("+₹60,000 (income)", r_sal.text)

        r_fx = await self.handler.handle_update(_dm("$10 coffee"))
        self.assertIn("≈ ₹840", r_fx.text)

        r_tag = await self.handler.handle_update(_dm("dinner 800 #goa"))
        self.assertIn("[#goa]", r_tag.text)

        # Hashtag & income Q&A
        q_tag = await self.handler.handle_update(_dm("how much did I spend on #goa?"))
        self.assertIn("Tag #goa: ₹800 across 1 expense(s)", q_tag.text)

        q_inc = await self.handler.handle_update(_dm("what is my income this month?"))
        self.assertIn("Income: ₹60,000", q_inc.text)
        self.assertIn("Net saved:", q_inc.text)

        # Per-category budget alerts (80% then 100%)
        await self.handler.handle_update(_dm("/budget food 2000"))
        r_alert = await self.handler.handle_update(_dm("lunch 500"))  # food now 840+800+500 = 2140 > 2000
        self.assertIn("Over food monthly budget", r_alert.text)

        # /quick returns top shortcuts and logs via qlog:
        r_quick = await self.handler.handle_update(_dm("/quick"))
        cb_data = r_quick.reply_markup["inline_keyboard"][0][0]["callback_data"]
        r_qlog = await self.handler.handle_update(_cb(cb_data, 501, 501))
        self.assertIn("Logged #", r_qlog.text)

        # Past-month Mini App selector (Nov 2026)
        user = await self.repo.get_user_by_telegram_id(501)
        await self.repo.create_entries([
            LogEntry(
                user_id=user.id,
                kind="expense",
                raw_text="nov rent 15000",
                item="rent",
                category="bills",
                amount=Decimal("15000"),
                currency="INR",
                occurred_at=datetime(2026, 11, 5, 10, 0, tzinfo=timezone.utc),
            )
        ])
        nov = await build_miniapp_dashboard(
            self.repo,
            user,
            range_name="month",
            now_utc=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc),
            month_override="2026-11",
        )
        self.assertEqual(nov["summary"]["month_key"], "2026-11")
        self.assertEqual(nov["summary"]["total_spent"], 15000.0)

        dec = await build_miniapp_dashboard(
            self.repo,
            user,
            range_name="month",
            now_utc=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(dec["summary"]["total_income"], 60000.0)
        self.assertEqual(len(dec["category_budgets"]), 1)
        self.assertTrue(any(t["tag"] == "goa" for t in dec["top_tags"]))

        # /wrapped returns text + shareable card URL
        r_wrap = await self.handler.handle_update(_dm("/wrapped"))
        self.assertIn("Blip Wrapped", r_wrap.text)
        self.assertIn("https://blip-tracker.onrender.com/wrapped?", r_wrap.reply_markup["inline_keyboard"][0][0]["url"])

    async def test_voice_and_receipt_ocr_flows(self) -> None:
        r_voice = await self.handler.handle_update(
            _dm(voice={"file_id": "v123", "mime_type": "audio/ogg"})
        )
        self.assertIn('🎤 "auto 140"', r_voice.text)
        self.assertIn("auto · ₹140", r_voice.text)

        r_photo = await self.handler.handle_update(
            _dm(photo=[{"file_id": "p123"}])
        )
        self.assertIn("swiggy: ₹420 (food)", r_photo.text)
        confirm_cb = r_photo.reply_markup["inline_keyboard"][0][0]["callback_data"]
        r_conf = await self.handler.handle_update(_cb(confirm_cb, 501, 501))
        self.assertIn("from receipt", r_conf.text)
        self.assertIn("swiggy · ₹420", r_conf.text)

    async def test_group_upi_qr_mark_paid_selective_split_trips_and_summary(self) -> None:
        gid = -100777
        await self.handler.handle_update(_grp("/join", 1, "Asha", gid))
        await self.handler.handle_update(_grp("/join", 2, "Rohan", gid))
        await self.handler.handle_update(_grp("/join", 3, "Meera", gid))

        # Save UPI ID for Asha
        r_upi = await self.handler.handle_update(_grp("/upi asha@okicici", 1, "Asha", gid))
        self.assertIn("Saved UPI ID for Asha", r_upi.text)

        # Selective split: dinner 1200 ONLY between @asha and @rohan (Meera owes 0!)
        r_log = await self.handler.handle_update(_grp("/log dinner 1200 @asha @rohan", 1, "Asha", gid))
        self.assertIn("split: Asha, Rohan", r_log.text)

        r_split = await self.handler.handle_update(_grp("/split", 1, "Asha", gid))
        self.assertIn("Rohan → Asha: ₹600", r_split.text)
        self.assertNotIn("Meera →", r_split.text)

        # Buttons include Pay URL, QR callback, and Mark Paid callback
        row = r_split.reply_markup["inline_keyboard"][0]
        self.assertTrue(any(b.get("url", "").startswith("https://blip-tracker.onrender.com/pay?") for b in row))
        qr_cb = next(b["callback_data"] for b in row if b.get("callback_data", "").startswith("grpqr:"))
        paid_cb = next(b["callback_data"] for b in row if b.get("callback_data", "").startswith("grppaid:"))

        # QR button generates valid PNG bytes
        r_qr = await self.handler.handle_update(_cb(qr_cb, gid, 2, chat_type="supergroup", name="Rohan"))
        self.assertIsNotNone(r_qr.photo_bytes)
        self.assertTrue(r_qr.photo_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

        # Group Mini App reflects selective split + UPI ID
        gd = await build_group_miniapp_dashboard(self.repo, gid, 2)
        self.assertEqual(gd["split"]["transfers"][0]["to_upi"], "asha@okicici")
        self.assertEqual(gd["split"]["transfers"][0]["amount"], 600.0)

        # Export group CSV
        r_csv = await self.handler.handle_update(_grp("/exportgroup", 1, "Asha", gid))
        self.assertIsNotNone(r_csv.document_bytes)
        self.assertIn(b"dinner", r_csv.document_bytes)

        # Sunday group wrap-up dispatch (idempotent)
        sent: list[tuple[int, str]] = []
        async def fake_send(cid: int, text: str) -> None:
            sent.append((cid, text))
        sun_utc = datetime(2027, 1, 3, 15, 0, tzinfo=timezone.utc)  # Sun 20:30 IST
        self.assertEqual(await run_group_sunday_summary_dispatch(self.repo, fake_send, now_utc=sun_utc), 1)
        self.assertEqual(await run_group_sunday_summary_dispatch(self.repo, fake_send, now_utc=sun_utc), 0)
        self.assertIn("Weekly Group Wrap-Up", sent[0][1])

        # Mark paid clears balance to zero
        r_paid = await self.handler.handle_update(_cb(paid_cb, gid, 2, chat_type="supergroup", name="Rohan"))
        self.assertIn("Everyone is settled up!", r_paid.text)

        # Archive current trip & start a fresh one
        r_new = await self.handler.handle_update(_grp("/newtrip Manali", 1, "Asha", gid))
        self.assertIn("started new trip: Manali", r_new.text)
        await self.handler.handle_update(_grp("/log bus 900", 2, "Rohan", gid))
        r_trips = await self.handler.handle_update(_grp("/trips", 1, "Asha", gid))
        self.assertIn("Manali (active): ₹900", r_trips.text)
        self.assertIn("(archived): ₹1,200", r_trips.text)


if __name__ == "__main__":
    unittest.main()
