from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from app.currency.converter import convert_amount
from app.db.repository_protocol import TrackerRepository
from app.domain.models import LogEntry, UserProfile
from app.parser.categories import EXPENSE_CATEGORY_KEYWORDS, HABIT_SPECS
from app.parser.tags import extract_tags
from app.summary.service import (
    format_currency,
    format_number,
    get_day_bounds_utc,
    get_month_bounds_utc,
    get_week_bounds_utc,
    safe_zoneinfo,
)

KNOWN_CATEGORIES = set(EXPENSE_CATEGORY_KEYWORDS.values()) | {
    "food",
    "transport",
    "groceries",
    "bills",
    "shopping",
    "personal",
    "health",
    "entertainment",
    "other",
    "fitness",
    "mindfulness",
    "reading",
    "learning",
    "hydration",
    "recovery",
    "nutrition",
}

_QUERY_START_RE = re.compile(
    r"^\s*(?:how\s+(?:much|many)|what(?:'s|\s+is|\s+are|\s+was|\s+were)?|"
    r"show(?:\s+me)?|list|get|find|compare|total|"
    r"last\s+\d+|recent(?:\s+\d+)?|latest(?:\s+\d+)?|"
    r"biggest|largest|highest|top\s+(?:expense|spend))\b",
    re.IGNORECASE,
)

_LAST_N_RE = re.compile(
    r"\b(?:last|recent|latest)\s+(?P<n>\d{1,2})\s*(?P<kind>expenses?|spends?|spending|habits?|logs?|entries?|items?)?\b",
    re.IGNORECASE,
)

_COMPARE_RE = re.compile(
    r"\bcompare\b|\bvs\.?\s+(?:last|prev(?:ious)?)\s+(?:week|month)\b",
    re.IGNORECASE,
)

_BIGGEST_RE = re.compile(
    r"\b(?:biggest|largest|highest|max|top)\s+(?:single\s+)?(?:expense|spend|purchase|cost)\b",
    re.IGNORECASE,
)

_HABIT_Q_RE = re.compile(
    r"\bhow\s+many\s+(?:days|times|sessions|hours?|hrs?|mins?|minutes?|steps|pages|km)?\b",
    re.IGNORECASE,
)


def is_probable_query(text: str) -> bool:
    """Return True if a message reads like a question about logged data."""
    s = text.strip()
    if not s or s.startswith("/"):
        return False
    if _QUERY_START_RE.search(s):
        return True
    if s.endswith("?") and re.search(
        r"\b(?:spend|spent|cost|expense|income|earned|saved|savings|gym|walk|run|read|sleep|habit|total|month|week|today)\b",
        s,
        re.IGNORECASE,
    ):
        return True
    if "#" in s and re.search(r"\b(?:spend|spent|total|expenses?|list|show|how\s+much)\b", s, re.IGNORECASE):
        return True
    if re.search(r"\b(?:this|last)\s+(?:week|month)\s+vs\b", s, re.IGNORECASE):
        return True
    return False


def _resolve_period(
    text: str, now_utc: datetime, tz_name: str
) -> tuple[str, datetime, datetime, datetime, datetime]:
    """Return (label, start_utc, end_utc, prev_start_utc, prev_end_utc)."""
    low = text.lower()
    tz = safe_zoneinfo(tz_name)

    if "yesterday" in low:
        local_today = now_utc.astimezone(tz).date()
        yday = local_today - timedelta(days=1)
        start = datetime.combine(yday, time.min, tzinfo=tz).astimezone(timezone.utc)
        end = datetime.combine(local_today, time.min, tzinfo=tz).astimezone(timezone.utc)
        prev_start = datetime.combine(
            yday - timedelta(days=1), time.min, tzinfo=tz
        ).astimezone(timezone.utc)
        return "yesterday", start, end, prev_start, start

    if "today" in low:
        _, start, end = get_day_bounds_utc(now_utc, tz_name)
        local_today = now_utc.astimezone(tz).date()
        prev_start = datetime.combine(
            local_today - timedelta(days=1), time.min, tzinfo=tz
        ).astimezone(timezone.utc)
        return "today", start, end, prev_start, start

    if "this week" in low:
        ws, _, start, end = get_week_bounds_utc(now_utc, tz_name)
        prev_start = datetime.combine(ws - timedelta(days=7), time.min, tzinfo=tz).astimezone(
            timezone.utc
        )
        return "this week", start, end, prev_start, start

    if "last week" in low or "previous week" in low:
        ws, _, this_start, _ = get_week_bounds_utc(now_utc, tz_name)
        prev_ws = ws - timedelta(days=7)
        start = datetime.combine(prev_ws, time.min, tzinfo=tz).astimezone(timezone.utc)
        prev2 = datetime.combine(prev_ws - timedelta(days=7), time.min, tzinfo=tz).astimezone(
            timezone.utc
        )
        return "last week", start, this_start, prev2, start

    if "week" in low:
        ws, _, start, end = get_week_bounds_utc(now_utc, tz_name)
        prev_start = datetime.combine(ws - timedelta(days=7), time.min, tzinfo=tz).astimezone(
            timezone.utc
        )
        return "this week", start, end, prev_start, start

    if "this month" in low:
        year, month, _, start, end = get_month_bounds_utc(now_utc, tz_name)
        py, pm = (year - 1, 12) if month == 1 else (year, month - 1)
        prev_start = datetime(py, pm, 1, 0, 0, tzinfo=tz).astimezone(timezone.utc)
        return "this month", start, end, prev_start, start

    if "last month" in low or "previous month" in low:
        year, month, _, this_start, _ = get_month_bounds_utc(now_utc, tz_name)
        py, pm = (year - 1, 12) if month == 1 else (year, month - 1)
        p2y, p2m = (py - 1, 12) if pm == 1 else (py, pm - 1)
        start = datetime(py, pm, 1, 0, 0, tzinfo=tz).astimezone(timezone.utc)
        prev_start = datetime(p2y, p2m, 1, 0, 0, tzinfo=tz).astimezone(timezone.utc)
        label = date(py, pm, 1).strftime("%B %Y")
        return label, start, this_start, prev_start, start

    # Default period for queries is current month
    year, month, _, start, end = get_month_bounds_utc(now_utc, tz_name)
    py, pm = (year - 1, 12) if month == 1 else (year, month - 1)
    prev_start = datetime(py, pm, 1, 0, 0, tzinfo=tz).astimezone(timezone.utc)
    if "month" in low:
        return "this month", start, end, prev_start, start
    return f"{date(year, month, 1).strftime('%B')}", start, end, prev_start, start


def _extract_filter_category_or_item(
    text: str, alias_map: dict[str, str]
) -> tuple[str | None, str | None, str | None]:
    """Return (category_filter, expense_item_filter, habit_item_filter)."""
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", " ", text.lower())
    tokens = [t for t in cleaned.split() if t]

    stop_words = {
        "how", "much", "many", "did", "do", "i", "spend", "spent", "spending",
        "on", "for", "in", "this", "last", "previous", "month", "week", "today",
        "yesterday", "total", "was", "is", "my", "the", "a", "an", "to", "go",
        "days", "times", "sessions", "biggest", "largest", "highest", "top",
        "expense", "expenses", "habit", "habits", "logs", "entries", "what",
        "show", "me", "list", "compare", "vs", "have", "has", "been",
    }

    habit_item: str | None = None
    expense_cat: str | None = None
    expense_item: str | None = None

    for tok in tokens:
        if tok in stop_words:
            continue
        if tok in alias_map:
            expense_cat = alias_map[tok]
            continue
        if tok in HABIT_SPECS:
            habit_item = HABIT_SPECS[tok].canonical_item
            continue
        if tok in KNOWN_CATEGORIES:
            expense_cat = tok
            continue
        if tok in EXPENSE_CATEGORY_KEYWORDS:
            expense_item = tok
            continue

    return expense_cat, expense_item, habit_item


async def answer_natural_query(
    repo: TrackerRepository,
    user: UserProfile,
    text: str,
    now_utc: datetime,
) -> str | None:
    """Answer plain-English questions about the user's spending & habits."""
    if user.id is None or not is_probable_query(text):
        return None

    low = text.lower().strip()
    tz = safe_zoneinfo(user.timezone)
    aliases = {a.alias_key: a.category for a in await repo.list_user_aliases(user.id)}

    # 0. Hashtag query ("how much did I spend on #goa?")
    _, query_tags = extract_tags(text)
    if query_tags:
        tag = query_tags[0]
        tagged_ids = set(await repo.list_entry_ids_by_tag(user.id, tag))
        if not tagged_ids:
            return f"No entries tagged #{tag} yet."
        all_entries = await repo.list_all_entries_for_user(user.id)
        matched = [e for e in all_entries if e.id in tagged_ids]
        expenses = [e for e in matched if e.kind == "expense" and e.amount is not None]
        total = sum(
            (convert_amount(e.amount, e.currency, user.currency) for e in expenses if e.amount is not None),
            Decimal("0"),
        )
        lines = [
            f"Tag #{tag}: {format_currency(total, user.currency)} across {len(expenses)} expense(s) ({len(matched)} total logs)."
        ]
        for e in list(reversed(expenses))[:5]:
            d_str = e.occurred_at.astimezone(tz).strftime("%d %b")
            lines.append(f"• {d_str} · {e.item} {format_currency(e.amount or Decimal('0'), e.currency)}")
        return "\n".join(lines)

    # 1. "last N expenses/habits/logs"
    last_m = _LAST_N_RE.search(low)
    if last_m or re.search(r"^(?:recent|latest)\s+(?:expenses?|habits?|logs?)\b", low):
        n = int(last_m.group("n")) if last_m else 5
        n = max(1, min(n, 20))
        kind_raw = (last_m.group("kind") if last_m else low) or ""
        filter_kind: str | None = None
        if any(w in kind_raw for w in ("expense", "spend")):
            filter_kind = "expense"
        elif "habit" in kind_raw:
            filter_kind = "habit"

        all_entries = await repo.list_all_entries_for_user(user.id)
        if filter_kind:
            all_entries = [e for e in all_entries if e.kind == filter_kind]
        recent = list(reversed(all_entries))[:n]
        if not recent:
            noun = f"{filter_kind}s" if filter_kind else "entries"
            return f"No {noun} logged yet."

        label = f"{filter_kind}s" if filter_kind else "logs"
        lines = [f"Last {len(recent)} {label}:"]
        for e in recent:
            d_str = e.occurred_at.astimezone(tz).strftime("%d %b")
            if e.kind == "expense" and e.amount is not None:
                amt = format_currency(e.amount, e.currency)
                lines.append(f"• {d_str} · {e.item} {amt} ({e.category})")
            elif e.value is not None and e.unit and e.unit != "count":
                lines.append(f"• {d_str} · {e.item} {format_number(e.value)} {e.unit}")
            else:
                lines.append(f"• {d_str} · {e.item} (done)")
        return "\n".join(lines)

    period_label, start_utc, end_utc, prev_start_utc, prev_end_utc = _resolve_period(
        low, now_utc, user.timezone
    )
    entries = await repo.list_entries_between(user.id, start_utc, end_utc)

    # 2. "compare this month vs last month" / "this week vs last week"
    if _COMPARE_RE.search(low):
        prev_entries = await repo.list_entries_between(user.id, prev_start_utc, prev_end_utc)
        cur_spent = sum(
            (e.amount for e in entries if e.kind == "expense" and e.amount is not None),
            Decimal("0"),
        )
        prev_spent = sum(
            (e.amount for e in prev_entries if e.kind == "expense" and e.amount is not None),
            Decimal("0"),
        )
        cur_habits = sum(1 for e in entries if e.kind == "habit")
        prev_habits = sum(1 for e in prev_entries if e.kind == "habit")

        prev_label = "previous week" if "week" in low else "previous month"
        cur_str = format_currency(cur_spent, user.currency)
        prev_str = format_currency(prev_spent, user.currency)
        if prev_spent > 0:
            pct = ((cur_spent - prev_spent) / prev_spent) * 100
            sign = "+" if pct > 0 else ""
            spend_line = f"Spending: {cur_str} vs {prev_str} ({sign}{pct:.0f}%)"
        else:
            spend_line = f"Spending: {cur_str} vs {prev_str}"

        return (
            f"Comparison ({period_label} vs {prev_label}):\n"
            f"• {spend_line}\n"
            f"• Habit logs: {cur_habits} vs {prev_habits}"
        )

    # 3. "biggest expense this month"
    if _BIGGEST_RE.search(low):
        expenses = [e for e in entries if e.kind == "expense" and e.amount is not None]
        if not expenses:
            return f"No expenses logged for {period_label}."
        top = max(expenses, key=lambda e: e.amount or Decimal("0"))
        d_str = top.occurred_at.astimezone(tz).strftime("%a, %d %b")
        return (
            f"Biggest expense {period_label}: "
            f"{top.item} · {format_currency(top.amount or Decimal('0'), top.currency)} "
            f"({top.category}, {d_str})"
        )

    cat_filter, exp_item_filter, habit_filter = _extract_filter_category_or_item(
        low, aliases
    )

    # 4. Habit frequency / total query ("how many days did I go to the gym this week?")
    if habit_filter and (
        _HABIT_Q_RE.search(low)
        or "how much" in low
        or "total" in low
        or "did i" in low
        or low.endswith("?")
    ):
        matched = [e for e in entries if e.kind == "habit" and e.item == habit_filter]
        if not matched:
            return f"You haven't logged {habit_filter} for {period_label} yet."
        active_days = {e.occurred_at.astimezone(tz).date() for e in matched}
        total_val = sum(e.value for e in matched if e.value is not None)
        unit = next((e.unit for e in matched if e.unit), None)
        vol_str = (
            f" ({format_number(total_val)} {unit} total)"
            if unit and unit != "count"
            else ""
        )
        day_word = "day" if len(active_days) == 1 else "days"
        return (
            f"You logged {habit_filter} on {len(active_days)} {day_word} "
            f"{period_label}{vol_str} — {len(matched)} session(s)."
        )

    # 5. Income / savings query
    if re.search(r"\b(?:income|earned|salary|saved|savings)\b", low):
        inc = sum(
            (convert_amount(e.amount, e.currency, user.currency) for e in entries if e.kind == "income" and e.amount is not None),
            Decimal("0"),
        )
        spent = sum(
            (convert_amount(e.amount, e.currency, user.currency) for e in entries if e.kind == "expense" and e.amount is not None),
            Decimal("0"),
        )
        if inc == 0:
            return f"No income logged for {period_label}. Try 'salary 60000' or 'refund 450'."
        net = inc - spent
        rate = round(float((net / inc) * Decimal("100")))
        return (
            f"Cash flow ({period_label}):\n"
            f"• Income: {format_currency(inc, user.currency)}\n"
            f"• Spent: {format_currency(spent, user.currency)}\n"
            f"• Net saved: {format_currency(net, user.currency)} ({rate}%)"
        )

    # 6. Spending total / category / item query
    if re.search(r"\b(?:spend|spent|spending|cost|total|much)\b", low):
        expenses = [e for e in entries if e.kind == "expense" and e.amount is not None]
        scope_label = ""
        if exp_item_filter:
            expenses = [
                e for e in expenses if exp_item_filter in e.item.lower()
            ]
            scope_label = f" on {exp_item_filter}"
        elif cat_filter:
            expenses = [e for e in expenses if e.category == cat_filter]
            scope_label = f" on {cat_filter}"

        total = sum(
            (convert_amount(e.amount, e.currency, user.currency) for e in expenses if e.amount is not None),
            Decimal("0"),
        )
        if not expenses:
            return f"₹0 spent{scope_label} {period_label}." if user.currency == "INR" else (
                f"{format_currency(Decimal('0'), user.currency)} spent{scope_label} {period_label}."
            )
        log_word = "log" if len(expenses) == 1 else "logs"
        return (
            f"You spent {format_currency(total, user.currency)}{scope_label} "
            f"{period_label} ({len(expenses)} {log_word})."
        )

    return None
