from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from app.summary.service import safe_zoneinfo

WEEKDAY_MAP: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

_WEEKDAY_ALT = "|".join(sorted(WEEKDAY_MAP.keys(), key=len, reverse=True))

_DATE_TOKEN_CORE = (
    rf"(?:last\s+night|yesterday|yday|today"
    rf"|(?P<n_days>\d{{1,2}})\s+days?\s+ago"
    rf"|(?:(?P<last_kw>last)\s+)?(?:on\s+)?(?P<weekday>{_WEEKDAY_ALT}))"
)

_LEADING_DATE_RE = re.compile(
    rf"^\s*(?:on\s+)?(?P<expr>{_DATE_TOKEN_CORE})(?:[\s,:-]+|$)",
    re.IGNORECASE,
)

_TRAILING_DATE_RE = re.compile(
    rf"(?:^|[\s,:-]+)(?:on\s+)?(?P<expr>{_DATE_TOKEN_CORE})\s*$",
    re.IGNORECASE,
)


@dataclass(slots=True)
class DateExtraction:
    cleaned_text: str
    occurred_at: datetime
    date_label: str | None = None


def _resolve_target_date(
    match: re.Match[str], local_today: date
) -> date | None:
    expr = match.group("expr").strip().lower()
    if expr in {"yesterday", "yday", "last night"}:
        return local_today - timedelta(days=1)
    if expr == "today":
        return local_today

    n_days_raw = match.group("n_days")
    if n_days_raw is not None:
        n_days = int(n_days_raw)
        if 1 <= n_days <= 30:
            return local_today - timedelta(days=n_days)
        return None

    weekday_raw = match.group("weekday")
    if weekday_raw is not None:
        target_wd = WEEKDAY_MAP.get(weekday_raw.lower())
        if target_wd is None:
            return None
        days_ago = (local_today.weekday() - target_wd) % 7
        if days_ago == 0 and match.group("last_kw"):
            days_ago = 7
        return local_today - timedelta(days=days_ago)

    return None


def _format_label(target_date: date, local_today: date) -> str | None:
    if target_date == local_today:
        return None
    if target_date == local_today - timedelta(days=1):
        return "Yesterday"
    return target_date.strftime("%a, %d %b")


def extract_relative_date(
    text: str,
    reference_utc: datetime,
    tz_name: str,
) -> DateExtraction:
    """Extract an optional leading/trailing relative date phrase from a micro-note."""
    if reference_utc.tzinfo is None:
        reference_utc = reference_utc.replace(tzinfo=timezone.utc)

    tz = safe_zoneinfo(tz_name)
    local_today = reference_utc.astimezone(tz).date()
    stripped = text.strip()
    if not stripped:
        return DateExtraction(cleaned_text="", occurred_at=reference_utc, date_label=None)

    match = _LEADING_DATE_RE.match(stripped)
    if match:
        target = _resolve_target_date(match, local_today)
        remainder = stripped[match.end() :].strip()
        if target is not None and remainder:
            occurred = (
                reference_utc
                if target == local_today
                else datetime.combine(target, time(12, 0), tzinfo=tz).astimezone(timezone.utc)
            )
            return DateExtraction(
                cleaned_text=remainder,
                occurred_at=occurred,
                date_label=_format_label(target, local_today),
            )

    match_tail = _TRAILING_DATE_RE.search(stripped)
    if match_tail:
        target = _resolve_target_date(match_tail, local_today)
        remainder = stripped[: match_tail.start()].strip()
        if target is not None and remainder:
            occurred = (
                reference_utc
                if target == local_today
                else datetime.combine(target, time(12, 0), tzinfo=tz).astimezone(timezone.utc)
            )
            return DateExtraction(
                cleaned_text=remainder,
                occurred_at=occurred,
                date_label=_format_label(target, local_today),
            )

    return DateExtraction(cleaned_text=stripped, occurred_at=reference_utc, date_label=None)
