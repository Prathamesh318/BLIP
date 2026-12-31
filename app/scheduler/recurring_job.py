from __future__ import annotations

import calendar
import logging
import re
from datetime import date, datetime, timezone
from typing import Awaitable, Callable

from app.db.repository_protocol import TrackerRepository
from app.domain.models import LogEntry, RecurringRule, UserProfile
from app.parser.dates import WEEKDAY_MAP
from app.parser.hybrid import HybridParser
from app.summary.service import format_currency, format_number, safe_zoneinfo

logger = logging.getLogger(__name__)

SendMessageFn = Callable[[int, str], Awaitable[None]]

_WEEKDAY_ALT = "|".join(sorted(WEEKDAY_MAP.keys(), key=len, reverse=True))
_ON_DAY_OF_MONTH_RE = re.compile(
    r"(?:^|\s)(?:on\s+(?:the\s+)?|every\s+)(?P<day>\d{1,2})(?:st|nd|rd|th)?(?:\s+of\s+(?:every\s+)?month)?\s*$",
    re.IGNORECASE,
)
_MONTHLY_RE = re.compile(r"\s+(?:monthly|every\s+month)\s*$", re.IGNORECASE)
_DAILY_RE = re.compile(r"\s+(?:daily|every\s+day)\s*$", re.IGNORECASE)
_WEEKLY_DAY_RE = re.compile(
    rf"\s+(?:every\s+|weekly\s+(?:on\s+)?)(?P<wd>{_WEEKDAY_ALT})\s*$",
    re.IGNORECASE,
)


async def parse_recurring_spec(
    raw_spec: str,
    parser: HybridParser,
    user: UserProfile,
    now_utc: datetime,
) -> RecurringRule | None:
    """Parse specs like 'rent 18000 on 1st', 'spotify 119 monthly', 'gym 45m daily'."""
    assert user.id is not None
    text = raw_spec.strip()
    if not text:
        return None

    tz = safe_zoneinfo(user.timezone)
    local_today = now_utc.astimezone(tz).date()

    cadence: str | None = None
    day_of_month: int | None = None
    day_of_week: int | None = None
    note_part = text

    if m := _ON_DAY_OF_MONTH_RE.search(text):
        day = int(m.group("day"))
        if not 1 <= day <= 31:
            return None
        cadence = "monthly"
        day_of_month = day
        note_part = text[: m.start()].strip()
    elif m := _MONTHLY_RE.search(text):
        cadence = "monthly"
        day_of_month = local_today.day
        note_part = text[: m.start()].strip()
    elif m := _WEEKLY_DAY_RE.search(text):
        cadence = "weekly"
        day_of_week = WEEKDAY_MAP[m.group("wd").lower()]
        note_part = text[: m.start()].strip()
    elif m := _DAILY_RE.search(text):
        cadence = "daily"
        note_part = text[: m.start()].strip()
    else:
        return None

    parsed = await parser.parse(note_part, default_currency=user.currency)
    if not parsed.entries:
        return None
    entry = parsed.entries[0]

    return RecurringRule(
        user_id=user.id,
        kind=entry.kind,
        item=entry.item,
        category=entry.category,
        cadence=cadence,  # type: ignore[arg-type]
        amount=entry.amount,
        currency=entry.currency or user.currency,
        value=entry.value,
        unit=entry.unit,
        day_of_month=day_of_month,
        day_of_week=day_of_week,
        active=True,
        last_run_date=None,
    )


def format_recurring_rule(rule: RecurringRule) -> str:
    if rule.kind == "expense" and rule.amount is not None:
        val_str = format_currency(rule.amount, rule.currency)
    elif rule.value is not None and rule.unit and rule.unit != "count":
        val_str = f"{format_number(rule.value)} {rule.unit}"
    else:
        val_str = "done"

    if rule.cadence == "monthly":
        sched = f"monthly on day {rule.day_of_month or 1}"
    elif rule.cadence == "weekly":
        wd_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        sched = f"weekly on {wd_names[rule.day_of_week or 0]}"
    else:
        sched = "daily"

    return f"#{rule.id} {rule.item} · {val_str} ({rule.category}) — {sched}"


def is_rule_due_today(rule: RecurringRule, local_today: date) -> bool:
    if not rule.active:
        return False

    if rule.cadence == "daily":
        return rule.last_run_date != local_today

    if rule.cadence == "weekly":
        target_wd = rule.day_of_week if rule.day_of_week is not None else 0
        if local_today.weekday() != target_wd:
            return False
        if rule.last_run_date is None:
            return True
        return rule.last_run_date < local_today

    if rule.cadence == "monthly":
        last_day = calendar.monthrange(local_today.year, local_today.month)[1]
        target_day = min(rule.day_of_month or 1, last_day)
        if local_today.day != target_day:
            return False
        if rule.last_run_date is None:
            return True
        return (rule.last_run_date.year, rule.last_run_date.month) != (
            local_today.year,
            local_today.month,
        )

    return False


async def run_recurring_dispatch(
    repo: TrackerRepository,
    send_message_fn: SendMessageFn,
    now_utc: datetime | None = None,
) -> int:
    """Auto-log due recurring rules once per cadence period and notify the user."""
    current_utc = now_utc or datetime.now(timezone.utc)
    rules = await repo.list_recurring_rules(active_only=True)
    logged_count = 0

    for rule in rules:
        if rule.id is None:
            continue
        user = await repo.get_user_by_id(rule.user_id)
        if user is None:
            continue

        tz = safe_zoneinfo(user.timezone)
        local_today = current_utc.astimezone(tz).date()
        if not is_rule_due_today(rule, local_today):
            continue

        try:
            entry = LogEntry(
                user_id=rule.user_id,
                kind=rule.kind,
                raw_text=f"[recurring] {rule.item}",
                item=rule.item,
                category=rule.category,
                amount=rule.amount,
                currency=rule.currency,
                value=rule.value,
                unit=rule.unit,
                parser_source="rule",
                confidence=1.0,
                occurred_at=current_utc,
                created_at=current_utc,
            )
            created = await repo.create_entries([entry])
            await repo.mark_recurring_rule_run(rule.id, local_today)

            if user.chat_id is not None and created:
                c = created[0]
                if c.kind == "expense" and c.amount is not None:
                    brief = f"{c.item} · {format_currency(c.amount, c.currency)} ({c.category})"
                elif c.value is not None and c.unit and c.unit != "count":
                    brief = f"{c.item} · {format_number(c.value)} {c.unit} ({c.category})"
                else:
                    brief = f"{c.item} · done ({c.category})"
                await send_message_fn(
                    user.chat_id,
                    f"Auto-logged recurring #{c.id}: {brief}",
                )
            logged_count += 1
        except Exception as exc:
            logger.exception("Failed running recurring rule id=%s: %s", rule.id, exc)

    return logged_count
