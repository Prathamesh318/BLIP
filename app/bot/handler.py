from __future__ import annotations

import re
import secrets
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.bot.group_handler import GroupBotHandler
from app.currency.converter import convert_amount
from app.db.repository_protocol import TrackerRepository
from app.domain.models import LogEntry, PendingMediaLog, UserProfile
from app.parser.dates import extract_relative_date
from app.parser.hybrid import HybridParser
from app.parser.media import MediaParser
from app.parser.tags import extract_tags
from app.payments.upi import is_valid_upi_id
from app.query.service import answer_natural_query
from app.scheduler.recurring_job import format_recurring_rule, parse_recurring_spec
from app.summary.export import build_entries_csv
from app.summary.service import (
    build_monthly_summary,
    build_weekly_summary,
    compute_habit_streaks,
    format_currency,
    format_monthly_summary,
    format_number,
    format_today_snapshot,
    format_weekly_summary,
    get_day_bounds_utc,
    get_month_bounds_utc,
    get_week_bounds_utc,
)

EXPENSE_CATEGORIES = [
    "food",
    "transport",
    "groceries",
    "bills",
    "shopping",
    "health",
    "personal",
    "other",
]

_GOAL_RE = re.compile(
    r"^(?P<item>[a-zA-Z][a-zA-Z0-9\s-]{0,30}?)\s+"
    r"(?P<target>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<unit>[a-zA-Z]+)?\s*"
    r"(?:/|per\s+)"
    r"(?P<period>d|day|daily|w|wk|week|weekly)\s*$",
    re.IGNORECASE,
)

_ALIAS_RE = re.compile(
    r"^(?P<key>[a-zA-Z0-9][a-zA-Z0-9\s_-]{0,30}?)\s*(?:->|=>|=|:|\s)\s*(?P<cat>[a-zA-Z][a-zA-Z0-9_-]{0,24})\s*$"
)

HELP_TEXT = """Blip — just text, speak, or snap what happened:
• auto 140 #commute
• gym 45m
• salary 60000
• yesterday dinner 420 #goa
• Forward a GPay / receipt screenshot or send a voice note!
• how much did I spend on #goa?

Commands:
/dashboard — open your visual Mini App dashboard
/quick — one-tap buttons for your top 3 logs
/today — today's spending, income & habits
/week — this week's summary + coach tip
/month — monthly spending, savings & habits
/wrapped — shareable visual recap card
/goal gym 4x/wk — set weekly/daily habit goal
/recurring rent 18000 on 1st — auto-log fixed items
/alias canteen -> food — custom category shorthand
/budget 5000 — weekly budget (or /budget food 4000)
/upi name@bank — save UPI ID for group splits
/export — download all logs as CSV
/undo — remove the last logged entry
/delete <id> — remove a specific entry
/currency <code> — set default currency (INR, USD, EUR, GBP)
/tz <Area/City> — set timezone (e.g. Asia/Kolkata)
/nudge <on|off|hour> — gentle evening reminder
/digest <on|off> — toggle Sunday summary
/deletedata — permanently erase your account & logs"""


@dataclass(slots=True)
class BotReply:
    chat_id: int
    text: str
    reply_markup: dict[str, Any] | None = None
    callback_query_id: str | None = None
    callback_toast: str | None = None
    edit_message_id: int | None = None
    document_bytes: bytes | None = None
    document_filename: str | None = None
    photo_bytes: bytes | None = None
    photo_filename: str | None = None


class TrackerBotHandler:
    """Processes incoming Telegram updates and generates concise replies."""

    def __init__(
        self,
        repo: TrackerRepository,
        parser: HybridParser,
        default_timezone: str = "Asia/Kolkata",
        default_currency: str = "INR",
        miniapp_url: str = "",
        bot_username: str = "",
        public_base_url: str = "",
        media_parser: MediaParser | None = None,
        tg_client: Any | None = None,
    ) -> None:
        self.repo = repo
        self.parser = parser
        self.default_timezone = default_timezone
        self.default_currency = default_currency
        self.miniapp_url = miniapp_url.strip()
        self.public_base_url = public_base_url.rstrip("/").strip()
        self.media_parser = media_parser
        self.tg_client = tg_client
        self.group_handler = GroupBotHandler(
            repo=repo,
            parser=parser,
            default_timezone=default_timezone,
            default_currency=default_currency,
            bot_username=bot_username,
            miniapp_url=self.miniapp_url,
            public_base_url=self.public_base_url,
        )

    def set_bot_username(self, username: str) -> None:
        self.group_handler.bot_username = username.lstrip("@").strip().lower()

    @staticmethod
    def _is_group_chat(chat: dict[str, Any]) -> bool:
        chat_type = chat.get("type")
        if chat_type in {"group", "supergroup"}:
            return True
        chat_id = chat.get("id")
        return isinstance(chat_id, int) and chat_id < 0

    async def handle_update(self, update: dict[str, Any]) -> BotReply | None:
        callback = update.get("callback_query")
        if isinstance(callback, dict):
            cb_chat = (callback.get("message") or {}).get("chat") or {}
            cb_data = callback.get("data") or ""
            if self._is_group_chat(cb_chat) or str(cb_data).startswith(
                ("grpundo:", "grpreset:", "grppaid:", "grpqr:")
            ):
                return await self.group_handler.handle_group_callback(callback, BotReply)
            return await self._handle_callback_query(callback)

        message = update.get("message")
        if not isinstance(message, dict):
            return None

        chat = message.get("chat") or {}
        if self._is_group_chat(chat):
            return await self.group_handler.handle_group_message(message, BotReply)

        from_user = message.get("from") or {}
        chat_id = chat.get("id")
        telegram_user_id = from_user.get("id") or chat_id
        if chat_id is None or telegram_user_id is None:
            return None

        msg_ts = message.get("date")
        occurred_at = (
            datetime.fromtimestamp(int(msg_ts), tz=timezone.utc)
            if isinstance(msg_ts, (int, float))
            else datetime.now(timezone.utc)
        )

        # Handle voice notes and receipt/GPay screenshots in private DM
        has_voice = isinstance(message.get("voice"), dict) or isinstance(message.get("audio"), dict)
        has_photo = isinstance(message.get("photo"), list) and len(message["photo"]) > 0
        doc = message.get("document")
        has_image_doc = isinstance(doc, dict) and str(doc.get("mime_type") or "").startswith("image/")
        text = message.get("text")

        if not (isinstance(text, str) and text.strip()) and not (has_voice or has_photo or has_image_doc):
            return None

        user = await self.repo.upsert_user(
            telegram_user_id=int(telegram_user_id),
            chat_id=int(chat_id),
            username=from_user.get("username"),
            first_name=from_user.get("first_name"),
            default_timezone=self.default_timezone,
            default_currency=self.default_currency,
        )

        if has_voice:
            return await self._handle_voice_message(user, int(chat_id), message, occurred_at)
        if has_photo or has_image_doc:
            return await self._handle_photo_message(user, int(chat_id), message, occurred_at)

        assert isinstance(text, str)
        stripped = text.strip()
        if stripped.startswith("/"):
            return await self._handle_command(user, int(chat_id), stripped, occurred_at)
        return await self._handle_log_message(user, int(chat_id), stripped, occurred_at)

    async def _handle_callback_query(self, callback: dict[str, Any]) -> BotReply | None:
        cb_id = callback.get("id")
        data = callback.get("data")
        message = callback.get("message") or {}
        chat = message.get("chat") or {}
        from_user = callback.get("from") or {}
        chat_id = chat.get("id")
        msg_id = message.get("message_id")
        telegram_user_id = from_user.get("id") or chat_id

        if not isinstance(cb_id, str) or not isinstance(data, str) or chat_id is None:
            return None

        user = await self.repo.upsert_user(
            telegram_user_id=int(telegram_user_id),
            chat_id=int(chat_id),
            username=from_user.get("username"),
            first_name=from_user.get("first_name"),
            default_timezone=self.default_timezone,
            default_currency=self.default_currency,
        )
        assert user.id is not None

        if data.startswith("undo:"):
            raw_ids = data.removeprefix("undo:").split(",")
            removed: list[LogEntry] = []
            for raw in raw_ids:
                if raw.isdigit():
                    deleted = await self.repo.delete_entry_by_id(user.id, int(raw))
                    if deleted is not None:
                        removed.append(deleted)
            if not removed:
                return BotReply(
                    chat_id=int(chat_id),
                    text="Already removed.",
                    callback_query_id=cb_id,
                    callback_toast="Already removed",
                    edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                    reply_markup={"inline_keyboard": []},
                )
            lines = [f"Removed #{e.id}: {self._format_entry_brief(e)}" for e in removed]
            return BotReply(
                chat_id=int(chat_id),
                text="\n".join(lines),
                callback_query_id=cb_id,
                callback_toast="Undone!",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup={"inline_keyboard": []},
            )

        if data == "view:today":
            now_utc = datetime.now(timezone.utc)
            local_today, start_utc, end_utc = get_day_bounds_utc(now_utc, user.timezone)
            entries = await self.repo.list_entries_between(user.id, start_utc, end_utc)
            all_entries = await self.repo.list_all_entries_for_user(user.id)
            streaks = compute_habit_streaks(all_entries, user.timezone, now_utc)
            text_out = self._append_streaks(
                format_today_snapshot(entries, user, local_today), streaks
            )
            return BotReply(
                chat_id=int(chat_id),
                text=text_out,
                callback_query_id=cb_id,
            )

        if data.startswith("catmenu:"):
            raw_id = data.removeprefix("catmenu:")
            if not raw_id.isdigit():
                return BotReply(chat_id=int(chat_id), text="Invalid entry.", callback_query_id=cb_id)
            entry_id = int(raw_id)
            all_entries = await self.repo.list_all_entries_for_user(user.id)
            target = next((e for e in all_entries if e.id == entry_id), None)
            if target is None:
                return BotReply(
                    chat_id=int(chat_id),
                    text="Entry no longer exists.",
                    callback_query_id=cb_id,
                    callback_toast="Not found",
                    edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                    reply_markup={"inline_keyboard": []},
                )
            rows = [
                [
                    {"text": c, "callback_data": f"setcat:{entry_id}:{c}"}
                    for c in EXPENSE_CATEGORIES[:4]
                ],
                [
                    {"text": c, "callback_data": f"setcat:{entry_id}:{c}"}
                    for c in EXPENSE_CATEGORIES[4:]
                ],
                [{"text": "← Back", "callback_data": f"catback:{entry_id}"}],
            ]
            return BotReply(
                chat_id=int(chat_id),
                text=f"Pick a category for #{entry_id} ({target.item}):",
                callback_query_id=cb_id,
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup={"inline_keyboard": rows},
            )

        if data.startswith("catback:"):
            raw_id = data.removeprefix("catback:")
            if not raw_id.isdigit():
                return BotReply(chat_id=int(chat_id), text="Invalid entry.", callback_query_id=cb_id)
            entry_id = int(raw_id)
            all_entries = await self.repo.list_all_entries_for_user(user.id)
            target = next((e for e in all_entries if e.id == entry_id), None)
            if target is None:
                return BotReply(
                    chat_id=int(chat_id),
                    text="Entry no longer exists.",
                    callback_query_id=cb_id,
                    edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                    reply_markup={"inline_keyboard": []},
                )
            return BotReply(
                chat_id=int(chat_id),
                text=f"Logged #{target.id}: {self._format_entry_brief(target)}",
                callback_query_id=cb_id,
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup=self._build_log_markup([target]),
            )

        if data.startswith("setcat:"):
            parts = data.split(":", 2)
            if len(parts) != 3 or not parts[1].isdigit() or parts[2] not in EXPENSE_CATEGORIES:
                return BotReply(chat_id=int(chat_id), text="Invalid category.", callback_query_id=cb_id)
            entry_id = int(parts[1])
            new_cat = parts[2]
            updated = await self.repo.update_entry(user.id, entry_id, category=new_cat)
            if updated is None:
                return BotReply(
                    chat_id=int(chat_id),
                    text="Entry no longer exists.",
                    callback_query_id=cb_id,
                    callback_toast="Not found",
                    edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                    reply_markup={"inline_keyboard": []},
                )
            markup = {
                "inline_keyboard": [
                    [
                        {
                            "text": f"Always {updated.item} → {new_cat}",
                            "callback_data": f"mkalias:{updated.id}:{new_cat}",
                        }
                    ],
                    [
                        {"text": "↩ Undo", "callback_data": f"undo:{updated.id}"},
                        {"text": "📅 Today", "callback_data": "view:today"},
                    ],
                ]
            }
            return BotReply(
                chat_id=int(chat_id),
                text=f"Updated #{updated.id}: {self._format_entry_brief(updated)}",
                callback_query_id=cb_id,
                callback_toast=f"Set to {new_cat}",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup=markup,
            )

        if data.startswith("mkalias:"):
            parts = data.split(":", 2)
            if len(parts) != 3 or not parts[1].isdigit():
                return BotReply(chat_id=int(chat_id), text="Invalid alias.", callback_query_id=cb_id)
            entry_id = int(parts[1])
            new_cat = parts[2]
            all_entries = await self.repo.list_all_entries_for_user(user.id)
            target = next((e for e in all_entries if e.id == entry_id), None)
            if target is None:
                return BotReply(chat_id=int(chat_id), text="Entry not found.", callback_query_id=cb_id)
            await self.repo.upsert_user_alias(user.id, target.item, new_cat)
            return BotReply(
                chat_id=int(chat_id),
                text=(
                    f"Updated #{target.id}: {self._format_entry_brief(target)}\n"
                    f"Saved shortcut: {target.item} → {new_cat}"
                ),
                callback_query_id=cb_id,
                callback_toast=f"Saved: {target.item} → {new_cat}",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup=self._build_log_markup([target]),
            )

        if data.startswith("ocrlog:"):
            token = data.removeprefix("ocrlog:")
            pending = await self.repo.get_pending_media_log(user.id, token)
            if pending is None:
                return BotReply(
                    chat_id=int(chat_id),
                    text="Proposal expired or already handled.",
                    callback_query_id=cb_id,
                    callback_toast="Already handled",
                    edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                    reply_markup={"inline_keyboard": []},
                )
            entry = LogEntry(
                user_id=user.id,
                kind=pending.kind,
                raw_text=pending.raw_text,
                item=pending.item,
                category=pending.category,
                amount=pending.amount,
                currency=pending.currency,
                value=pending.value,
                unit=pending.unit,
                parser_source="ocr",
                confidence=0.9,
                occurred_at=pending.occurred_at,
                created_at=datetime.now(timezone.utc),
            )
            created = await self.repo.create_entries([entry])
            await self.repo.delete_pending_media_log(user.id, token)
            return BotReply(
                chat_id=int(chat_id),
                text=f"Logged #{created[0].id} (from receipt): {self._format_entry_brief(created[0])}",
                callback_query_id=cb_id,
                callback_toast="Logged!",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup=self._build_log_markup(created),
            )

        if data.startswith("ocrskip:"):
            token = data.removeprefix("ocrskip:")
            await self.repo.delete_pending_media_log(user.id, token)
            return BotReply(
                chat_id=int(chat_id),
                text="Skipped — nothing logged.",
                callback_query_id=cb_id,
                callback_toast="Skipped",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup={"inline_keyboard": []},
            )

        if data.startswith("qlog:"):
            # Format: qlog:<item>:<kind>:<amount_or_value>:<unit_or_cat>
            parts = data.split(":", 4)
            if len(parts) == 5:
                item, kind, raw_num, extra = parts[1], parts[2], parts[3], parts[4]
                now_utc = datetime.now(timezone.utc)
                if kind in {"expense", "income"}:
                    entry = LogEntry(
                        user_id=user.id,
                        kind=kind,  # type: ignore[arg-type]
                        raw_text=f"{item} {raw_num}",
                        item=item,
                        category="income" if kind == "income" else extra,
                        amount=Decimal(raw_num),
                        currency=user.currency,
                        occurred_at=now_utc,
                        created_at=now_utc,
                    )
                else:
                    entry = LogEntry(
                        user_id=user.id,
                        kind="habit",
                        raw_text=f"{item} {raw_num}",
                        item=item,
                        category="habits",
                        value=float(raw_num),
                        unit=extra or "count",
                        occurred_at=now_utc,
                        created_at=now_utc,
                    )
                created = await self.repo.create_entries([entry])
                return BotReply(
                    chat_id=int(chat_id),
                    text=f"Logged #{created[0].id}: {self._format_entry_brief(created[0])}",
                    callback_query_id=cb_id,
                    callback_toast="Logged!",
                    reply_markup=self._build_log_markup(created),
                )

        if data == "delme:confirm":
            await self.repo.delete_user_account(user.id)
            return BotReply(
                chat_id=int(chat_id),
                text="All your Blip data has been permanently deleted. Send /start anytime to begin fresh.",
                callback_query_id=cb_id,
                callback_toast="Data deleted",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup={"inline_keyboard": []},
            )

        if data == "delme:cancel":
            return BotReply(
                chat_id=int(chat_id),
                text="Cancelled — your data is safe.",
                callback_query_id=cb_id,
                callback_toast="Cancelled",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup={"inline_keyboard": []},
            )

        return BotReply(
            chat_id=int(chat_id),
            text="Action expired.",
            callback_query_id=cb_id,
            callback_toast="Unknown action",
        )

    async def _handle_command(
        self, user: UserProfile, chat_id: int, text: str, now_utc: datetime
    ) -> BotReply:
        assert user.id is not None
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in {"/start", "/help"}:
            return BotReply(chat_id=chat_id, text=HELP_TEXT)

        if cmd in {"/dashboard", "/app"}:
            if not self.miniapp_url:
                return BotReply(
                    chat_id=chat_id,
                    text="Visual dashboard isn't enabled on this local URL yet (requires an HTTPS URL).",
                )
            return BotReply(
                chat_id=chat_id,
                text="Open your private Blip dashboard for charts, your 30-day heatmap, log editor, and goals:",
                reply_markup={
                    "inline_keyboard": [
                        [
                            {
                                "text": "📊 Open Dashboard",
                                "web_app": {"url": self.miniapp_url},
                            }
                        ]
                    ]
                },
            )

        if cmd == "/today":
            local_today, start_utc, end_utc = get_day_bounds_utc(now_utc, user.timezone)
            entries = await self.repo.list_entries_between(user.id, start_utc, end_utc)
            all_entries = await self.repo.list_all_entries_for_user(user.id)
            streaks = compute_habit_streaks(all_entries, user.timezone, now_utc)
            return BotReply(
                chat_id=chat_id,
                text=self._append_streaks(
                    format_today_snapshot(entries, user, local_today), streaks
                ),
            )

        if cmd in {"/week", "/summary"}:
            summary = await build_weekly_summary(self.repo, user, reference_utc=now_utc)
            return BotReply(chat_id=chat_id, text=format_weekly_summary(summary))

        if cmd in {"/month", "/monthly"}:
            summary = await build_monthly_summary(self.repo, user, reference_utc=now_utc)
            return BotReply(chat_id=chat_id, text=format_monthly_summary(summary))

        if cmd in {"/goal", "/goals"}:
            return await self._handle_goal_command(user, chat_id, arg)

        if cmd == "/recurring":
            return await self._handle_recurring_command(user, chat_id, arg, now_utc)

        if cmd in {"/alias", "/aliases"}:
            return await self._handle_alias_command(user, chat_id, arg)

        if cmd == "/quick":
            return await self._handle_quick_command(user, chat_id)

        if cmd == "/wrapped":
            return await self._handle_wrapped_command(user, chat_id, now_utc)

        if cmd == "/upi":
            if not arg:
                existing = (await self.repo.get_upi_profiles([user.telegram_user_id])).get(
                    user.telegram_user_id
                )
                if existing:
                    return BotReply(
                        chat_id=chat_id,
                        text=f"Your saved UPI ID: {existing.upi_id}\nUpdate with /upi name@bank",
                    )
                return BotReply(
                    chat_id=chat_id,
                    text="Usage: /upi name@okicici (used for GPay/PhonePe QR in group splits)",
                )
            if not is_valid_upi_id(arg):
                return BotReply(
                    chat_id=chat_id,
                    text="Invalid UPI ID format. Example: /upi name@okicici",
                )
            name = user.first_name or user.username or "Member"
            await self.repo.upsert_upi_profile(user.telegram_user_id, arg, name)
            return BotReply(
                chat_id=chat_id,
                text=f"Saved UPI ID: {arg.strip()} ✅\nYour groups will now show Pay & QR buttons.",
            )

        if cmd == "/export":
            entries = await self.repo.list_all_entries_for_user(user.id)
            if not entries:
                return BotReply(chat_id=chat_id, text="Nothing to export yet.")
            tags_by_entry = await self.repo.list_tags_for_entries(
                [e.id for e in entries if e.id is not None]
            )
            csv_bytes = build_entries_csv(entries, user.timezone, tags_by_entry=tags_by_entry)
            stamp = now_utc.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%d")
            return BotReply(
                chat_id=chat_id,
                text=f"Exported {len(entries)} entries.",
                document_bytes=csv_bytes,
                document_filename=f"blip-export-{stamp}.csv",
            )

        if cmd == "/undo":
            deleted = await self.repo.delete_last_entry(user.id)
            if deleted is None:
                return BotReply(chat_id=chat_id, text="Nothing to undo.")
            return BotReply(
                chat_id=chat_id,
                text=f"Removed #{deleted.id}: {self._format_entry_brief(deleted)}",
            )

        if cmd == "/delete":
            if not arg.isdigit():
                return BotReply(chat_id=chat_id, text="Usage: /delete <id> (see IDs via /today)")
            deleted = await self.repo.delete_entry_by_id(user.id, int(arg))
            if deleted is None:
                return BotReply(chat_id=chat_id, text=f"Entry #{arg} not found.")
            return BotReply(
                chat_id=chat_id,
                text=f"Removed #{deleted.id}: {self._format_entry_brief(deleted)}",
            )

        if cmd == "/budget":
            return await self._handle_budget_command(user, chat_id, arg)

        if cmd == "/currency":
            if not arg or len(arg) > 5 or not arg.isalpha():
                return BotReply(
                    chat_id=chat_id,
                    text=f"Current currency: {user.currency}\nUsage: /currency INR (or USD, EUR, GBP)",
                )
            code = arg.upper()
            await self.repo.update_user_settings(user.id, currency=code)
            return BotReply(chat_id=chat_id, text=f"Default currency set to {code}.")

        if cmd in {"/tz", "/timezone"}:
            if not arg:
                return BotReply(
                    chat_id=chat_id,
                    text=f"Current timezone: {user.timezone}\nUsage: /tz Asia/Kolkata",
                )
            try:
                ZoneInfo(arg)
            except ZoneInfoNotFoundError:
                return BotReply(
                    chat_id=chat_id,
                    text=f"Unknown timezone '{arg}'. Try e.g. Asia/Kolkata or America/New_York.",
                )
            await self.repo.update_user_settings(user.id, timezone=arg)
            return BotReply(chat_id=chat_id, text=f"Timezone set to {arg}.")

        if cmd == "/digest":
            if arg.lower() in {"on", "true", "enable"}:
                await self.repo.update_user_settings(user.id, summary_enabled=True)
                return BotReply(chat_id=chat_id, text="Sunday summary enabled.")
            if arg.lower() in {"off", "false", "disable"}:
                await self.repo.update_user_settings(user.id, summary_enabled=False)
                return BotReply(
                    chat_id=chat_id,
                    text="Sunday summary paused. Run /digest on anytime to resume.",
                )
            state = "on" if user.summary_enabled else "off"
            return BotReply(
                chat_id=chat_id,
                text=f"Sunday summary is {state}. Use /digest on or /digest off.",
            )

        if cmd == "/nudge":
            if arg.lower() in {"on", "true", "enable"}:
                await self.repo.update_user_settings(user.id, nudge_enabled=True)
                return BotReply(
                    chat_id=chat_id,
                    text=f"Evening nudge enabled ({user.nudge_hour_local:02d}:00 local, only if nothing is logged).",
                )
            if arg.lower() in {"off", "false", "disable"}:
                await self.repo.update_user_settings(user.id, nudge_enabled=False)
                return BotReply(
                    chat_id=chat_id,
                    text="Evening nudge paused. Send /nudge on anytime to resume.",
                )
            if arg.isdigit():
                hour = int(arg)
                if 0 <= hour <= 23:
                    await self.repo.update_user_settings(
                        user.id, nudge_enabled=True, nudge_hour_local=hour
                    )
                    return BotReply(
                        chat_id=chat_id,
                        text=f"Evening nudge set to {hour:02d}:00 ({user.timezone}).",
                    )
                return BotReply(chat_id=chat_id, text="Pick an hour from 0 to 23, e.g. /nudge 21")
            state = "on" if user.nudge_enabled else "off"
            return BotReply(
                chat_id=chat_id,
                text=(
                    f"Evening nudge is {state} at {user.nudge_hour_local:02d}:00 ({user.timezone}).\n"
                    "Use /nudge on, /nudge off, or /nudge 20."
                ),
            )

        if cmd == "/deletedata":
            return BotReply(
                chat_id=chat_id,
                text=(
                    "This will permanently delete your account, all logged entries, "
                    "habit goals, recurring rules, and aliases. Are you sure?"
                ),
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "🗑 Yes, delete everything", "callback_data": "delme:confirm"},
                            {"text": "Cancel", "callback_data": "delme:cancel"},
                        ]
                    ]
                },
            )

        return BotReply(
            chat_id=chat_id,
            text=f"Unknown command '{cmd}'. Send /help to see commands.",
        )

    async def _handle_log_message(
        self, user: UserProfile, chat_id: int, text: str, reference_utc: datetime
    ) -> BotReply:
        assert user.id is not None

        # Answer plain-English questions about logged data before attempting to log
        query_answer = await answer_natural_query(self.repo, user, text, reference_utc)
        if query_answer is not None:
            return BotReply(chat_id=chat_id, text=query_answer)

        # Check for retroactive date phrases and #hashtags before parsing
        text_no_tags, tags = extract_tags(text)
        date_info = extract_relative_date(text_no_tags, reference_utc, user.timezone)
        parsed_result = await self.parser.parse(
            date_info.cleaned_text, default_currency=user.currency
        )
        if not parsed_result.entries:
            return BotReply(
                chat_id=chat_id,
                text=(
                    "Couldn't log that yet.\n"
                    'Try short notes like: "auto 140 #commute", "gym 45m", "salary 60000", or "yesterday dinner 420".'
                ),
            )

        # Apply user-defined aliases to parsed entries (works for both rules & LLM)
        user_aliases = await self.repo.list_user_aliases(user.id)
        alias_map = {a.alias_key: a.category for a in user_aliases}
        if alias_map:
            for p in parsed_result.entries:
                if p.kind != "expense":
                    continue
                if p.item in alias_map:
                    p.category = alias_map[p.item]
                else:
                    for token in p.item.split():
                        if token in alias_map:
                            p.category = alias_map[token]
                            break

        # Compute weekly/category spending before insert so we only alert when crossing 80% or 100%
        added_expense = sum(
            (
                convert_amount(p.amount, p.currency or user.currency, user.currency)
                for p in parsed_result.entries
                if p.kind == "expense" and p.amount is not None
            ),
            Decimal("0"),
        )
        prev_week_total = Decimal("0")
        if user.weekly_budget and user.weekly_budget > 0 and added_expense > 0:
            _, _, wk_start_utc, wk_end_utc = get_week_bounds_utc(
                date_info.occurred_at, user.timezone
            )
            wk_entries = await self.repo.list_entries_between(
                user.id, wk_start_utc, wk_end_utc
            )
            prev_week_total = sum(
                (
                    convert_amount(e.amount, e.currency, user.currency)
                    for e in wk_entries
                    if e.kind == "expense" and e.amount is not None
                ),
                Decimal("0"),
            )

        cat_alerts: list[str] = []
        if added_expense > 0:
            cat_budgets = await self.repo.list_category_budgets(user.id)
            if cat_budgets:
                added_by_cat: dict[str, Decimal] = {}
                for p in parsed_result.entries:
                    if p.kind == "expense" and p.amount is not None:
                        added_by_cat[p.category] = added_by_cat.get(p.category, Decimal("0")) + convert_amount(
                            p.amount, p.currency or user.currency, user.currency
                        )
                for cb in cat_budgets:
                    add_c = added_by_cat.get(cb.category, Decimal("0"))
                    if add_c <= 0 or cb.limit_amount <= 0:
                        continue
                    if cb.period == "week":
                        _, _, s_utc, e_utc = get_week_bounds_utc(date_info.occurred_at, user.timezone)
                    else:
                        _, _, _, s_utc, e_utc = get_month_bounds_utc(date_info.occurred_at, user.timezone)
                    period_entries = await self.repo.list_entries_between(user.id, s_utc, e_utc)
                    prev_c = sum(
                        (
                            convert_amount(e.amount, e.currency, user.currency)
                            for e in period_entries
                            if e.kind == "expense" and e.category == cb.category and e.amount is not None
                        ),
                        Decimal("0"),
                    )
                    new_c = prev_c + add_c
                    pp = (prev_c / cb.limit_amount) * 100
                    np = (new_c / cb.limit_amount) * 100
                    if pp < 100 <= np:
                        cat_alerts.append(
                            f"⚠️ Over {cb.category} {cb.period}ly budget: "
                            f"{format_currency(new_c, user.currency)} / {format_currency(cb.limit_amount, user.currency)} ({np:.0f}%)"
                        )
                    elif pp < 80 <= np:
                        cat_alerts.append(
                            f"Heads up: {cb.category} at {np:.0f}% of {cb.period}ly budget "
                            f"({format_currency(new_c, user.currency)} / {format_currency(cb.limit_amount, user.currency)})"
                        )

        now = datetime.now(timezone.utc)
        to_create = [
            LogEntry(
                user_id=user.id,
                kind=p.kind,
                raw_text=text,
                item=p.item,
                category=p.category,
                amount=p.amount,
                currency=p.currency or user.currency,
                value=p.value,
                unit=p.unit,
                parser_source=p.parser_source,
                confidence=p.confidence,
                occurred_at=date_info.occurred_at,
                created_at=now,
            )
            for p in parsed_result.entries
        ]
        created = await self.repo.create_entries(to_create)
        if tags:
            for e in created:
                if e.id is not None:
                    await self.repo.add_entry_tags(user.id, e.id, tags)

        date_tag = f" ({date_info.date_label})" if date_info.date_label else ""
        tags_str = f" [{' '.join('#' + t for t in tags)}]" if tags else ""
        lines = []
        for entry in created:
            fx_note = ""
            if entry.kind in {"expense", "income"} and entry.amount is not None and entry.currency.upper() != user.currency.upper():
                conv = convert_amount(entry.amount, entry.currency, user.currency)
                fx_note = f" ≈ {format_currency(conv, user.currency)}"
            lines.append(
                f"Logged #{entry.id}{date_tag}: {self._format_entry_brief(entry)}{fx_note}{tags_str}"
            )
        if parsed_result.unparsed_segments:
            skipped = ", ".join(parsed_result.unparsed_segments)
            lines.append(f"Skipped: {skipped}")

        alert_line = self._budget_alert_line(user, prev_week_total, added_expense)
        if alert_line:
            lines.append(alert_line)
        lines.extend(cat_alerts)

        return BotReply(
            chat_id=chat_id,
            text="\n".join(lines),
            reply_markup=self._build_log_markup(created),
        )

    @staticmethod
    def _build_log_markup(created: list[LogEntry]) -> dict[str, Any]:
        id_csv = ",".join(str(e.id) for e in created if e.id is not None)
        row: list[dict[str, str]] = [
            {"text": "↩ Undo", "callback_data": f"undo:{id_csv}"},
        ]
        # Offer one-tap Category switcher on single expense logs
        if len(created) == 1 and created[0].kind == "expense" and created[0].id is not None:
            row.append({"text": "🏷 Category", "callback_data": f"catmenu:{created[0].id}"})
        row.append({"text": "📅 Today", "callback_data": "view:today"})
        return {"inline_keyboard": [row]}

    @staticmethod
    def _append_streaks(base_text: str, streaks: dict[str, int]) -> str:
        active = sorted(
            ((item, days) for item, days in streaks.items() if days >= 2),
            key=lambda kv: (-kv[1], kv[0]),
        )
        if not active:
            return base_text
        streak_str = ", ".join(f"{item} {days}d" for item, days in active[:4])
        return f"{base_text}\nStreaks: {streak_str} 🔥"

    async def _handle_goal_command(
        self, user: UserProfile, chat_id: int, arg: str
    ) -> BotReply:
        assert user.id is not None
        if not arg:
            goals = await self.repo.list_habit_goals(user.id)
            if not goals:
                return BotReply(
                    chat_id=chat_id,
                    text=(
                        "No habit goals set yet.\n"
                        "Examples:\n"
                        "• /goal gym 4x/wk\n"
                        "• /goal walk 7000/day"
                    ),
                )
            lines = ["Habit goals:"]
            for g in goals:
                if g.period == "week":
                    lines.append(f"• {g.item}: {int(round(g.target_value))}x/week")
                else:
                    unit_part = f" {g.unit}" if g.unit else ""
                    lines.append(f"• {g.item}: {format_number(g.target_value)}{unit_part}/day")
            lines.append("Remove with /goal off <habit>")
            return BotReply(chat_id=chat_id, text="\n".join(lines))

        lower = arg.lower()
        if lower.startswith(("off ", "delete ", "remove ")):
            item = arg.split(maxsplit=1)[1].strip().lower()
            ok = await self.repo.delete_habit_goal(user.id, item)
            msg = f"Removed goal for {item}." if ok else f"No goal found for {item}."
            return BotReply(chat_id=chat_id, text=msg)

        match = _GOAL_RE.match(arg.strip())
        if not match:
            return BotReply(
                chat_id=chat_id,
                text="Usage: /goal gym 4x/wk or /goal walk 7000/day (or /goal off gym)",
            )
        item = match.group("item").strip().lower()
        target = float(match.group("target").replace(",", ""))
        unit = match.group("unit")
        if unit and unit.lower() in {"x", "times", "days"}:
            unit = None
        raw_period = match.group("period").lower()
        period = "week" if raw_period.startswith("w") else "day"
        if target <= 0 or (period == "week" and target > 7):
            return BotReply(
                chat_id=chat_id,
                text="Weekly goals must be 1–7 days/week; daily goals must be positive.",
            )
        goal = await self.repo.upsert_habit_goal(user.id, item, target, period, unit=unit)
        if goal.period == "week":
            desc = f"{int(round(goal.target_value))}x/week"
        else:
            unit_str = f" {goal.unit}" if goal.unit else ""
            desc = f"{format_number(goal.target_value)}{unit_str}/day"
        return BotReply(chat_id=chat_id, text=f"Goal saved: {goal.item} · {desc}")

    async def _handle_recurring_command(
        self, user: UserProfile, chat_id: int, arg: str, now_utc: datetime
    ) -> BotReply:
        assert user.id is not None
        if not arg:
            rules = await self.repo.list_recurring_rules(user_id=user.id, active_only=True)
            if not rules:
                return BotReply(
                    chat_id=chat_id,
                    text=(
                        "No recurring rules yet.\n"
                        "Examples:\n"
                        "• /recurring rent 18000 on 1st\n"
                        "• /recurring spotify 119 monthly\n"
                        "• /recurring gym 45m daily"
                    ),
                )
            lines = ["Recurring logs:"]
            lines.extend(f"• {format_recurring_rule(r)}" for r in rules)
            lines.append("Remove with /recurring off <id>")
            return BotReply(chat_id=chat_id, text="\n".join(lines))

        lower = arg.lower()
        if lower.startswith(("off ", "delete ", "remove ")):
            raw_id = arg.split(maxsplit=1)[1].strip()
            if not raw_id.isdigit():
                return BotReply(chat_id=chat_id, text="Usage: /recurring off <id>")
            deleted = await self.repo.delete_recurring_rule(user.id, int(raw_id))
            if deleted is None:
                return BotReply(chat_id=chat_id, text=f"Recurring rule #{raw_id} not found.")
            return BotReply(
                chat_id=chat_id,
                text=f"Removed recurring rule #{deleted.id}: {deleted.item}",
            )

        spec = arg
        if lower.startswith("add "):
            spec = arg[4:].strip()

        rule = await parse_recurring_spec(spec, self.parser, user, now_utc)
        if rule is None:
            return BotReply(
                chat_id=chat_id,
                text=(
                    "Couldn't parse that recurring rule.\n"
                    "Try: /recurring rent 18000 on 1st  or  /recurring spotify 119 monthly"
                ),
            )

        # Apply user alias if present
        aliases = {a.alias_key: a.category for a in await self.repo.list_user_aliases(user.id)}
        if rule.item in aliases:
            rule.category = aliases[rule.item]

        created = await self.repo.create_recurring_rule(rule)
        return BotReply(
            chat_id=chat_id,
            text=f"Saved recurring rule {format_recurring_rule(created)}",
        )

    async def _handle_alias_command(
        self, user: UserProfile, chat_id: int, arg: str
    ) -> BotReply:
        assert user.id is not None
        if not arg:
            aliases = await self.repo.list_user_aliases(user.id)
            if not aliases:
                return BotReply(
                    chat_id=chat_id,
                    text=(
                        "No personal aliases yet.\n"
                        "Examples:\n"
                        "• /alias canteen -> food\n"
                        "• /alias metro -> transport"
                    ),
                )
            lines = ["Your aliases:"]
            lines.extend(f"• {a.alias_key} → {a.category}" for a in aliases)
            lines.append("Remove with /alias off <keyword>")
            return BotReply(chat_id=chat_id, text="\n".join(lines))

        lower = arg.lower()
        if lower.startswith(("off ", "delete ", "remove ")):
            key = arg.split(maxsplit=1)[1].strip().lower()
            ok = await self.repo.delete_user_alias(user.id, key)
            msg = f"Removed alias '{key}'." if ok else f"Alias '{key}' not found."
            return BotReply(chat_id=chat_id, text=msg)

        match = _ALIAS_RE.match(arg.strip())
        if not match:
            return BotReply(
                chat_id=chat_id,
                text="Usage: /alias canteen -> food (or /alias off canteen)",
            )
        alias_key = match.group("key").strip().lower()
        category = match.group("cat").strip().lower()
        saved = await self.repo.upsert_user_alias(user.id, alias_key, category)
        return BotReply(
            chat_id=chat_id,
            text=f"Saved alias: {saved.alias_key} → {saved.category}",
        )

    @staticmethod
    def _budget_alert_line(
        user: UserProfile, prev_total: Decimal, added: Decimal
    ) -> str | None:
        budget = user.weekly_budget
        if not budget or budget <= 0 or added <= 0:
            return None
        new_total = prev_total + added
        prev_pct = (prev_total / budget) * 100
        new_pct = (new_total / budget) * 100

        if prev_pct < 100 <= new_pct:
            return (
                f"⚠️ Over budget: {format_currency(new_total, user.currency)} / "
                f"{format_currency(budget, user.currency)} ({new_pct:.0f}%)"
            )
        if prev_pct < 80 <= new_pct:
            return (
                f"Heads up: {format_currency(new_total, user.currency)} / "
                f"{format_currency(budget, user.currency)} ({new_pct:.0f}% of weekly budget)"
            )
        return None

    async def _handle_budget_command(
        self, user: UserProfile, chat_id: int, arg: str
    ) -> BotReply:
        assert user.id is not None
        if not arg:
            current = (
                format_currency(user.weekly_budget, user.currency)
                if user.weekly_budget is not None
                else "not set"
            )
            cat_budgets = await self.repo.list_category_budgets(user.id)
            lines = [f"Weekly budget: {current}"]
            if cat_budgets:
                lines.append("Category budgets:")
                for cb in cat_budgets:
                    lines.append(
                        f"• {cb.category}: {format_currency(cb.limit_amount, user.currency)}/{cb.period}"
                    )
            lines.append("Set: /budget 5000  or  /budget food 4000  or  /budget food off")
            return BotReply(chat_id=chat_id, text="\n".join(lines))

        parts = arg.split()
        if len(parts) == 1:
            token = parts[0].lower()
            if token in {"off", "none", "clear"}:
                await self.repo.update_user_settings(user.id, weekly_budget=None)
                return BotReply(chat_id=chat_id, text="Weekly budget cleared.")
            try:
                budget = Decimal(token.replace(",", ""))
                if budget <= 0:
                    raise InvalidOperation
            except InvalidOperation:
                return BotReply(
                    chat_id=chat_id,
                    text="Enter a positive number, e.g. /budget 5000 or /budget food 4000",
                )
            await self.repo.update_user_settings(user.id, weekly_budget=budget)
            return BotReply(
                chat_id=chat_id,
                text=f"Weekly budget set to {format_currency(budget, user.currency)}.",
            )

        # Category budget: /budget <cat> <amount|off> [week|month]
        cat = parts[0].lower()
        val_tok = parts[1].lower()
        if val_tok in {"off", "none", "clear", "delete"}:
            ok = await self.repo.delete_category_budget(user.id, cat)
            msg = f"Removed {cat} budget." if ok else f"No budget set for {cat}."
            return BotReply(chat_id=chat_id, text=msg)
        period = "week" if (len(parts) >= 3 and parts[2].lower().startswith("w")) else "month"
        try:
            limit_amt = Decimal(val_tok.replace(",", ""))
            if limit_amt <= 0:
                raise InvalidOperation
        except InvalidOperation:
            return BotReply(
                chat_id=chat_id,
                text="Usage: /budget food 4000 (or /budget food 1000 week, or /budget food off)",
            )
        saved = await self.repo.upsert_category_budget(user.id, cat, limit_amt, period=period)
        return BotReply(
            chat_id=chat_id,
            text=f"Saved {saved.category} budget: {format_currency(saved.limit_amount, user.currency)}/{saved.period}",
        )

    async def _handle_quick_command(self, user: UserProfile, chat_id: int) -> BotReply:
        assert user.id is not None
        entries = await self.repo.list_all_entries_for_user(user.id)
        if not entries:
            return BotReply(
                chat_id=chat_id,
                text="Log a few items first and /quick will turn your top 3 into one-tap buttons!",
            )
        counts: Counter[tuple[str, str]] = Counter()
        latest_sample: dict[tuple[str, str], LogEntry] = {}
        for e in entries:
            key = (e.item, e.kind)
            counts[key] += 1
            latest_sample[key] = e

        kb: list[list[dict[str, str]]] = []
        for (item, kind), _cnt in counts.most_common(3):
            sample = latest_sample[(item, kind)]
            if kind in {"expense", "income"} and sample.amount is not None:
                amt_str = str(sample.amount)
                label = f"{item} {format_currency(sample.amount, user.currency)}"
                cb = f"qlog:{item[:20]}:{kind}:{amt_str}:{sample.category[:16]}"
            else:
                val = sample.value if sample.value is not None else 1.0
                unit = sample.unit or "count"
                label = f"{item} {format_number(val)} {unit}" if unit != "count" else item
                cb = f"qlog:{item[:20]}:habit:{val}:{unit[:12]}"
            kb.append([{"text": f"⚡ {label}", "callback_data": cb[:64]}])

        return BotReply(
            chat_id=chat_id,
            text="Tap to log instantly:",
            reply_markup={"inline_keyboard": kb},
        )

    async def _handle_wrapped_command(
        self, user: UserProfile, chat_id: int, now_utc: datetime
    ) -> BotReply:
        mo = await build_monthly_summary(self.repo, user, reference_utc=now_utc)
        month_label = datetime(mo.year, mo.month, 1).strftime("%B %Y")
        lines = [
            f"✨ {user.first_name or 'Your'} Blip Wrapped — {month_label}",
            f"Total spent: {format_currency(mo.total_spent, mo.currency)} ({mo.expense_count} logs)",
        ]
        if mo.total_income > 0:
            net = mo.total_income - mo.total_spent
            rate = round(float((net / mo.total_income) * Decimal("100")))
            lines.append(f"Income: {format_currency(mo.total_income, mo.currency)} · Saved {rate}%")
        if mo.categories:
            top = mo.categories[0]
            lines.append(f"Top category: {top.category} ({int(round(top.share_pct))}%)")
        if mo.habits:
            best = max(mo.habits, key=lambda h: h.days_active)
            lines.append(f"Top habit: {best.item} ({best.days_active}/{mo.days_in_month} days)")
        if mo.coach_tip:
            lines.append(f"Coach: {mo.coach_tip}")

        markup = None
        if self.public_base_url:
            from urllib.parse import urlencode

            params = {
                "name": user.first_name or "You",
                "month": month_label,
                "spent": format_currency(mo.total_spent, mo.currency),
                "logs": str(mo.expense_count),
                "top_cat": f"{mo.categories[0].category} ({int(round(mo.categories[0].share_pct))}%)" if mo.categories else "—",
                "top_habit": f"{max(mo.habits, key=lambda h: h.days_active).item} ({max(mo.habits, key=lambda h: h.days_active).days_active}d)" if mo.habits else "—",
                "tip": mo.coach_tip or "Keep showing up one text at a time!",
            }
            card_url = f"{self.public_base_url}/wrapped?{urlencode(params)}"
            markup = {
                "inline_keyboard": [
                    [{"text": "🎨 Download Shareable Card", "url": card_url}]
                ]
            }
        return BotReply(chat_id=chat_id, text="\n".join(lines), reply_markup=markup)

    async def _handle_voice_message(
        self, user: UserProfile, chat_id: int, message: dict[str, Any], occurred_at: datetime
    ) -> BotReply:
        if self.media_parser is None or not self.media_parser.is_enabled or self.tg_client is None:
            return BotReply(
                chat_id=chat_id,
                text="Voice logging needs an AI provider with audio support configured. Type a quick note like 'auto 140' instead!",
            )
        voice = message.get("voice") or message.get("audio") or {}
        file_id = voice.get("file_id")
        if not file_id:
            return BotReply(chat_id=chat_id, text="Could not read that voice note.")
        try:
            audio_bytes, file_path = await self.tg_client.get_file_bytes(str(file_id))
            mime = str(voice.get("mime_type") or "audio/ogg")
            transcript = await self.media_parser.transcribe_voice_note(
                audio_bytes, filename=file_path.split("/")[-1] or "voice.ogg", mime_type=mime
            )
        except Exception:
            transcript = None
        if not transcript:
            return BotReply(
                chat_id=chat_id,
                text="Couldn't transcribe that voice note right now (check if your AI model supports audio). Try texting it!",
            )
        reply = await self._handle_log_message(user, chat_id, transcript, occurred_at)
        reply.text = f'🎤 "{transcript}"\n{reply.text}'
        return reply

    async def _handle_photo_message(
        self, user: UserProfile, chat_id: int, message: dict[str, Any], occurred_at: datetime
    ) -> BotReply:
        assert user.id is not None
        if self.media_parser is None or not self.media_parser.is_enabled or self.tg_client is None:
            return BotReply(
                chat_id=chat_id,
                text="Receipt & GPay screenshot scanning requires a vision-capable AI key. Try texting 'dinner 420' instead!",
            )
        photos = message.get("photo")
        if isinstance(photos, list) and photos:
            file_id = photos[-1].get("file_id")
            mime = "image/jpeg"
        else:
            doc = message.get("document") or {}
            file_id = doc.get("file_id")
            mime = str(doc.get("mime_type") or "image/jpeg")
        if not file_id:
            return BotReply(chat_id=chat_id, text="Could not read that image.")
        try:
            img_bytes, _ = await self.tg_client.get_file_bytes(str(file_id))
            proposed = await self.media_parser.extract_receipt_entry(
                img_bytes, mime_type=mime, default_currency=user.currency
            )
        except Exception:
            proposed = None
        if proposed is None or proposed.amount is None:
            return BotReply(
                chat_id=chat_id,
                text="Couldn't spot a payment amount on that screenshot. Try texting it directly!",
            )
        token = secrets.token_hex(6)
        pending = PendingMediaLog(
            user_id=user.id,
            token=token,
            kind=proposed.kind,
            item=proposed.item,
            category=proposed.category,
            raw_text=message.get("caption") or f"receipt: {proposed.item} {proposed.amount}",
            amount=proposed.amount,
            currency=proposed.currency or user.currency,
            occurred_at=occurred_at,
        )
        await self.repo.save_pending_media_log(pending)
        amt_str = format_currency(proposed.amount, proposed.currency or user.currency)
        sign = "+" if proposed.kind == "income" else ""
        return BotReply(
            chat_id=chat_id,
            text=f"Found from screenshot:\n• {proposed.item}: {sign}{amt_str} ({proposed.category})\nLog this?",
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "✅ Log it", "callback_data": f"ocrlog:{token}"},
                        {"text": "✕ Skip", "callback_data": f"ocrskip:{token}"},
                    ]
                ]
            },
        )

    @staticmethod
    def _format_entry_brief(entry: LogEntry) -> str:
        if entry.kind == "income" and entry.amount is not None:
            amt = format_currency(entry.amount, entry.currency)
            return f"{entry.item} · +{amt} (income)"
        if entry.kind == "expense" and entry.amount is not None:
            amt = format_currency(entry.amount, entry.currency)
            return f"{entry.item} · {amt} ({entry.category})"
        if entry.value is not None and entry.unit and entry.unit != "count":
            return f"{entry.item} · {format_number(entry.value)} {entry.unit} ({entry.category})"
        return f"{entry.item} · done ({entry.category})"
