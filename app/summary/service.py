from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.db.repository_protocol import TrackerRepository
from app.domain.models import (
    CategorySpend,
    HabitConsistency,
    LogEntry,
    UserProfile,
    WeeklySummary,
)

CURRENCY_PREFIX = {
    "INR": "₹",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
}


def safe_zoneinfo(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def format_currency(amount: Decimal, currency: str) -> str:
    prefix = CURRENCY_PREFIX.get(currency.upper(), f"{currency.upper()} ")
    quantized = amount.quantize(Decimal("0.01"))
    if quantized == quantized.to_integral():
        return f"{prefix}{int(quantized):,}"
    return f"{prefix}{quantized:,.2f}"


def format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-6:
        return f"{int(round(value)):,}"
    return f"{value:,.1f}".rstrip("0").rstrip(".")


def get_week_bounds_utc(
    reference_utc: datetime, tz_name: str
) -> tuple[date, date, datetime, datetime]:
    """Return (week_start_local, week_end_local, start_utc, end_utc) for Mon-Sun."""
    if reference_utc.tzinfo is None:
        reference_utc = reference_utc.replace(tzinfo=timezone.utc)
    tz = safe_zoneinfo(tz_name)
    local_dt = reference_utc.astimezone(tz)
    local_date = local_dt.date()
    week_start = local_date - timedelta(days=local_date.weekday())
    week_end = week_start + timedelta(days=6)

    start_local = datetime.combine(week_start, time.min, tzinfo=tz)
    end_local = datetime.combine(week_end + timedelta(days=1), time.min, tzinfo=tz)
    return (
        week_start,
        week_end,
        start_local.astimezone(timezone.utc),
        end_local.astimezone(timezone.utc),
    )


def get_day_bounds_utc(
    reference_utc: datetime, tz_name: str
) -> tuple[date, datetime, datetime]:
    if reference_utc.tzinfo is None:
        reference_utc = reference_utc.replace(tzinfo=timezone.utc)
    tz = safe_zoneinfo(tz_name)
    local_date = reference_utc.astimezone(tz).date()
    start_local = datetime.combine(local_date, time.min, tzinfo=tz)
    end_local = datetime.combine(local_date + timedelta(days=1), time.min, tzinfo=tz)
    return (
        local_date,
        start_local.astimezone(timezone.utc),
        end_local.astimezone(timezone.utc),
    )


async def build_weekly_summary(
    repo: TrackerRepository,
    user: UserProfile,
    reference_utc: datetime | None = None,
) -> WeeklySummary:
    if user.id is None:
        raise ValueError("UserProfile.id must be set before building summary")
    now_utc = reference_utc or datetime.now(timezone.utc)
    tz = safe_zoneinfo(user.timezone)

    week_start, week_end, start_utc, end_utc = get_week_bounds_utc(now_utc, user.timezone)
    prev_start_utc = (
        datetime.combine(week_start - timedelta(days=7), time.min, tzinfo=tz)
    ).astimezone(timezone.utc)

    entries = await repo.list_entries_between(user.id, start_utc, end_utc)
    prev_entries = await repo.list_entries_between(user.id, prev_start_utc, start_utc)

    # Expenses
    total_spent = Decimal("0")
    cat_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    cat_counts: dict[str, int] = defaultdict(int)
    spending_dates: set[date] = set()
    expense_count = 0
    top_expense: LogEntry | None = None

    for entry in entries:
        if entry.kind == "expense" and entry.amount is not None:
            expense_count += 1
            total_spent += entry.amount
            cat_totals[entry.category] += entry.amount
            cat_counts[entry.category] += 1
            spending_dates.add(entry.occurred_at.astimezone(tz).date())
            if top_expense is None or (
                top_expense.amount is not None and entry.amount > top_expense.amount
            ):
                top_expense = entry

    prev_week_spent = sum(
        (e.amount for e in prev_entries if e.kind == "expense" and e.amount is not None),
        Decimal("0"),
    )

    categories: list[CategorySpend] = []
    for cat, cat_sum in sorted(cat_totals.items(), key=lambda kv: kv[1], reverse=True):
        share = float((cat_sum / total_spent) * 100) if total_spent > 0 else 0.0
        categories.append(
            CategorySpend(
                category=cat,
                total=cat_sum,
                count=cat_counts[cat],
                share_pct=round(share, 1),
            )
        )

    # Habits
    prev_habit_days: dict[str, set[date]] = defaultdict(set)
    for entry in prev_entries:
        if entry.kind == "habit":
            prev_habit_days[entry.item].add(entry.occurred_at.astimezone(tz).date())

    habit_groups: dict[str, list[LogEntry]] = defaultdict(list)
    for entry in entries:
        if entry.kind == "habit":
            habit_groups[entry.item].append(entry)

    habits: list[HabitConsistency] = []
    for item_name, group in habit_groups.items():
        day_mask = [False] * 7
        total_val = 0.0
        unit_counts: dict[str, int] = defaultdict(int)
        category = group[0].category

        for entry in group:
            local_d = entry.occurred_at.astimezone(tz).date()
            idx = (local_d - week_start).days
            if 0 <= idx < 7:
                day_mask[idx] = True
            if entry.value is not None:
                total_val += entry.value
            if entry.unit:
                unit_counts[entry.unit] += 1

        dominant_unit = (
            max(unit_counts.items(), key=lambda kv: kv[1])[0] if unit_counts else None
        )
        days_active = sum(1 for hit in day_mask if hit)
        habits.append(
            HabitConsistency(
                item=item_name,
                category=category,
                days_active=days_active,
                total_days=7,
                day_mask=day_mask,
                total_value=total_val,
                unit=dominant_unit,
                entries_count=len(group),
                prev_days_active=len(prev_habit_days.get(item_name, set())),
            )
        )

    habits.sort(key=lambda h: (-h.days_active, -h.entries_count, h.item))

    return WeeklySummary(
        week_start=week_start,
        week_end=week_end,
        currency=user.currency,
        timezone=user.timezone,
        total_spent=total_spent,
        prev_week_spent=prev_week_spent,
        weekly_budget=user.weekly_budget,
        expense_count=expense_count,
        spending_days=len(spending_dates),
        categories=categories,
        top_expense=top_expense,
        habits=habits,
    )


def format_weekly_summary(summary: WeeklySummary) -> str:
    date_span = f"{summary.week_start.strftime('%d %b')} – {summary.week_end.strftime('%d %b')}"
    lines: list[str] = [f"Sunday Summary ({date_span})"]

    if summary.expense_count == 0 and not summary.habits:
        lines.append("")
        lines.append("Nothing logged this week yet.")
        lines.append('Send notes like "auto 140", "gym 45m", or "walk 5200" anytime.')
        return "\n".join(lines)

    # Spending block
    lines.append("")
    spent_str = format_currency(summary.total_spent, summary.currency)
    delta_str = ""
    if summary.prev_week_spent > 0:
        pct = ((summary.total_spent - summary.prev_week_spent) / summary.prev_week_spent) * 100
        sign = "+" if pct >= 0 else ""
        delta_str = f", {sign}{pct:.0f}% vs last wk"
    lines.append(
        f"Spending: {spent_str} ({summary.expense_count} logs, {summary.spending_days}d{delta_str})"
    )

    if summary.weekly_budget is not None and summary.weekly_budget > 0:
        budget_str = format_currency(summary.weekly_budget, summary.currency)
        used_pct = (summary.total_spent / summary.weekly_budget) * 100
        status = "over budget" if summary.total_spent > summary.weekly_budget else "of budget"
        lines.append(f"Budget: {spent_str} / {budget_str} ({used_pct:.0f}% {status})")

    for cat in summary.categories[:5]:
        cat_amt = format_currency(cat.total, summary.currency)
        lines.append(f"• {cat.category}: {cat_amt} ({cat.share_pct:.0f}%)")

    if summary.top_expense is not None and summary.top_expense.amount is not None:
        top_amt = format_currency(summary.top_expense.amount, summary.currency)
        lines.append(f"Top expense: {summary.top_expense.item} {top_amt}")

    # Habits block
    lines.append("")
    if not summary.habits:
        lines.append("Habits: none logged this week.")
    else:
        lines.append("Habits (Mon → Sun):")
        for habit in summary.habits:
            dots = " ".join("●" if hit else "○" for hit in habit.day_mask)
            vol_part = ""
            if habit.unit and habit.unit != "count":
                vol_part = f" · {format_number(habit.total_value)} {habit.unit}"
            elif habit.entries_count > habit.days_active:
                vol_part = f" · {habit.entries_count}x"
            delta = ""
            if habit.prev_days_active > 0:
                diff = habit.days_active - habit.prev_days_active
                if diff != 0:
                    sign = "+" if diff > 0 else ""
                    delta = f" ({sign}{diff}d)"
            lines.append(
                f"• {habit.item}: {habit.days_active}/7d{vol_part} · {dots}{delta}"
            )

    return "\n".join(lines)


def format_today_snapshot(
    entries: list[LogEntry], user: UserProfile, local_today: date
) -> str:
    header = f"Today ({local_today.strftime('%a, %d %b')})"
    if not entries:
        return f"{header}\nNo entries logged today yet."

    expenses = [e for e in entries if e.kind == "expense" and e.amount is not None]
    habits = [e for e in entries if e.kind == "habit"]

    lines: list[str] = [header]
    if expenses:
        total = sum((e.amount for e in expenses if e.amount is not None), Decimal("0"))
        lines.append(f"Spent: {format_currency(total, user.currency)}")
        for e in expenses:
            amt_str = format_currency(e.amount or Decimal("0"), e.currency)
            lines.append(f"• #{e.id} {e.item}: {amt_str} ({e.category})")

    if habits:
        lines.append("Habits:")
        for h in habits:
            if h.value is not None and h.unit and h.unit != "count":
                val_str = f"{format_number(h.value)} {h.unit}"
            else:
                val_str = "done"
            lines.append(f"• #{h.id} {h.item}: {val_str}")

    return "\n".join(lines)
