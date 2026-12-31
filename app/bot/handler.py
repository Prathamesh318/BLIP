from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.db.repository_protocol import TrackerRepository
from app.domain.models import LogEntry, UserProfile
from app.parser.hybrid import HybridParser
from app.summary.service import (
    build_weekly_summary,
    format_currency,
    format_number,
    format_today_snapshot,
    format_weekly_summary,
    get_day_bounds_utc,
)

HELP_TEXT = """Micro-Tracker — just text what happened:
• auto 140
• gym 45m
• walk 5200
• coffee 120, read 20 pages

Commands:
/today — today's spending & habits
/week — this week's summary preview
/undo — remove the last logged entry
/delete <id> — remove a specific entry
/budget <amount|off> — set weekly spending budget
/currency <code> — set default currency (INR, USD, EUR, GBP)
/tz <Area/City> — set timezone (e.g. Asia/Kolkata)
/digest <on|off> — toggle Sunday summary"""


@dataclass(slots=True)
class BotReply:
    chat_id: int
    text: str


class TrackerBotHandler:
    """Processes incoming Telegram updates and generates concise replies."""

    def __init__(
        self,
        repo: TrackerRepository,
        parser: HybridParser,
        default_timezone: str = "Asia/Kolkata",
        default_currency: str = "INR",
    ) -> None:
        self.repo = repo
        self.parser = parser
        self.default_timezone = default_timezone
        self.default_currency = default_currency

    async def handle_update(self, update: dict[str, Any]) -> BotReply | None:
        message = update.get("message")
        if not isinstance(message, dict):
            return None

        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            return None

        chat = message.get("chat") or {}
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
            reply_text = await self._handle_command(user, stripped, occurred_at)
        else:
            reply_text = await self._handle_log_message(user, stripped, occurred_at)

        return BotReply(chat_id=int(chat_id), text=reply_text)

    async def _handle_command(
        self, user: UserProfile, text: str, now_utc: datetime
    ) -> str:
        assert user.id is not None
        parts = text.split(maxsplit=1)
        # Handle "/today@MyBotName" syntax from Telegram groups
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in {"/start", "/help"}:
            return HELP_TEXT

        if cmd == "/today":
            local_today, start_utc, end_utc = get_day_bounds_utc(now_utc, user.timezone)
            entries = await self.repo.list_entries_between(user.id, start_utc, end_utc)
            return format_today_snapshot(entries, user, local_today)

        if cmd in {"/week", "/summary"}:
            summary = await build_weekly_summary(self.repo, user, reference_utc=now_utc)
            return format_weekly_summary(summary)

        if cmd == "/undo":
            deleted = await self.repo.delete_last_entry(user.id)
            if deleted is None:
                return "Nothing to undo."
            return f"Removed #{deleted.id}: {self._format_entry_brief(deleted)}"

        if cmd == "/delete":
            if not arg.isdigit():
                return "Usage: /delete <id> (see IDs via /today)"
            deleted = await self.repo.delete_entry_by_id(user.id, int(arg))
            if deleted is None:
                return f"Entry #{arg} not found."
            return f"Removed #{deleted.id}: {self._format_entry_brief(deleted)}"

        if cmd == "/budget":
            if not arg:
                current = (
                    format_currency(user.weekly_budget, user.currency)
                    if user.weekly_budget is not None
                    else "not set"
                )
                return f"Weekly budget: {current}\nSet with /budget 5000 or /budget off"
            if arg.lower() in {"off", "none", "clear"}:
                await self.repo.update_user_settings(user.id, weekly_budget=None)
                return "Weekly budget cleared."
            try:
                budget = Decimal(arg.replace(",", ""))
                if budget <= 0:
                    raise InvalidOperation
            except InvalidOperation:
                return "Enter a positive number, e.g. /budget 5000"
            await self.repo.update_user_settings(user.id, weekly_budget=budget)
            return f"Weekly budget set to {format_currency(budget, user.currency)}."

        if cmd == "/currency":
            if not arg or len(arg) > 5 or not arg.isalpha():
                return f"Current currency: {user.currency}\nUsage: /currency INR (or USD, EUR, GBP)"
            code = arg.upper()
            await self.repo.update_user_settings(user.id, currency=code)
            return f"Default currency set to {code}."

        if cmd in {"/tz", "/timezone"}:
            if not arg:
                return f"Current timezone: {user.timezone}\nUsage: /tz Asia/Kolkata"
            try:
                ZoneInfo(arg)
            except ZoneInfoNotFoundError:
                return f"Unknown timezone '{arg}'. Try e.g. Asia/Kolkata or America/New_York."
            await self.repo.update_user_settings(user.id, timezone=arg)
            return f"Timezone set to {arg}."

        if cmd == "/digest":
            if arg.lower() in {"on", "true", "enable"}:
                await self.repo.update_user_settings(user.id, summary_enabled=True)
                return "Sunday summary enabled."
            if arg.lower() in {"off", "false", "disable"}:
                await self.repo.update_user_settings(user.id, summary_enabled=False)
                return "Sunday summary paused. Run /digest on anytime to resume."
            state = "on" if user.summary_enabled else "off"
            return f"Sunday summary is {state}. Use /digest on or /digest off."

        return f"Unknown command '{cmd}'. Send /help to see commands."

    async def _handle_log_message(
        self, user: UserProfile, text: str, occurred_at: datetime
    ) -> str:
        assert user.id is not None
        parsed_result = await self.parser.parse(text, default_currency=user.currency)
        if not parsed_result.entries:
            return (
                "Couldn't log that yet.\n"
                'Try short notes like: "auto 140", "gym 45m", or "walk 5200".'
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
                occurred_at=occurred_at,
                created_at=now,
            )
            for p in parsed_result.entries
        ]
        created = await self.repo.create_entries(to_create)

        lines = [f"Logged #{entry.id}: {self._format_entry_brief(entry)}" for entry in created]
        if parsed_result.unparsed_segments:
            skipped = ", ".join(parsed_result.unparsed_segments)
            lines.append(f"Skipped: {skipped}")
        return "\n".join(lines)

    @staticmethod
    def _format_entry_brief(entry: LogEntry) -> str:
        if entry.kind == "expense" and entry.amount is not None:
            amt = format_currency(entry.amount, entry.currency)
            return f"{entry.item} · {amt} ({entry.category})"
        if entry.value is not None and entry.unit and entry.unit != "count":
            return f"{entry.item} · {format_number(entry.value)} {entry.unit} ({entry.category})"
        return f"{entry.item} · done ({entry.category})"
