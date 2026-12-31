from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Awaitable, Callable

from app.db.repository_protocol import TrackerRepository
from app.summary.service import (
    compute_habit_streaks,
    get_day_bounds_utc,
    safe_zoneinfo,
)

logger = logging.getLogger(__name__)

SendMessageFn = Callable[[int, str], Awaitable[None]]


async def run_daily_nudge_dispatch(
    repo: TrackerRepository,
    send_message_fn: SendMessageFn,
    now_utc: datetime | None = None,
) -> int:
    """Send a gentle evening nudge only when a user hasn't logged anything today."""
    current_utc = now_utc or datetime.now(timezone.utc)
    users = await repo.list_nudge_enabled_users()
    sent_count = 0

    for user in users:
        if user.id is None or user.chat_id is None:
            continue

        tz = safe_zoneinfo(user.timezone)
        local_now = current_utc.astimezone(tz)
        local_today = local_now.date()

        if local_now.hour < user.nudge_hour_local:
            continue
        if user.last_nudge_date == local_today:
            continue

        try:
            _, start_utc, end_utc = get_day_bounds_utc(current_utc, user.timezone)
            today_entries = await repo.list_entries_between(user.id, start_utc, end_utc)
            if today_entries:
                # User already logged today — silently mark done so we never nag
                await repo.mark_user_nudged(user.id, local_today)
                continue

            all_entries = await repo.list_all_entries_for_user(user.id)
            streaks = compute_habit_streaks(all_entries, user.timezone, current_utc)
            best_streak = (
                max(streaks.items(), key=lambda kv: kv[1]) if streaks else None
            )

            if best_streak is not None and best_streak[1] >= 2:
                habit_name, streak_days = best_streak
                text = (
                    f"Quiet day so far — still time to keep your {streak_days}-day "
                    f"{habit_name} streak alive 🔥\n"
                    f"Send /nudge off anytime to pause these reminders."
                )
            else:
                text = (
                    "Quiet day so far — anything to jot down today?\n"
                    "Try a quick note like \"auto 140\" or \"walk 5200\" (or /nudge off to pause)."
                )

            await send_message_fn(user.chat_id, text)
            await repo.mark_user_nudged(user.id, local_today)
            sent_count += 1
        except Exception as exc:
            logger.exception("Failed sending daily nudge for user_id=%s: %s", user.id, exc)

    return sent_count
