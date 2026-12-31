from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Awaitable, Callable

from app.db.repository_protocol import TrackerRepository
from app.summary.service import (
    build_weekly_summary,
    format_weekly_summary,
    get_week_bounds_utc,
    safe_zoneinfo,
)

logger = logging.getLogger(__name__)

SendMessageFn = Callable[[int, str], Awaitable[None]]


async def run_sunday_summary_dispatch(
    repo: TrackerRepository,
    send_message_fn: SendMessageFn,
    now_utc: datetime | None = None,
    force: bool = False,
) -> int:
    """Send Sunday summaries to eligible users once per week (idempotent)."""
    current_utc = now_utc or datetime.now(timezone.utc)
    users = await repo.list_summary_enabled_users()
    sent_count = 0

    for user in users:
        if user.id is None:
            continue

        tz = safe_zoneinfo(user.timezone)
        local_now = current_utc.astimezone(tz)

        if not force:
            # 6 == Sunday
            if local_now.weekday() != 6 or local_now.hour < user.summary_hour_local:
                continue

        week_start, _, _, _ = get_week_bounds_utc(current_utc, user.timezone)
        if await repo.has_summary_delivery(user.id, week_start):
            continue

        try:
            summary = await build_weekly_summary(repo, user, reference_utc=current_utc)
            text = format_weekly_summary(summary)
            await send_message_fn(user.chat_id, text)
            await repo.record_summary_delivery(user.id, week_start)
            sent_count += 1
        except Exception as exc:
            logger.exception(
                "Failed sending Sunday summary for user_id=%s chat_id=%s: %s",
                user.id,
                user.chat_id,
                exc,
            )

    return sent_count
