from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.currency.converter import convert_amount
from app.db.repository_protocol import TrackerRepository
from app.domain.models import (
    CategorySpend,
    HabitConsistency,
    HabitGoal,
    LogEntry,
    MonthlyHabitStat,
    MonthlySummary,
    UserProfile,
    WeeklySummary,
)
from app.summary.coach import generate_monthly_coach_tip, generate_weekly_coach_tip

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

    # Expenses & Income (multi-currency rolled into user's home currency)
    total_spent = Decimal("0")
    total_income = Decimal("0")
    cat_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    cat_counts: dict[str, int] = defaultdict(int)
    spending_dates: set[date] = set()
    expense_count = 0
    top_expense: LogEntry | None = None
    top_converted = Decimal("0")

    for entry in entries:
        if entry.kind == "income" and entry.amount is not None:
            total_income += convert_amount(entry.amount, entry.currency, user.currency)
            continue
        if entry.kind == "expense" and entry.amount is not None:
            conv = convert_amount(entry.amount, entry.currency, user.currency)
            expense_count += 1
            total_spent += conv
            cat_totals[entry.category] += conv
            cat_counts[entry.category] += 1
            spending_dates.add(entry.occurred_at.astimezone(tz).date())
            if top_expense is None or conv > top_converted:
                top_expense = entry
                top_converted = conv

    prev_week_spent = sum(
        (
            convert_amount(e.amount, e.currency, user.currency)
            for e in prev_entries
            if e.kind == "expense" and e.amount is not None
        ),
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
    goals_by_item: dict[str, HabitGoal] = {
        g.item: g for g in await repo.list_habit_goals(user.id)
    }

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
        goal_status = _evaluate_weekly_goal(
            goals_by_item.get(item_name), days_active, total_val
        )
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
                goal_status=goal_status,
            )
        )

    habits.sort(key=lambda h: (-h.days_active, -h.entries_count, h.item))

    summary = WeeklySummary(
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
        total_income=total_income,
    )
    summary.coach_tip = generate_weekly_coach_tip(summary)
    return summary


def format_weekly_summary(summary: WeeklySummary) -> str:
    date_span = f"{summary.week_start.strftime('%d %b')} – {summary.week_end.strftime('%d %b')}"
    lines: list[str] = [f"Sunday Summary ({date_span})"]

    if summary.expense_count == 0 and summary.total_income == 0 and not summary.habits:
        lines.append("")
        lines.append("Nothing logged this week yet.")
        lines.append('Send notes like "auto 140", "gym 45m", or "walk 5200" anytime.')
        return "\n".join(lines)

    # Spending & Income block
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
    if summary.total_income > 0:
        inc_str = format_currency(summary.total_income, summary.currency)
        net = summary.total_income - summary.total_spent
        rate = round(float((net / summary.total_income) * Decimal("100")))
        lines.append(
            f"Income: {inc_str} · Net: {format_currency(net, summary.currency)} ({rate}% saved)"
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
            goal_part = f" [{habit.goal_status}]" if habit.goal_status else ""
            lines.append(
                f"• {habit.item}: {habit.days_active}/7d{vol_part} · {dots}{delta}{goal_part}"
            )

    if summary.coach_tip:
        lines.append("")
        lines.append(f"Coach: {summary.coach_tip}")

    return "\n".join(lines)


def _evaluate_weekly_goal(
    goal: HabitGoal | None, days_active: int, total_value: float
) -> str | None:
    if goal is None:
        return None
    if goal.period == "week":
        target = int(round(goal.target_value))
        mark = "✓" if days_active >= target else f"{days_active}/{target}"
        return f"goal {target}x/wk: {mark}"
    # Daily average target
    avg = total_value / 7.0
    mark = "✓" if avg >= goal.target_value else f"{format_number(avg)}/{format_number(goal.target_value)}"
    return f"goal {format_number(goal.target_value)}/d: {mark}"


def get_month_bounds_utc(
    reference_utc: datetime, tz_name: str
) -> tuple[int, int, int, datetime, datetime]:
    if reference_utc.tzinfo is None:
        reference_utc = reference_utc.replace(tzinfo=timezone.utc)
    tz = safe_zoneinfo(tz_name)
    local_d = reference_utc.astimezone(tz).date()
    days_in_month = calendar.monthrange(local_d.year, local_d.month)[1]
    start_local = datetime(local_d.year, local_d.month, 1, 0, 0, tzinfo=tz)
    if local_d.month == 12:
        end_local = datetime(local_d.year + 1, 1, 1, 0, 0, tzinfo=tz)
    else:
        end_local = datetime(local_d.year, local_d.month + 1, 1, 0, 0, tzinfo=tz)
    return (
        local_d.year,
        local_d.month,
        days_in_month,
        start_local.astimezone(timezone.utc),
        end_local.astimezone(timezone.utc),
    )


async def build_monthly_summary(
    repo: TrackerRepository,
    user: UserProfile,
    reference_utc: datetime | None = None,
) -> MonthlySummary:
    if user.id is None:
        raise ValueError("UserProfile.id must be set before building monthly summary")
    now_utc = reference_utc or datetime.now(timezone.utc)
    tz = safe_zoneinfo(user.timezone)
    year, month, days_in_month, start_utc, end_utc = get_month_bounds_utc(
        now_utc, user.timezone
    )
    prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)
    prev_start_utc = datetime(prev_year, prev_month, 1, 0, 0, tzinfo=tz).astimezone(
        timezone.utc
    )

    entries = await repo.list_entries_between(user.id, start_utc, end_utc)
    prev_entries = await repo.list_entries_between(user.id, prev_start_utc, start_utc)
    goals_by_item: dict[str, HabitGoal] = {
        g.item: g for g in await repo.list_habit_goals(user.id)
    }

    total_spent = Decimal("0")
    total_income = Decimal("0")
    cat_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    cat_counts: dict[str, int] = defaultdict(int)
    spending_dates: set[date] = set()
    expense_count = 0
    top_expense: LogEntry | None = None
    top_converted = Decimal("0")

    for entry in entries:
        if entry.kind == "income" and entry.amount is not None:
            total_income += convert_amount(entry.amount, entry.currency, user.currency)
            continue
        if entry.kind == "expense" and entry.amount is not None:
            conv = convert_amount(entry.amount, entry.currency, user.currency)
            expense_count += 1
            total_spent += conv
            cat_totals[entry.category] += conv
            cat_counts[entry.category] += 1
            spending_dates.add(entry.occurred_at.astimezone(tz).date())
            if top_expense is None or conv > top_converted:
                top_expense = entry
                top_converted = conv

    prev_month_spent = sum(
        (
            convert_amount(e.amount, e.currency, user.currency)
            for e in prev_entries
            if e.kind == "expense" and e.amount is not None
        ),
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

    habit_groups: dict[str, list[LogEntry]] = defaultdict(list)
    for entry in entries:
        if entry.kind == "habit":
            habit_groups[entry.item].append(entry)

    habits: list[MonthlyHabitStat] = []
    weeks_in_month = days_in_month / 7.0
    for item_name, group in habit_groups.items():
        active_dates = {e.occurred_at.astimezone(tz).date() for e in group}
        total_val = sum(e.value for e in group if e.value is not None)
        unit_counts: dict[str, int] = defaultdict(int)
        for e in group:
            if e.unit:
                unit_counts[e.unit] += 1
        dominant_unit = (
            max(unit_counts.items(), key=lambda kv: kv[1])[0] if unit_counts else None
        )
        goal = goals_by_item.get(item_name)
        goal_status: str | None = None
        if goal is not None:
            if goal.period == "week":
                expected = max(1, round(goal.target_value * weeks_in_month))
                mark = "✓" if len(active_dates) >= expected else f"{len(active_dates)}/{expected}"
                goal_status = f"monthly goal: {mark}"
            else:
                avg = total_val / days_in_month
                mark = "✓" if avg >= goal.target_value else f"{format_number(avg)}/{format_number(goal.target_value)}"
                goal_status = f"goal {format_number(goal.target_value)}/d: {mark}"

        habits.append(
            MonthlyHabitStat(
                item=item_name,
                category=group[0].category,
                days_active=len(active_dates),
                days_in_month=days_in_month,
                total_value=total_val,
                unit=dominant_unit,
                entries_count=len(group),
                goal_status=goal_status,
            )
        )

    habits.sort(key=lambda h: (-h.days_active, -h.entries_count, h.item))

    summary = MonthlySummary(
        year=year,
        month=month,
        days_in_month=days_in_month,
        currency=user.currency,
        timezone=user.timezone,
        total_spent=total_spent,
        prev_month_spent=prev_month_spent,
        expense_count=expense_count,
        spending_days=len(spending_dates),
        categories=categories,
        top_expense=top_expense,
        habits=habits,
        total_income=total_income,
    )
    summary.coach_tip = generate_monthly_coach_tip(summary)
    return summary


def format_monthly_summary(summary: MonthlySummary) -> str:
    month_label = date(summary.year, summary.month, 1).strftime("%B %Y")
    lines: list[str] = [f"Monthly Recap ({month_label})"]

    if summary.expense_count == 0 and summary.total_income == 0 and not summary.habits:
        lines.append("")
        lines.append("Nothing logged this month yet.")
        return "\n".join(lines)

    lines.append("")
    spent_str = format_currency(summary.total_spent, summary.currency)
    delta_str = ""
    if summary.prev_month_spent > 0:
        pct = (
            (summary.total_spent - summary.prev_month_spent) / summary.prev_month_spent
        ) * 100
        sign = "+" if pct >= 0 else ""
        delta_str = f", {sign}{pct:.0f}% vs last mo"
    lines.append(
        f"Spending: {spent_str} ({summary.expense_count} logs, {summary.spending_days}d{delta_str})"
    )
    if summary.total_income > 0:
        inc_str = format_currency(summary.total_income, summary.currency)
        net = summary.total_income - summary.total_spent
        rate = round(float((net / summary.total_income) * Decimal("100")))
        lines.append(
            f"Income: {inc_str} · Net: {format_currency(net, summary.currency)} ({rate}% saved)"
        )

    for cat in summary.categories[:6]:
        cat_amt = format_currency(cat.total, summary.currency)
        lines.append(f"• {cat.category}: {cat_amt} ({cat.share_pct:.0f}%)")

    if summary.top_expense is not None and summary.top_expense.amount is not None:
        top_amt = format_currency(summary.top_expense.amount, summary.currency)
        lines.append(f"Top expense: {summary.top_expense.item} {top_amt}")

    lines.append("")
    if not summary.habits:
        lines.append("Habits: none logged this month.")
    else:
        lines.append("Habits:")
        for h in summary.habits:
            vol_part = ""
            if h.unit and h.unit != "count":
                vol_part = f" · {format_number(h.total_value)} {h.unit}"
            goal_part = f" [{h.goal_status}]" if h.goal_status else ""
            lines.append(
                f"• {h.item}: {h.days_active}/{h.days_in_month}d{vol_part}{goal_part}"
            )

    if summary.coach_tip:
        lines.append("")
        lines.append(f"Coach: {summary.coach_tip}")

    return "\n".join(lines)


def format_today_snapshot(
    entries: list[LogEntry], user: UserProfile, local_today: date
) -> str:
    header = f"Today ({local_today.strftime('%a, %d %b')})"
    if not entries:
        return f"{header}\nNo entries logged today yet."

    expenses = [e for e in entries if e.kind == "expense" and e.amount is not None]
    incomes = [e for e in entries if e.kind == "income" and e.amount is not None]
    habits = [e for e in entries if e.kind == "habit"]

    lines: list[str] = [header]
    if expenses:
        total = sum(
            (convert_amount(e.amount, e.currency, user.currency) for e in expenses if e.amount is not None),
            Decimal("0"),
        )
        lines.append(f"Spent: {format_currency(total, user.currency)}")
        for e in expenses:
            amt_str = format_currency(e.amount or Decimal("0"), e.currency)
            lines.append(f"• #{e.id} {e.item}: {amt_str} ({e.category})")

    if incomes:
        inc_total = sum(
            (convert_amount(e.amount, e.currency, user.currency) for e in incomes if e.amount is not None),
            Decimal("0"),
        )
        lines.append(f"Income: +{format_currency(inc_total, user.currency)}")
        for inc in incomes:
            amt_str = format_currency(inc.amount or Decimal("0"), inc.currency)
            lines.append(f"• #{inc.id} {inc.item}: +{amt_str}")

    if habits:
        lines.append("Habits:")
        for h in habits:
            if h.value is not None and h.unit and h.unit != "count":
                val_str = f"{format_number(h.value)} {h.unit}"
            else:
                val_str = "done"
            lines.append(f"• #{h.id} {h.item}: {val_str}")

    return "\n".join(lines)


def compute_habit_streaks(
    entries: list[LogEntry],
    tz_name: str,
    reference_utc: datetime,
) -> dict[str, int]:
    """Compute active consecutive-day streak per habit (counting back from today or yesterday)."""
    if reference_utc.tzinfo is None:
        reference_utc = reference_utc.replace(tzinfo=timezone.utc)
    tz = safe_zoneinfo(tz_name)
    local_today = reference_utc.astimezone(tz).date()

    days_by_habit: dict[str, set[date]] = defaultdict(set)
    for e in entries:
        if e.kind == "habit":
            days_by_habit[e.item].add(e.occurred_at.astimezone(tz).date())

    streaks: dict[str, int] = {}
    for item, active_days in days_by_habit.items():
        if local_today in active_days:
            cursor = local_today
        elif (local_today - timedelta(days=1)) in active_days:
            cursor = local_today - timedelta(days=1)
        else:
            continue

        count = 0
        while cursor in active_days:
            count += 1
            cursor -= timedelta(days=1)
        if count > 0:
            streaks[item] = count

    return streaks
