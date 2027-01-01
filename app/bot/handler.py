from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.bot.group_handler import GroupBotHandler
from app.db.repository_protocol import TrackerRepository
from app.domain.models import LogEntry, UserProfile
from app.parser.dates import extract_relative_date
from app.parser.hybrid import HybridParser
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

HELP_TEXT = """Blip — just text what happened:
• auto 140
• gym 45m
• walk 5200
• yesterday dinner 420
• how much did I spend on food this month?

Commands:
/dashboard — open your visual Mini App dashboard
/today — today's spending & habits
/week — this week's summary preview
/month — monthly spending & habits recap
/goal gym 4x/wk — set weekly/daily habit goal
/recurring rent 18000 on 1st — auto-log fixed items
/alias canteen -> food — custom category shorthand
/export — download all logs as CSV
/undo — remove the last logged entry
/delete <id> — remove a specific entry
/budget <amount|off> — set weekly spending budget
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
    ) -> None:
        self.repo = repo
        self.parser = parser
        self.default_timezone = default_timezone
        self.default_currency = default_currency
        self.miniapp_url = miniapp_url.strip()
        self.group_handler = GroupBotHandler(
            repo=repo,
            parser=parser,
            default_timezone=default_timezone,
            default_currency=default_currency,
            bot_username=bot_username,
            miniapp_url=self.miniapp_url,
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
            if self._is_group_chat(cb_chat) or str(cb_data).startswith(("grpundo:", "grpreset:")):
                return await self.group_handler.handle_group_callback(callback, BotReply)
            return await self._handle_callback_query(callback)

        message = update.get("message")
        if not isinstance(message, dict):
            return None

        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            return None

        chat = message.get("chat") or {}
        if self._is_group_chat(chat):
            return await self.group_handler.handle_group_message(message, BotReply)

        from_user = message.get("from") or {}
        chat_id = chat.get("id")
        telegram_user_id = from_user.get("id") or chat_id
        if chat_id is None or telegram_user_id is None:
            return None

        user = await self.repo.upsert_user(
            telegram_user_id=int(telegram_user_id),
            chat_id=int(chat_id),
            username=from_user.get("username"),
            first_name=from_user.get("first_name"),
            default_timezone=self.default_timezone,
            default_currency=self.default_currency,
        )

        msg_ts = message.get("date")
        occurred_at = (
            datetime.fromtimestamp(int(msg_ts), tz=timezone.utc)
            if isinstance(msg_ts, (int, float))
            else datetime.now(timezone.utc)
        )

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

        if cmd == "/export":
            entries = await self.repo.list_all_entries_for_user(user.id)
            if not entries:
                return BotReply(chat_id=chat_id, text="Nothing to export yet.")
            csv_bytes = build_entries_csv(entries, user.timezone)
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
            if not arg:
                current = (
                    format_currency(user.weekly_budget, user.currency)
                    if user.weekly_budget is not None
                    else "not set"
                )
                return BotReply(
                    chat_id=chat_id,
                    text=f"Weekly budget: {current}\nSet with /budget 5000 or /budget off",
                )
            if arg.lower() in {"off", "none", "clear"}:
                await self.repo.update_user_settings(user.id, weekly_budget=None)
                return BotReply(chat_id=chat_id, text="Weekly budget cleared.")
            try:
                budget = Decimal(arg.replace(",", ""))
                if budget <= 0:
                    raise InvalidOperation
            except InvalidOperation:
                return BotReply(
                    chat_id=chat_id,
                    text="Enter a positive number, e.g. /budget 5000",
                )
            await self.repo.update_user_settings(user.id, weekly_budget=budget)
            return BotReply(
                chat_id=chat_id,
                text=f"Weekly budget set to {format_currency(budget, user.currency)}.",
            )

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

        # Check for retroactive date phrases (e.g. "yesterday auto 180", "gym 45m mon")
        date_info = extract_relative_date(text, reference_utc, user.timezone)
        parsed_result = await self.parser.parse(
            date_info.cleaned_text, default_currency=user.currency
        )
        if not parsed_result.entries:
            return BotReply(
                chat_id=chat_id,
                text=(
                    "Couldn't log that yet.\n"
                    'Try short notes like: "auto 140", "gym 45m", or "yesterday dinner 420".'
                ),
            )

        # Apply user-defined aliases to parsed entries (works for both rules & LLM)
        user_aliases = await self.repo.list_user_aliases(user.id)
        alias_map = {a.alias_key: a.category for a in user_aliases}
        if alias_map:
            for p in parsed_result.entries:
                if p.item in alias_map:
                    p.category = alias_map[p.item]
                else:
                    for token in p.item.split():
                        if token in alias_map:
                            p.category = alias_map[token]
                            break

        # Compute weekly spending before insert so we only alert when crossing 80% or 100%
        added_expense = sum(
            (p.amount for p in parsed_result.entries if p.kind == "expense" and p.amount is not None),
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
                (e.amount for e in wk_entries if e.kind == "expense" and e.amount is not None),
                Decimal("0"),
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

        date_tag = f" ({date_info.date_label})" if date_info.date_label else ""
        lines = [
            f"Logged #{entry.id}{date_tag}: {self._format_entry_brief(entry)}"
            for entry in created
        ]
        if parsed_result.unparsed_segments:
            skipped = ", ".join(parsed_result.unparsed_segments)
            lines.append(f"Skipped: {skipped}")

        alert_line = self._budget_alert_line(user, prev_week_total, added_expense)
        if alert_line:
            lines.append(alert_line)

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

    @staticmethod
    def _format_entry_brief(entry: LogEntry) -> str:
        if entry.kind == "expense" and entry.amount is not None:
            amt = format_currency(entry.amount, entry.currency)
            return f"{entry.item} · {amt} ({entry.category})"
        if entry.value is not None and entry.unit and entry.unit != "count":
            return f"{entry.item} · {format_number(entry.value)} {entry.unit} ({entry.category})"
        return f"{entry.item} · done ({entry.category})"
