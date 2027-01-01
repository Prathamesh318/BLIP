from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import quote

from app.db.repository_protocol import TrackerRepository
from app.domain.models import (
    GroupEntry,
    GroupEntrySplit,
    GroupMember,
    GroupSettlement,
)
from app.parser.dates import extract_relative_date
from app.parser.hybrid import HybridParser
from app.payments.upi import build_upi_uri, is_valid_upi_id, render_qr_png
from app.summary.export import build_group_entries_csv
from app.summary.service import (
    format_currency,
    format_number,
    get_day_bounds_utc,
    get_week_bounds_utc,
)

GROUP_HELP_TEXT = """Blip Group Mode — shared expenses & habit streaks!

How to log in a group:
• /log dinner 1200
• /log dinner 1200 @asha @rohan  (selective split)
• /log auto 240, coffee 180
• Or mention me: @bot dinner 1200

Group commands:
/dashboard — open the visual Group Dashboard
/join — add yourself to the split & leaderboard
/upi name@bank — save your UPI ID for GPay/PhonePe QR
/today — today's group activity
/split — balances, UPI pay buttons & Mark Paid
/leaderboard — weekly habit leaderboard (Mon → Sun)
/exportgroup — download group logs as CSV
/newtrip Goa — archive current trip & start a new one
/trips — view past archived trips & totals
/undo — remove your last group entry
/resetgroup — clear shared group logs (starts a fresh trip)"""

_MENTION_TAG_RE = re.compile(r"@([a-zA-Z0-9_]{2,32})")


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_group_transfer_details(
    members: list[GroupMember],
    expenses: list[GroupEntry],
    settlements: list[GroupSettlement] | None = None,
    entry_splits: dict[int, list[GroupEntrySplit]] | None = None,
) -> tuple[
    Decimal,
    Decimal,
    dict[int, Decimal],
    dict[int, Decimal],
    list[tuple[int, str, int, str, Decimal]],
]:
    """Compute (total, per_person, paid_map, net_map, transfers_with_ids).

    Supports selective/unequal splits via entry_splits and subtracts recorded settlements.
    """
    names: dict[int, str] = {m.telegram_user_id: m.display_name for m in members}
    paid: dict[int, Decimal] = {m.telegram_user_id: Decimal("0") for m in members}
    owed: dict[int, Decimal] = {m.telegram_user_id: Decimal("0") for m in members}

    total = Decimal("0")
    for e in expenses:
        if e.kind == "expense" and e.amount is not None:
            names.setdefault(e.paid_by_tg_id, e.paid_by_name)
            paid.setdefault(e.paid_by_tg_id, Decimal("0"))
            owed.setdefault(e.paid_by_tg_id, Decimal("0"))
            paid[e.paid_by_tg_id] += e.amount
            total += e.amount

            custom = (entry_splits or {}).get(e.id or -1)
            if custom:
                for sp in custom:
                    names.setdefault(sp.member_tg_id, sp.member_name)
                    paid.setdefault(sp.member_tg_id, Decimal("0"))
                    owed.setdefault(sp.member_tg_id, Decimal("0"))
                    owed[sp.member_tg_id] += sp.share_amount
            else:
                participants = list(paid.keys()) or [e.paid_by_tg_id]
                share = e.amount / Decimal(len(participants))
                for uid in participants:
                    owed[uid] = owed.get(uid, Decimal("0")) + share

    # Apply recorded settlements: payer reduces debt (+net), payee reduces credit (-net)
    net: dict[int, Decimal] = {
        uid: _q2(paid.get(uid, Decimal("0")) - owed.get(uid, Decimal("0")))
        for uid in paid
    }
    for st in settlements or []:
        names.setdefault(st.from_tg_id, st.from_name)
        names.setdefault(st.to_tg_id, st.to_name)
        paid.setdefault(st.from_tg_id, Decimal("0"))
        paid.setdefault(st.to_tg_id, Decimal("0"))
        net[st.from_tg_id] = _q2(net.get(st.from_tg_id, Decimal("0")) + st.amount)
        net[st.to_tg_id] = _q2(net.get(st.to_tg_id, Decimal("0")) - st.amount)

    member_count = max(1, len(paid))
    per_person = _q2(total / Decimal(member_count))

    debtors: list[list[Any]] = [
        [uid, -bal] for uid, bal in net.items() if bal < Decimal("-0.01")
    ]
    creditors: list[list[Any]] = [
        [uid, bal] for uid, bal in net.items() if bal > Decimal("0.01")
    ]
    debtors.sort(key=lambda x: x[1], reverse=True)
    creditors.sort(key=lambda x: x[1], reverse=True)

    transfers: list[tuple[int, str, int, str, Decimal]] = []
    i = j = 0
    while i < len(debtors) and j < len(creditors):
        d_uid, d_owes = debtors[i]
        c_uid, c_owed = creditors[j]
        pay = _q2(min(d_owes, c_owed))
        if pay > Decimal("0.01"):
            transfers.append((int(d_uid), names[d_uid], int(c_uid), names[c_uid], pay))
        debtors[i][1] = _q2(d_owes - pay)
        creditors[j][1] = _q2(c_owed - pay)
        if debtors[i][1] <= Decimal("0.01"):
            i += 1
        if creditors[j][1] <= Decimal("0.01"):
            j += 1

    return _q2(total), per_person, paid, net, transfers


def compute_group_settlements(
    members: list[GroupMember],
    expenses: list[GroupEntry],
    settlements: list[GroupSettlement] | None = None,
    entry_splits: dict[int, list[GroupEntrySplit]] | None = None,
) -> tuple[Decimal, Decimal, dict[int, Decimal], dict[int, Decimal], list[tuple[str, str, Decimal]]]:
    """Compute (total, per_person, paid_map, net_map, transfers) for group split."""
    total, per_person, paid, net, detailed = compute_group_transfer_details(
        members, expenses, settlements=settlements, entry_splits=entry_splits
    )
    transfers = [(fn, tn, amt) for _fu, fn, _tu, tn, amt in detailed]
    return total, per_person, paid, net, transfers


def format_group_split(
    group_title: str,
    members: list[GroupMember],
    entries: list[GroupEntry],
    currency: str,
    settlements: list[GroupSettlement] | None = None,
    entry_splits: dict[int, list[GroupEntrySplit]] | None = None,
) -> str:
    expenses = [e for e in entries if e.kind == "expense" and e.amount is not None]
    if not expenses:
        return (
            f"Group Split ({group_title})\n"
            "No shared expenses logged yet.\n"
            "Try: /log dinner 1200"
        )

    total, per_person, paid, net, transfers = compute_group_settlements(
        members, expenses, settlements=settlements, entry_splits=entry_splits
    )
    names = {m.telegram_user_id: m.display_name for m in members}
    for e in expenses:
        names.setdefault(e.paid_by_tg_id, e.paid_by_name)

    lines = [
        f"Group Split ({group_title})",
        f"Total: {format_currency(total, currency)} · {len(paid)} members · "
        f"{format_currency(per_person, currency)}/person avg",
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


def _extract_selective_participants(
    text: str, members: list[GroupMember], bot_username: str
) -> tuple[str, list[GroupMember]]:
    """Extract @name mentions matching known group members for selective splits."""
    if "@" not in text or not members:
        return text, []
    matched: list[GroupMember] = []
    seen_ids: set[int] = set()
    by_name = {m.display_name.lower().replace(" ", ""): m for m in members}
    by_first = {m.display_name.split()[0].lower(): m for m in members if m.display_name.strip()}

    def _replace(match: re.Match[str]) -> str:
        token = match.group(1).lower()
        if bot_username and token == bot_username:
            return ""
        member = by_name.get(token) or by_first.get(token)
        if member is not None:
            if member.telegram_user_id not in seen_ids:
                seen_ids.add(member.telegram_user_id)
                matched.append(member)
            return ""
        return match.group(0)

    cleaned = _MENTION_TAG_RE.sub(_replace, text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned, matched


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
        public_base_url: str = "",
    ) -> None:
        self.repo = repo
        self.parser = parser
        self.default_timezone = default_timezone
        self.default_currency = default_currency
        self.bot_username = bot_username.lstrip("@").strip().lower()
        self.miniapp_url = miniapp_url.strip()
        self.public_base_url = public_base_url.rstrip("/").strip()

    def _pay_page_url(
        self, upi_id: str, payee_name: str, amount: Decimal, currency: str, note: str
    ) -> str:
        if self.public_base_url:
            return (
                f"{self.public_base_url}/pay?"
                f"pa={quote(upi_id, safe='@._-')}"
                f"&pn={quote(payee_name[:40])}"
                f"&am={_q2(amount)}"
                f"&cu={quote(currency.upper())}"
                f"&tn={quote(note[:40])}"
            )
        return ""

    async def _active_entries_for_group(self, group_chat_id: int) -> list[GroupEntry]:
        """Return entries belonging to the active trip (or unassigned legacy entries)."""
        all_entries = await self.repo.list_group_entries(group_chat_id)
        trips = await self.repo.list_group_trips(group_chat_id)
        if not trips:
            return all_entries
        archived_ids: set[int] = set()
        for tr in trips:
            if not tr.is_active and tr.id is not None:
                archived_ids.update(await self.repo.list_entry_ids_for_trip(tr.id))
        return [e for e in all_entries if e.id not in archived_ids]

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
            if "@" in raw_cmd and self.bot_username:
                target_bot = raw_cmd.split("@", 1)[1].lower()
                if target_bot != self.bot_username:
                    return None
            cmd = raw_cmd.split("@")[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""
            return await self._handle_group_command(
                group_chat_id, group_title, tg_user_id, sender_name, cmd, arg, now_utc, reply_cls
            )

        cleaned, mentioned = self._strip_bot_mention(stripped)
        reply_to = message.get("reply_to_message") or {}
        replied_to_bot = bool((reply_to.get("from") or {}).get("is_bot"))
        if mentioned or replied_to_bot:
            if not cleaned:
                return reply_cls(chat_id=group_chat_id, text=GROUP_HELP_TEXT)
            return await self._log_group_note(
                group_chat_id, group_title, tg_user_id, sender_name, cleaned, now_utc, reply_cls
            )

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
        group_title = (chat.get("title") or "Group").strip()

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

        if data.startswith("grppaid:"):
            parts = data.split(":")
            if len(parts) != 4:
                return None
            from_uid, to_uid, raw_amt = int(parts[1]), int(parts[2]), parts[3]
            amt = _q2(Decimal(raw_amt))
            members = await self.repo.list_group_members(group_chat_id)
            names = {m.telegram_user_id: m.display_name for m in members}
            await self.repo.create_group_settlement(
                GroupSettlement(
                    group_chat_id=group_chat_id,
                    from_tg_id=from_uid,
                    from_name=names.get(from_uid, "Member"),
                    to_tg_id=to_uid,
                    to_name=names.get(to_uid, "Member"),
                    amount=amt,
                    currency=self.default_currency,
                    created_by_tg_id=int(actor_id) if actor_id else None,
                )
            )
            text_out, markup = await self._render_split_response(group_chat_id, group_title)
            return reply_cls(
                chat_id=group_chat_id,
                text=f"✅ Recorded payment: {names.get(from_uid, 'Member')} → {names.get(to_uid, 'Member')} {format_currency(amt, self.default_currency)}\n\n{text_out}",
                callback_query_id=cb_id,
                callback_toast="Marked paid!",
                edit_message_id=int(msg_id) if isinstance(msg_id, int) else None,
                reply_markup=markup,
            )

        if data.startswith("grpqr:"):
            parts = data.split(":")
            if len(parts) != 3:
                return None
            to_uid, raw_amt = int(parts[1]), parts[2]
            amt = _q2(Decimal(raw_amt))
            profiles = await self.repo.get_upi_profiles([to_uid])
            prof = profiles.get(to_uid)
            if prof is None:
                return reply_cls(
                    chat_id=group_chat_id,
                    text="Ask them to save their UPI ID first with /upi name@bank",
                    callback_query_id=cb_id,
                    callback_toast="No UPI ID saved",
                )
            upi_uri = build_upi_uri(
                prof.upi_id,
                prof.display_name,
                amount=amt,
                currency=self.default_currency,
                note=f"{group_title} split",
            )
            png_bytes = render_qr_png(upi_uri, scale=8, border=4)
            return reply_cls(
                chat_id=group_chat_id,
                text=(
                    f"Scan with GPay / PhonePe / Paytm\n"
                    f"Pay {prof.display_name}: {format_currency(amt, self.default_currency)}\n"
                    f"UPI: {prof.upi_id}"
                ),
                callback_query_id=cb_id,
                callback_toast="QR ready!",
                photo_bytes=png_bytes,
                photo_filename="blip-upi-qr.png",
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

    async def _render_split_response(
        self, group_chat_id: int, group_title: str
    ) -> tuple[str, dict[str, Any] | None]:
        members = await self.repo.list_group_members(group_chat_id)
        entries = await self._active_entries_for_group(group_chat_id)
        settlements = await self.repo.list_group_settlements(group_chat_id)
        splits = await self.repo.list_group_entry_splits(
            [e.id for e in entries if e.id is not None]
        )
        expenses = [e for e in entries if e.kind == "expense" and e.amount is not None]
        text_out = format_group_split(
            group_title,
            members,
            entries,
            self.default_currency,
            settlements=settlements,
            entry_splits=splits,
        )
        if not expenses:
            return text_out, None

        _t, _pp, _paid, _net, transfers = compute_group_transfer_details(
            members, expenses, settlements=settlements, entry_splits=splits
        )
        if not transfers:
            return text_out, None

        to_ids = list({tu for _fu, _fn, tu, _tn, _a in transfers})
        upi_map = await self.repo.get_upi_profiles(to_ids)

        kb: list[list[dict[str, str]]] = []
        for from_uid, from_name, to_uid, to_name, amt in transfers[:5]:
            row: list[dict[str, str]] = []
            prof = upi_map.get(to_uid)
            if prof is not None:
                pay_url = self._pay_page_url(
                    prof.upi_id, prof.display_name, amt, self.default_currency, f"{group_title} split"
                )
                if pay_url:
                    row.append({"text": f"💸 Pay {to_name}", "url": pay_url})
                row.append({"text": "📷 QR", "callback_data": f"grpqr:{to_uid}:{amt}"})
            row.append(
                {
                    "text": f"✅ Paid ({from_name}→{to_name})",
                    "callback_data": f"grppaid:{from_uid}:{to_uid}:{amt}",
                }
            )
            kb.append(row)
        return text_out, {"inline_keyboard": kb} if kb else None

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

        if cmd == "/upi":
            if not arg:
                existing = (await self.repo.get_upi_profiles([tg_user_id])).get(tg_user_id)
                if existing:
                    return reply_cls(
                        chat_id=group_chat_id,
                        text=f"{sender_name}'s saved UPI ID: {existing.upi_id}\nUpdate with /upi name@bank",
                    )
                return reply_cls(
                    chat_id=group_chat_id,
                    text="Usage: /upi name@okicici (enables GPay / PhonePe QR links in /split)",
                )
            if not is_valid_upi_id(arg):
                return reply_cls(
                    chat_id=group_chat_id,
                    text="That doesn't look like a valid UPI ID. Example: /upi name@okicici",
                )
            await self.repo.upsert_upi_profile(tg_user_id, arg, sender_name)
            return reply_cls(
                chat_id=group_chat_id,
                text=f"Saved UPI ID for {sender_name}: {arg.strip()} ✅\n/split will now show Pay & QR buttons.",
            )

        if cmd == "/log":
            if not arg:
                return reply_cls(
                    chat_id=group_chat_id,
                    text="Usage: /log dinner 1200  or  /log dinner 1200 @asha @rohan  or  /log gym 45m",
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
            text_out, markup = await self._render_split_response(group_chat_id, group_title)
            return reply_cls(chat_id=group_chat_id, text=text_out, reply_markup=markup)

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

        if cmd == "/exportgroup":
            entries = await self.repo.list_group_entries(group_chat_id)
            if not entries:
                return reply_cls(chat_id=group_chat_id, text="No group logs to export yet.")
            csv_bytes = build_group_entries_csv(entries, self.default_timezone)
            slug = re.sub(r"[^a-z0-9]+", "-", group_title.lower()).strip("-") or "group"
            return reply_cls(
                chat_id=group_chat_id,
                text=f"Exported {len(entries)} group entries.",
                document_bytes=csv_bytes,
                document_filename=f"blip-{slug}.csv",
            )

        if cmd == "/newtrip":
            trip_name = arg.strip() or f"Trip {now_utc.strftime('%d %b')}"
            # Archive any currently unassigned/active entries into the previous trip
            existing = await self._active_entries_for_group(group_chat_id)
            if existing:
                old_trip = await self.repo.get_or_create_active_trip(
                    group_chat_id, default_name=group_title
                )
                if old_trip.id is not None:
                    await self.repo.assign_entries_to_trip(
                        old_trip.id, [e.id for e in existing if e.id is not None]
                    )
            new_trip = await self.repo.archive_and_start_trip(group_chat_id, trip_name)
            return reply_cls(
                chat_id=group_chat_id,
                text=(
                    f"Archived previous logs and started new trip: {new_trip.name} 🧳\n"
                    "Use /trips anytime to view past trip totals."
                ),
            )

        if cmd == "/trips":
            trips = await self.repo.list_group_trips(group_chat_id)
            if not trips:
                return reply_cls(
                    chat_id=group_chat_id,
                    text="No archived trips yet. Start a new trip anytime with /newtrip Goa",
                )
            all_entries = await self.repo.list_group_entries(group_chat_id)
            by_id = {e.id: e for e in all_entries if e.id is not None}
            lines = ["Group Trips:"]
            for tr in trips:
                if tr.is_active:
                    active_entries = await self._active_entries_for_group(group_chat_id)
                    tot = sum(
                        (e.amount for e in active_entries if e.kind == "expense" and e.amount is not None),
                        Decimal("0"),
                    )
                    lines.append(
                        f"• {tr.name} (active): {format_currency(tot, self.default_currency)} · {len(active_entries)} logs"
                    )
                else:
                    ids = await self.repo.list_entry_ids_for_trip(tr.id or -1)
                    t_entries = [by_id[i] for i in ids if i in by_id]
                    tot = sum(
                        (e.amount for e in t_entries if e.kind == "expense" and e.amount is not None),
                        Decimal("0"),
                    )
                    lines.append(
                        f"• {tr.name} (archived): {format_currency(tot, self.default_currency)} · {len(t_entries)} logs"
                    )
            return reply_cls(chat_id=group_chat_id, text="\n".join(lines))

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
        members = await self.repo.list_group_members(group_chat_id)
        cleaned_participants, selected = _extract_selective_participants(
            text, members, self.bot_username
        )
        date_info = extract_relative_date(
            cleaned_participants, reference_utc, self.default_timezone
        )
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

        # Save selective split rows when specific @members were tagged
        split_note = ""
        if selected:
            split_rows: list[GroupEntrySplit] = []
            for e in created:
                if e.kind == "expense" and e.amount is not None and e.id is not None:
                    per_head = _q2(e.amount / Decimal(len(selected)))
                    for idx, m in enumerate(selected):
                        # Put rounding penny on first participant so sum equals exact amount
                        share = per_head if idx > 0 else _q2(e.amount - per_head * (len(selected) - 1))
                        split_rows.append(
                            GroupEntrySplit(
                                group_entry_id=e.id,
                                member_tg_id=m.telegram_user_id,
                                member_name=m.display_name,
                                share_amount=share,
                            )
                        )
            if split_rows:
                await self.repo.save_group_entry_splits(split_rows)
                names = ", ".join(m.display_name for m in selected)
                split_note = f" (split: {names})"

        date_tag = f" ({date_info.date_label})" if date_info.date_label else ""
        lines = [
            f"Logged #{e.id}{date_tag} by {sender_name}: {self._brief(e)}{split_note if e.kind == 'expense' else ''}"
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
