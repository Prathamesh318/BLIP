from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from decimal import Decimal

from app.bot.group_handler import format_group_leaderboard, format_group_split
from app.db.repository_protocol import TrackerRepository
from app.summary.service import get_week_bounds_utc, safe_zoneinfo

logger = logging.getLogger(__name__)

SendFn = Callable[[int, str], Awaitable[None]]


async def run_group_sunday_summary_dispatch(
    repo: TrackerRepository,
    send_fn: SendFn,
    default_timezone: str = "Asia/Kolkata",
    default_currency: str = "INR",
    summary_hour_local: int = 20,
    now_utc: datetime | None = None,
) -> int:
    """Send one weekly Sunday wrap-up per active group (idempotent per week)."""
    ref = now_utc or datetime.now(timezone.utc)
    tz = safe_zoneinfo(default_timezone)
    local_dt = ref.astimezone(tz)
    if local_dt.weekday() != 6 or local_dt.hour < summary_hour_local:
        return 0

    ws, we, start_utc, end_utc = get_week_bounds_utc(ref, default_timezone)
    sent_count = 0
    for gid in await repo.list_all_group_chat_ids():
        if await repo.has_group_summary_delivery(gid, ws):
            continue
        all_entries = await repo.list_group_entries(gid)
        wk_entries = [e for e in all_entries if start_utc <= e.occurred_at < end_utc]
        if not wk_entries:
            continue
        members = await repo.list_group_members(gid)
        settlements = await repo.list_group_settlements(gid)
        splits = await repo.list_group_entry_splits([e.id for e in all_entries if e.id is not None])
        title = next((e.group_title for e in reversed(all_entries) if e.group_title), "Group")
        wk_spent = sum(
            (e.amount for e in wk_entries if e.kind == "expense" and e.amount is not None),
            Decimal("0"),
        )
        lines = [
            f"Weekly Group Wrap-Up — {title} ({ws.strftime('%d %b')} – {we.strftime('%d %b')})",
            f"This week: {wk_spent:,.0f} {default_currency} across {sum(1 for e in wk_entries if e.kind == 'expense')} expense(s)",
            "",
            format_group_split(title, members, all_entries, default_currency, settlements=settlements, entry_splits=splits),
            "",
            format_group_leaderboard(title, wk_entries, default_timezone, ws.strftime("%d %b"), we.strftime("%d %b")),
        ]
        try:
            await send_fn(gid, "\n".join(lines))
            await repo.record_group_summary_delivery(gid, ws)
            sent_count += 1
        except Exception as exc:
            logger.warning("Failed sending group Sunday summary to %s: %s", gid, exc)
    return sent_count
