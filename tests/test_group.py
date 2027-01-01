from __future__ import annotations

import unittest
from datetime import datetime, timezone
from decimal import Decimal

from app.bot.group_handler import compute_group_settlements
from app.bot.handler import TrackerBotHandler
from app.db.sqlite_repo import SQLiteRepository
from app.domain.models import GroupEntry, GroupMember
from app.miniapp.service import build_group_miniapp_dashboard, list_user_groups_payload
from app.parser.hybrid import HybridParser


def _dm_msg(
    text: str,
    user_id: int = 101,
    first_name: str = "Asha",
    ts: datetime | None = None,
) -> dict:
    dt = ts or datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    return {
        "update_id": 1,
        "message": {
            "message_id": 10,
            "date": int(dt.timestamp()),
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "first_name": first_name},
            "text": text,
        },
    }


def _group_msg(
    text: str,
    user_id: int,
    first_name: str,
    group_id: int = -100999888,
    group_title: str = "Goa Trip",
    ts: datetime | None = None,
    reply_to_bot: bool = False,
) -> dict:
    dt = ts or datetime(2026, 12, 31, 10, 0, tzinfo=timezone.utc)
    msg: dict = {
        "message_id": 20,
        "date": int(dt.timestamp()),
        "chat": {"id": group_id, "type": "supergroup", "title": group_title},
        "from": {"id": user_id, "first_name": first_name},
        "text": text,
    }
    if reply_to_bot:
        msg["reply_to_message"] = {
            "message_id": 19,
            "from": {"id": 999999, "is_bot": True, "username": "myblip_bot"},
            "text": "Logged!",
        }
    return {"update_id": 2, "message": msg}


def _group_cb(
    data: str,
    user_id: int,
    first_name: str = "Asha",
    group_id: int = -100999888,
    msg_id: int = 21,
) -> dict:
    return {
        "update_id": 3,
        "callback_query": {
            "id": "cbq-grp-1",
            "from": {"id": user_id, "first_name": first_name},
            "message": {
                "message_id": msg_id,
                "chat": {"id": group_id, "type": "supergroup", "title": "Goa Trip"},
            },
            "data": data,
        },
    }


class TestGroupSupport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.repo = SQLiteRepository(":memory:")
        self.handler = TrackerBotHandler(
            repo=self.repo,
            parser=HybridParser(),
            default_timezone="Asia/Kolkata",
            default_currency="INR",
            miniapp_url="https://blip-tracker.onrender.com/miniapp",
            bot_username="myblip_bot",
        )

    async def asyncTearDown(self) -> None:
        self.repo.close()

    def test_compute_group_settlements_equal_split(self) -> None:
        members = [
            GroupMember(group_chat_id=-1001, telegram_user_id=1, display_name="Asha"),
            GroupMember(group_chat_id=-1001, telegram_user_id=2, display_name="Rohan"),
            GroupMember(group_chat_id=-1001, telegram_user_id=3, display_name="Meera"),
        ]
        expenses = [
            GroupEntry(
                group_chat_id=-1001,
                paid_by_tg_id=1,
                paid_by_name="Asha",
                kind="expense",
                raw_text="dinner 1200",
                item="dinner",
                category="food",
                amount=Decimal("1200"),
            ),
            GroupEntry(
                group_chat_id=-1001,
                paid_by_tg_id=2,
                paid_by_name="Rohan",
                kind="expense",
                raw_text="cab 600",
                item="cab",
                category="transport",
                amount=Decimal("600"),
            ),
        ]
        total, per_person, paid, net, transfers = compute_group_settlements(members, expenses)
        self.assertEqual(total, Decimal("1800.00"))
        self.assertEqual(per_person, Decimal("600.00"))
        self.assertEqual(paid[1], Decimal("1200"))
        self.assertEqual(paid[2], Decimal("600"))
        self.assertEqual(paid[3], Decimal("0"))
        self.assertEqual(net[1], Decimal("600.00"))
        self.assertEqual(net[2], Decimal("0.00"))
        self.assertEqual(net[3], Decimal("-600.00"))
        self.assertEqual(transfers, [("Meera", "Asha", Decimal("600.00"))])

    async def test_group_commands_mentions_replies_and_filters(self) -> None:
        # Help
        r_help = await self.handler.handle_update(_group_msg("/help", 101, "Asha"))
        self.assertIn("Blip Group Mode", r_help.text)
        self.assertIn("/split", r_help.text)

        # Unrelated group chatter is ignored
        self.assertIsNone(
            await self.handler.handle_update(_group_msg("hey everyone dinner at 8?", 101, "Asha"))
        )

        # Command targeting another bot is ignored
        self.assertIsNone(
            await self.handler.handle_update(_group_msg("/today@other_bot", 101, "Asha"))
        )

        # Join roster
        await self.handler.handle_update(_group_msg("/join", 101, "Asha"))
        await self.handler.handle_update(_group_msg("/join", 102, "Rohan"))
        r_join = await self.handler.handle_update(_group_msg("/join", 103, "Meera"))
        self.assertIn("Group roster (3)", r_join.text)

        # Log via /log, @mention, and reply to bot
        r_log = await self.handler.handle_update(_group_msg("/log dinner 1200", 101, "Asha"))
        self.assertIn("by Asha: dinner · ₹1,200 (food)", r_log.text)
        self.assertEqual(
            r_log.reply_markup["inline_keyboard"][0][0]["callback_data"],
            "grpundo:1",
        )

        r_mention = await self.handler.handle_update(
            _group_msg("@myblip_bot auto 300", 102, "Rohan")
        )
        self.assertIn("by Rohan: auto · ₹300 (transport)", r_mention.text)

        r_reply = await self.handler.handle_update(
            _group_msg("coffee 300", 102, "Rohan", reply_to_bot=True)
        )
        self.assertIn("by Rohan: coffee · ₹300 (food)", r_reply.text)

        # Today snapshot
        r_today = await self.handler.handle_update(_group_msg("/today", 103, "Meera"))
        self.assertIn("Asha: dinner · ₹1,200", r_today.text)
        self.assertIn("Rohan: auto · ₹300", r_today.text)

        # Split settlement: total 1800, 3 members -> 600 each; Meera owes Asha 600
        r_split = await self.handler.handle_update(_group_msg("/split", 103, "Meera"))
        self.assertIn("Total: ₹1,800 · 3 members · ₹600/person", r_split.text)
        self.assertIn("Meera → Asha: ₹600", r_split.text)

        # Habits & leaderboard (Mon-Sun week)
        await self.handler.handle_update(
            _group_msg(
                "/log gym 45m",
                101,
                "Asha",
                ts=datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc),
            )
        )
        await self.handler.handle_update(
            _group_msg(
                "/log gym 45m",
                101,
                "Asha",
                ts=datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc),
            )
        )
        await self.handler.handle_update(
            _group_msg(
                "/log walk 5200",
                102,
                "Rohan",
                ts=datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc),
            )
        )
        r_board = await self.handler.handle_update(_group_msg("/leaderboard", 103, "Meera"))
        self.assertIn("🥇 Asha · 2/7d (2 logs)", r_board.text)
        self.assertIn("🥈 Rohan · 1/7d (1 log)", r_board.text)

    async def test_group_undo_permissions_and_reset(self) -> None:
        await self.handler.handle_update(_group_msg("/log dinner 1200", 101, "Asha"))
        await self.handler.handle_update(_group_msg("/log auto 300", 102, "Rohan"))

        # Inline undo callback blocks non-owner
        r_blocked = await self.handler.handle_update(_group_cb("grpundo:1", 102, "Rohan"))
        self.assertIn("Only the person who logged this can undo it", r_blocked.text)

        # Owner can undo via inline button
        r_undone = await self.handler.handle_update(_group_cb("grpundo:1", 101, "Asha"))
        self.assertIn("Removed #1: dinner · ₹1,200", r_undone.text)

        # /undo only removes caller's own entry
        r_none = await self.handler.handle_update(_group_msg("/undo", 101, "Asha"))
        self.assertIn("No recent group log from Asha", r_none.text)

        r_own = await self.handler.handle_update(_group_msg("/undo", 102, "Rohan"))
        self.assertIn("Removed #2 (Rohan): auto · ₹300", r_own.text)

        # Add one entry and test /resetgroup cancel vs confirm
        await self.handler.handle_update(_group_msg("/log snacks 250", 101, "Asha"))
        r_prompt = await self.handler.handle_update(_group_msg("/resetgroup", 101, "Asha"))
        self.assertIn("Clear all shared expenses", r_prompt.text)

        r_cancel = await self.handler.handle_update(_group_cb("grpreset:cancel", 101, "Asha"))
        self.assertIn("kept intact", r_cancel.text)
        self.assertEqual(len(await self.repo.list_group_entries(-100999888)), 1)

        r_confirm = await self.handler.handle_update(_group_cb("grpreset:confirm", 101, "Asha"))
        self.assertIn("Cleared 1 shared log(s)", r_confirm.text)
        self.assertEqual(len(await self.repo.list_group_entries(-100999888)), 0)

    async def test_group_never_overwrites_dm_chat_or_leaks_private_logs(self) -> None:
        # User 101 starts a private DM and logs a private expense
        await self.handler.handle_update(_dm_msg("medicine 500", user_id=101, first_name="Asha"))

        # User 101 chats in a group; user 102 ONLY exists in the group
        await self.handler.handle_update(_group_msg("/log dinner 1000", 101, "Asha"))
        await self.handler.handle_update(_group_msg("/log cab 400", 102, "Rohan"))

        # Asha's private users.chat_id must stay 101 (never -100999888)
        asha = await self.repo.get_user_by_telegram_id(101)
        self.assertIsNotNone(asha)
        self.assertEqual(asha.chat_id, 101)

        # Rohan should NOT have a private users row created from group activity
        self.assertIsNone(await self.repo.get_user_by_telegram_id(102))

        # Group split must NOT include Asha's private "medicine 500"
        r_split = await self.handler.handle_update(_group_msg("/split", 101, "Asha"))
        self.assertIn("Total: ₹1,400 · 2 members · ₹700/person", r_split.text)
        self.assertNotIn("medicine", r_split.text)

    async def test_group_miniapp_payload_access_guard_and_dashboard_cmd(self) -> None:
        gid = -100999888
        await self.handler.handle_update(_group_msg("/join", 101, "Asha", group_id=gid))
        await self.handler.handle_update(_group_msg("/join", 102, "Rohan", group_id=gid))
        await self.handler.handle_update(
            _group_msg("/log dinner 1200", 101, "Asha", group_id=gid, group_title="Goa Trip")
        )
        await self.handler.handle_update(
            _group_msg("/log cab 400", 102, "Rohan", group_id=gid, group_title="Goa Trip")
        )
        await self.handler.handle_update(
            _group_msg(
                "/log gym 45m",
                101,
                "Asha",
                group_id=gid,
                group_title="Goa Trip",
                ts=datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc),
            )
        )

        # User list of groups
        groups = await list_user_groups_payload(self.repo, 101, default_currency="INR")
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["title"], "Goa Trip")
        self.assertEqual(groups[0]["total_spent"], 1600.0)
        self.assertEqual(groups[0]["your_net"], 400.0)

        # Non-member cannot view group dashboard payload
        self.assertIsNone(
            await build_group_miniapp_dashboard(self.repo, gid, 999)
        )

        # Member receives full split, categories, leaderboard, and owner-scoped can_delete
        payload = await build_group_miniapp_dashboard(
            self.repo,
            gid,
            101,
            now_utc=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc),
        )
        self.assertIsNotNone(payload)
        self.assertEqual(payload["group"]["title"], "Goa Trip")
        self.assertEqual(payload["split"]["per_person"], 800.0)
        self.assertEqual(
            payload["split"]["transfers"],
            [
                {
                    "from_tg_id": 102,
                    "from_name": "Rohan",
                    "to_tg_id": 101,
                    "to_name": "Asha",
                    "amount": 400.0,
                    "to_upi": None,
                }
            ],
        )
        self.assertEqual(len(payload["categories"]), 2)
        self.assertEqual(payload["leaderboard"]["rows"][0]["name"], "Asha")
        self.assertEqual(payload["leaderboard"]["rows"][0]["days_active"], 1)

        by_item = {e["item"]: e for e in payload["entries"]}
        self.assertTrue(by_item["dinner"]["can_delete"])
        self.assertFalse(by_item["cab"]["can_delete"])

        # /dashboard in a group returns a t.me startapp URL button (valid in groups)
        r_dash = await self.handler.handle_update(_group_msg("/dashboard", 101, "Asha", group_id=gid))
        btn = r_dash.reply_markup["inline_keyboard"][0][0]
        self.assertEqual(btn["url"], f"https://t.me/myblip_bot?startapp=grp_{gid}")
        self.assertNotIn("web_app", btn)


if __name__ == "__main__":
    unittest.main()
