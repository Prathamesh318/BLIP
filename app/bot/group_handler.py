from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.db.repository_protocol import TrackerRepository
from app.domain.models import GroupEntry, GroupMember
from app.parser.dates import extract_relative_date
from app.parser.hybrid import HybridParser
from app.summary.service import (
    format_currency,
    format_number,
    get_day_bounds_utc,
    get_week_bounds_utc,
)

GROUP_HELP_TEXT = """Blip Group Mode — shared expenses & habit streaks!

How to log in a group:
• /log dinner 1200
• /log auto 240, coffee 180
• Or mention me: @bot dinner 1200

Group commands:
/dashboard — open the visual Group Dashboard
/join — add yourself to the split & leaderboard
/today — today's group activity
/split — see balances & minimum transfers to settle up
/leaderboard — weekly habit leaderboard (Mon → Sun)
/undo — remove your last group entry
/resetgroup — clear shared group logs (starts a fresh trip)"""


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_group_settlements(
    members: list[GroupMember],
    expenses: list[GroupEntry],
) -> tuple[Decimal, Decimal, dict[int, Decimal], dict[int, Decimal], list[tuple[str, str, Decimal]]]:
    """Compute (total, per_person, paid_map, net_map, transfers) for equal group split."""
    names: dict[int, str] = {m.telegram_user_id: m.display_name for m in members}
    paid: dict[int, Decimal] = {m.telegram_user_id: Decimal("0") for m in members}

    total = Decimal("0")
    for e in expenses:
        if e.kind == "expense" and e.amount is not None:
            names.setdefault(e.paid_by_tg_id, e.paid_by_name)
            paid[e.paid_by_tg_id] = paid.get(e.paid_by_tg_id, Decimal("0")) + e.amount
            total += e.amount

    member_count = max(1, len(paid))
    per_person = _q2(total / Decimal(member_count))
    net: dict[int, Decimal] = {uid: _q2(amt - per_person) for uid, amt in paid.items()}

    # Greedy minimum-transfer matching between debtors (-) and creditors (+)
    debtors: list[list[Any]] = [
        [uid, -bal] for uid, bal in net.items() if bal < Decimal("-0.01")
    ]
    creditors: list[list[Any]] = [
        [uid, bal] for uid, bal in net.items() if bal > Decimal("0.01")
    ]
    debtors.sort(key=lambda x: x[1], reverse=True)
    creditors.sort(key=lambda x: x[1], reverse=True)

    transfers: list[tuple[str, str, Decimal]] = []
    i = j = 0
    while i < len(debtors) and j < len(creditors):
        d_uid, d_owes = debtors[i]
        c_uid, c_owed = creditors[j]
        pay = _q2(min(d_owes, c_owed))
        if pay > Decimal("0.01"):
            transfers.append((names[d_uid], names[c_uid], pay))
        debtors[i][1] = _q2(d_owes - pay)
        creditors[j][1] = _q2(c_owed - pay)
        if debtors[i][1] <= Decimal("0.01"):
            i += 1
        if creditors[j][1] <= Decimal("0.01"):
            j += 1

    return _q2(total), per_person, paid, net, transfers


def format_group_split(
    group_title: str,
    members: list[GroupMember],
    entries: list[GroupEntry],
    currency: str,
) -> str:
    expenses = [e for e in entries if e.kind == "expense" and e.amount is not None]
    if not expenses:
        return (
            f"Group Split ({group_title})\n"
            "No shared expenses logged yet.\n"
            "Try: /log dinner 1200"
        )

    total, per_person, paid, net, transfers = compute_group_settlements(members, expenses)
    names = {m.telegram_user_id: m.display_name for m in members}
    for e in expenses:
        names.setdefault(e.paid_by_tg_id, e.paid_by_name)

    lines = [
        f"Group Split ({group_title})",
        f"Total: {format_currency(total, currency)} · {len(paid)} members · "
        f"{format_currency(per_person, currency)}/person",
        "",
        "Balances:",
    ]
    for uid, amt in sorted(paid.items(), key=lambda kv: kv[1], reverse=True):
        bal = net.get(uid, Decimal("0"))
        if bal > Decimal("0.01"):
            bal_str = f"+{format_currency(bal, currency)}"
        elif bal < Decimal("-0.01"):
            bal_str = f"-{format_currency(-bal, currency)}"
        else:
            bal_str = "settled"
        lines.append(f"• {names[uid]}: {format_currency(amt, currency)} ({bal_str})")

    lines.append("")
    if not transfers:
        lines.append("Everyone is settled up!")
    else:
        lines.append("Settle up:")
        for payer, receiver, amt in transfers:
            lines.append(f"• {payer} → {receiver}: {format_currency(amt, currency)}")

    return "\n".join(lines)


def format_group_leaderboard(
    group_title: str,
    entries: list[GroupEntry],
    tz_name: str,
    week_start_label: str,
    week_end_label: str,
) -> str:
    habits = [e for e in entries if e.kind == "habit"]
    if not habits:
        return (
            f"Weekly Habit Board ({week_start_label} – {week_end_label})\n"
            "No habits logged in this group yet.\n"
            "Try: /log gym 45m"
        )

    from app.summary.service import safe_zoneinfo

    tz = safe_zoneinfo(tz_name)
    days_by_user: dict[int, set] = defaultdict(set)
    count_by_user: dict[int, int] = defaultdict(int)
    names: dict[int, str] = {}

    for e in habits:
        names[e.paid_by_tg_id] = e.paid_by_name
        days_by_user[e.paid_by_tg_id].add(e.occurred_at.astimezone(tz).date())
        count_by_user[e.paid_by_tg_id] += 1

    ranked = sorted(
        names.keys(),
        key=lambda uid: (-len(days_by_user[uid]), -count_by_user[uid], names[uid].lower()),
    )
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"Habit Leaderboard — {group_title} ({week_start_label} – {week_end_label})"]
    for idx, uid in enumerate(ranked):
        prefix = medals[idx] if idx < 3 else f"{idx + 1}."
        d_cnt = len(days_by_user[uid])
        s_cnt = count_by_user[uid]
        lines.append(f"{prefix} {names[uid]} · {d_cnt}/7d ({s_cnt} log{'s' if s_cnt != 1 else ''})")
    return "\n".join(lines)


class GroupBotHandler:
    """Handles Telegram group/supergroup updates without leaking private DM data."""

    def __init__(
        self,
        repo: TrackerRepository,
        parser: HybridParser,
        default_timezone: str = "Asia/Kolkata",
        default_currency: str = "INR",
        bot_username: str = "",
        miniapp_url: str = "",
    ) -> None:
        self.repo = repo
        self.parser = parser
        self.default_timezone = default_timezone
        self.default_currency = default_currency
        self.bot_username = bot_username.lstrip("@").strip().lower()
        self.miniapp_url = miniapp_url.strip()

    def _display_name(self, from_user: dict[str, Any]) -> str:
        first = (from_user.get("first_name") or "").strip()
        if first:
            return first
        username = (from_user.get("username") or "").strip()
        if username:
            return username
        return "Member"

    def _strip_bot_mention(self, text: str) -> tuple[str, bool]:
        """Return (cleaned_text, was_addressed_to_bot)."""
        if self.bot_username:
            pattern = re.compile(rf"@{re.escape(self.bot_username)}\b", re.IGNORECASE)
            if pattern.search(text):
                return pattern.sub("", text).strip(), True
        return text.strip(), False

    async def handle_group_message(
        self,
        message: dict[str, Any],
        reply_cls: type,
    ) -> Any:
        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            return None

        chat = message.get("chat") or {}
        from_user = message.get("from") or {}
        group_chat_id = chat.get("id")
        tg_user_id = from_user.get("id")
        if group_chat_id is None or tg_user_id is None:
            return None

        group_chat_id = int(group_chat_id)
        tg_user_id = int(tg_user_id)
        group_title = (chat.get("title") or "Group").strip()
        sender_name = self._display_name(from_user)

        msg_ts = message.get("date")
        now_utc = (
            datetime.fromtimestamp(int(msg_ts), tz=timezone.utc)
            if isinstance(msg_ts, (int, float))
            else datetime.now(timezone.utc)
        )

        # Keep sender registered in group roster (never touch private users.chat_id!)
        await self.repo.upsert_group_member(group_chat_id, tg_user_id, sender_name)

        stripped = text.strip()
        if stripped.startswith("/"):
            parts = stripped.split(maxsplit=1)
            raw_cmd = parts[0]
            # Ignore slash commands explicitly addressed to a DIFFERENT bot
            if "@" in raw_cmd and self.bot_username:
                target_bot = raw_cmd.split("@", 1)[1].lower()
                if target_bot != self.bot_username:
                    return None
            cmd = raw_cmd.split("@")[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""
            return await self._handle_group_command(
                group_chat_id, group_title, tg_user_id, sender_name, cmd, arg, now_utc, reply_cls
            )

        # Handle explicit @bot_username mention or reply to bot
        cleaned, mentioned = self._strip_bot_mention(stripped)
        reply_to = message.get("reply_to_message") or {}
        replied_to_bot = bool((reply_to.get("from") or {}).get("is_bot"))
        if mentioned or replied_to_bot:
            if not cleaned:
                return reply_cls(chat_id=group_chat_id, text=GROUP_HELP_TEXT)
            return await self._log_group_note(
                group_chat_id, group_title, tg_user_id, sender_name, cleaned, now_utc, reply_cls
            )

        # Ignore unrelated chatter in groups
        return None

    async def handle_group_callback(
        self,
        callback: dict[str, Any],
        reply_cls: type,
    ) -> Any:
        cb_id = callback.get("id")
        data = callback.get("data")
        message = callback.get("message") or {}
        chat = message.get("chat") or {}
        from_user = callback.get("from") or {}
        group_chat_id = chat.get("id")
        msg_id = message.get("message_id")
        actor_id = from_user.get("id")

        if not isinstance(cb_id, str) or not isinstance(data, str) or group_chat_id is None:
            return None

        group_chat_id = int(group_chat_id)
        if data.startswith("grpundo:"):
            raw_ids = data.removeprefix("grpundo:").split(",")
            removed: list[GroupEntry] = []
            for raw in raw_ids:
                if raw.isdigit():
                    deleted = await self.repo.delete_group_entry_by_id(
                        group_chat_id, int(raw), actor_tg_id=int(actor_id) if actor_id else None
                    )
                    if deleted is not None:
                        removed.append(deleted)
            if not removed:
                return reply_cls(
                    chat_id=group_chat_id,
                    text="Only the person who logged this can undo it (or it was already removed).",
                    callback_query_id=cb_id,
                    callback_toast="Cannot undo",
                )
            lines = [f"Removed #{e.id}: {self._brief(e)}" for e in removed]
            return reply_cls(
                chat_id=group_chat_id,
                text="\n".join(lines),
                callback_query_id=cb_id,
                callback_toast="Undone!",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup={"inline_keyboard": []},
            )

        if data == "grpreset:confirm":
            count = await self.repo.clear_group_entries(group_chat_id)
            return reply_cls(
                chat_id=group_chat_id,
                text=f"Cleared {count} shared log(s). Ready for a fresh trip!",
                callback_query_id=cb_id,
                callback_toast="Group reset",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup={"inline_keyboard": []},
            )

        if data == "grpreset:cancel":
            return reply_cls(
                chat_id=group_chat_id,
                text="Cancelled — group logs kept intact.",
                callback_query_id=cb_id,
                callback_toast="Cancelled",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup={"inline_keyboard": []},
            )

        return None

    async def _handle_group_command(
        self,
        group_chat_id: int,
        group_title: str,
        tg_user_id: int,
        sender_name: str,
        cmd: str,
        arg: str,
        now_utc: datetime,
        reply_cls: type,
    ) -> Any:
        if cmd in {"/start", "/help", "/group"}:
            return reply_cls(chat_id=group_chat_id, text=GROUP_HELP_TEXT)

        if cmd in {"/dashboard", "/app"}:
            if not self.miniapp_url:
                return reply_cls(
                    chat_id=group_chat_id,
                    text="Visual dashboard isn't enabled on this local URL yet (requires an HTTPS URL).",
                )
            if self.bot_username:
                deep_link = f"https://t.me/{self.bot_username}?startapp=grp_{group_chat_id}"
                return reply_cls(
                    chat_id=group_chat_id,
                    text="Open the visual Group Dashboard for splits, category charts, leaderboard, and activity logs:",
                    reply_markup={
                        "inline_keyboard": [
                            [
                                {
                                    "text": "👥 Open Group Dashboard",
                                    "url": deep_link,
                                }
                            ]
                        ]
                    },
                )
            return reply_cls(
                chat_id=group_chat_id,
                text="Open your private chat with Blip, tap Dashboard, and switch to the Groups tab.",
            )

        if cmd == "/join":
            members = await self.repo.list_group_members(group_chat_id)
            names = ", ".join(m.display_name for m in members)
            return reply_cls(
                chat_id=group_chat_id,
                text=f"{sender_name} is in! Group roster ({len(members)}): {names}",
            )

        if cmd == "/log":
            if not arg:
                return reply_cls(
                    chat_id=group_chat_id,
                    text="Usage: /log dinner 1200  or  /log gym 45m",
                )
            return await self._log_group_note(
                group_chat_id, group_title, tg_user_id, sender_name, arg, now_utc, reply_cls
            )

        if cmd == "/today":
            local_today, start_utc, end_utc = get_day_bounds_utc(now_utc, self.default_timezone)
            entries = await self.repo.list_group_entries(group_chat_id, start_utc, end_utc)
            if not entries:
                return reply_cls(
                    chat_id=group_chat_id,
                    text=f"Group Today ({local_today.strftime('%a, %d %b')})\nNothing logged yet.",
                )
            lines = [f"Group Today ({local_today.strftime('%a, %d %b')})"]
            for e in entries:
                lines.append(f"• {e.paid_by_name}: {self._brief(e)}")
            return reply_cls(chat_id=group_chat_id, text="\n".join(lines))

        if cmd in {"/split", "/settle", "/balances"}:
            members = await self.repo.list_group_members(group_chat_id)
            entries = await self.repo.list_group_entries(group_chat_id)
            return reply_cls(
                chat_id=group_chat_id,
                text=format_group_split(group_title, members, entries, self.default_currency),
            )

        if cmd in {"/leaderboard", "/board", "/streaks"}:
            ws, we, start_utc, end_utc = get_week_bounds_utc(now_utc, self.default_timezone)
            entries = await self.repo.list_group_entries(group_chat_id, start_utc, end_utc)
            return reply_cls(
                chat_id=group_chat_id,
                text=format_group_leaderboard(
                    group_title,
                    entries,
                    self.default_timezone,
                    ws.strftime("%d %b"),
                    we.strftime("%d %b"),
                ),
            )

        if cmd == "/undo":
            deleted = await self.repo.delete_last_group_entry(group_chat_id, tg_user_id)
            if deleted is None:
                return reply_cls(
                    chat_id=group_chat_id,
                    text=f"No recent group log from {sender_name} to undo.",
                )
            return reply_cls(
                chat_id=group_chat_id,
                text=f"Removed #{deleted.id} ({sender_name}): {self._brief(deleted)}",
            )

        if cmd == "/resetgroup":
            return reply_cls(
                chat_id=group_chat_id,
                text="Clear all shared expenses & habit logs in this group?",
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "🗑 Yes, reset group", "callback_data": "grpreset:confirm"},
                            {"text": "Cancel", "callback_data": "grpreset:cancel"},
                        ]
                    ]
                },
            )

        return reply_cls(
            chat_id=group_chat_id,
            text=f"Unknown group command '{cmd}'. Send /help for group commands.",
        )

    async def _log_group_note(
        self,
        group_chat_id: int,
        group_title: str,
        tg_user_id: int,
        sender_name: str,
        text: str,
        reference_utc: datetime,
        reply_cls: type,
    ) -> Any:
        date_info = extract_relative_date(text, reference_utc, self.default_timezone)
        parsed = await self.parser.parse(
            date_info.cleaned_text, default_currency=self.default_currency
        )
        if not parsed.entries:
            return reply_cls(
                chat_id=group_chat_id,
                text='Try: "/log dinner 1200" or "/log gym 45m".',
            )

        now = datetime.now(timezone.utc)
        to_create = [
            GroupEntry(
                group_chat_id=group_chat_id,
                group_title=group_title,
                paid_by_tg_id=tg_user_id,
                paid_by_name=sender_name,
                kind=p.kind,
                raw_text=text,
                item=p.item,
                category=p.category,
                amount=p.amount,
                currency=p.currency or self.default_currency,
                value=p.value,
                unit=p.unit,
                occurred_at=date_info.occurred_at,
                created_at=now,
            )
            for p in parsed.entries
        ]
        created = await self.repo.create_group_entries(to_create)
        date_tag = f" ({date_info.date_label})" if date_info.date_label else ""
        lines = [
            f"Logged #{e.id}{date_tag} by {sender_name}: {self._brief(e)}"
            for e in created
        ]
        id_csv = ",".join(str(e.id) for e in created if e.id is not None)
        markup = {
            "inline_keyboard": [
                [{"text": "↩ Undo", "callback_data": f"grpundo:{id_csv}"}]
            ]
        }
        return reply_cls(chat_id=group_chat_id, text="\n".join(lines), reply_markup=markup)

    @staticmethod
    def _brief(e: GroupEntry) -> str:
        if e.kind == "expense" and e.amount is not None:
            return f"{e.item} · {format_currency(e.amount, e.currency)} ({e.category})"
        if e.value is not None and e.unit and e.unit != "count":
            return f"{e.item} · {format_number(e.value)} {e.unit} ({e.category})"
        return f"{e.item} · done ({e.category})"
