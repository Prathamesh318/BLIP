from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.db.repository_protocol import TrackerRepository
from app.domain.models import UserProfile
from app.scheduler.recurring_job import format_recurring_rule
from app.summary.service import (
    build_monthly_summary,
    build_weekly_summary,
    safe_zoneinfo,
)


async def build_miniapp_dashboard(
    repo: TrackerRepository,
    user: UserProfile,
    range_name: str = "month",
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Build the complete JSON payload for the private Telegram Mini App dashboard."""
    if user.id is None:
        raise ValueError("UserProfile.id must be set")

    ref_utc = now_utc or datetime.now(timezone.utc)
    tz = safe_zoneinfo(user.timezone)
    local_today = ref_utc.astimezone(tz).date()

    # Summary for selected range (week or month)
    if range_name == "week":
        wk = await build_weekly_summary(repo, user, reference_utc=ref_utc)
        summary_block: dict[str, Any] = {
            "range": "week",
            "label": f"{wk.week_start.strftime('%d %b')} – {wk.week_end.strftime('%d %b')}",
            "total_spent": float(wk.total_spent),
            "prev_spent": float(wk.prev_week_spent),
            "weekly_budget": float(wk.weekly_budget) if wk.weekly_budget is not None else None,
            "expense_count": wk.expense_count,
            "spending_days": wk.spending_days,
            "top_expense": (
                {
                    "item": wk.top_expense.item,
                    "amount": float(wk.top_expense.amount or Decimal("0")),
                    "category": wk.top_expense.category,
                }
                if wk.top_expense is not None
                else None
            ),
            "categories": [
                {
                    "category": c.category,
                    "total": float(c.total),
                    "count": c.count,
                    "share_pct": c.share_pct,
                }
                for c in wk.categories
            ],
        }
    else:
        mo = await build_monthly_summary(repo, user, reference_utc=ref_utc)
        summary_block = {
            "range": "month",
            "label": datetime(mo.year, mo.month, 1).strftime("%B %Y"),
            "total_spent": float(mo.total_spent),
            "prev_spent": float(mo.prev_month_spent),
            "weekly_budget": float(user.weekly_budget) if user.weekly_budget is not None else None,
            "expense_count": mo.expense_count,
            "spending_days": mo.spending_days,
            "top_expense": (
                {
                    "item": mo.top_expense.item,
                    "amount": float(mo.top_expense.amount or Decimal("0")),
                    "category": mo.top_expense.category,
                }
                if mo.top_expense is not None
                else None
            ),
            "categories": [
                {
                    "category": c.category,
                    "total": float(c.total),
                    "count": c.count,
                    "share_pct": c.share_pct,
                }
                for c in mo.categories
            ],
        }

    # 30-day habit & spending heatmap (always last 30 local days ending today)
    start_30_date = local_today - timedelta(days=29)
    start_30_utc = datetime.combine(start_30_date, time.min, tzinfo=tz).astimezone(timezone.utc)
    end_30_utc = datetime.combine(
        local_today + timedelta(days=1), time.min, tzinfo=tz
    ).astimezone(timezone.utc)
    recent_30 = await repo.list_entries_between(user.id, start_30_utc, end_30_utc)

    habit_by_day: dict[str, list[str]] = defaultdict(list)
    habit_count_by_day: dict[str, int] = defaultdict(int)
    spent_by_day: dict[str, float] = defaultdict(float)

    for e in recent_30:
        d_key = e.occurred_at.astimezone(tz).date().isoformat()
        if e.kind == "habit":
            habit_count_by_day[d_key] += 1
            if e.item not in habit_by_day[d_key]:
                habit_by_day[d_key].append(e.item)
        elif e.amount is not None:
            spent_by_day[d_key] += float(e.amount)

    heatmap = []
    for offset in range(30):
        d = start_30_date + timedelta(days=offset)
        key = d.isoformat()
        heatmap.append(
            {
                "date": key,
                "label": d.strftime("%d %b"),
                "weekday": d.strftime("%a"),
                "habit_count": habit_count_by_day.get(key, 0),
                "habits": habit_by_day.get(key, []),
                "spent": round(spent_by_day.get(key, 0.0), 2),
            }
        )

    # Active habit goals with live current-week progress
    wk_now = await build_weekly_summary(repo, user, reference_utc=ref_utc)
    wk_habits = {h.item: h for h in wk_now.habits}
    goals_out = []
    for g in await repo.list_habit_goals(user.id):
        stat = wk_habits.get(g.item)
        if g.period == "week":
            current = stat.days_active if stat else 0
            pct = min(100, round((current / g.target_value) * 100)) if g.target_value > 0 else 0
            hit = current >= g.target_value
        else:
            current = round((stat.total_value / 7.0), 1) if stat else 0.0
            pct = min(100, round((current / g.target_value) * 100)) if g.target_value > 0 else 0
            hit = current >= g.target_value
        goals_out.append(
            {
                "item": g.item,
                "target_value": g.target_value,
                "period": g.period,
                "unit": g.unit,
                "current": current,
                "pct": pct,
                "hit": hit,
            }
        )

    # Recurring rules
    recurring_out = [
        {
            "id": r.id,
            "item": r.item,
            "category": r.category,
            "cadence": r.cadence,
            "summary": format_recurring_rule(r),
        }
        for r in await repo.list_recurring_rules(user_id=user.id, active_only=True)
    ]

    # Editable recent log entries (latest 60)
    all_entries = await repo.list_all_entries_for_user(user.id)
    latest = list(reversed(all_entries))[:60]
    entries_out = []
    for e in latest:
        ld = e.occurred_at.astimezone(tz)
        entries_out.append(
            {
                "id": e.id,
                "kind": e.kind,
                "item": e.item,
                "category": e.category,
                "amount": float(e.amount) if e.amount is not None else None,
                "currency": e.currency,
                "value": e.value,
                "unit": e.unit,
                "date_local": ld.strftime("%Y-%m-%d"),
                "date_label": ld.strftime("%d %b"),
                "time_local": ld.strftime("%H:%M"),
            }
        )

    return {
        "user": {
            "first_name": user.first_name or "Friend",
            "currency": user.currency,
            "timezone": user.timezone,
            "weekly_budget": float(user.weekly_budget) if user.weekly_budget is not None else None,
        },
        "summary": summary_block,
        "heatmap": heatmap,
        "goals": goals_out,
        "recurring": recurring_out,
        "entries": entries_out,
    }
