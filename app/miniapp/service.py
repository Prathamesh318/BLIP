from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.bot.group_handler import compute_group_settlements, compute_group_transfer_details
from app.currency.converter import convert_amount
from app.db.repository_protocol import TrackerRepository
from app.domain.models import UserProfile
from app.scheduler.recurring_job import format_recurring_rule
from app.summary.service import (
    build_monthly_summary,
    build_weekly_summary,
    get_month_bounds_utc,
    get_week_bounds_utc,
    safe_zoneinfo,
)


async def build_miniapp_dashboard(
    repo: TrackerRepository,
    user: UserProfile,
    range_name: str = "month",
    now_utc: datetime | None = None,
    month_override: str | None = None,
) -> dict[str, Any]:
    """Build the complete JSON payload for the private Telegram Mini App dashboard."""
    if user.id is None:
        raise ValueError("UserProfile.id must be set")

    ref_utc = now_utc or datetime.now(timezone.utc)
    tz = safe_zoneinfo(user.timezone)
    local_today = ref_utc.astimezone(tz).date()

    # Optional past-month selector: YYYY-MM
    month_ref_utc = ref_utc
    if range_name == "month" and month_override:
        try:
            y_str, m_str = month_override.split("-", 1)
            oy, om = int(y_str), int(m_str)
            if 2000 <= oy <= 2100 and 1 <= om <= 12:
                month_ref_utc = datetime(oy, om, 15, 12, 0, tzinfo=tz).astimezone(timezone.utc)
        except ValueError:
            pass

    # Summary for selected range (week or month)
    if range_name == "week":
        wk = await build_weekly_summary(repo, user, reference_utc=ref_utc)
        summary_block: dict[str, Any] = {
            "range": "week",
            "label": f"{wk.week_start.strftime('%d %b')} – {wk.week_end.strftime('%d %b')}",
            "month_key": f"{local_today.year:04d}-{local_today.month:02d}",
            "total_spent": float(wk.total_spent),
            "total_income": float(wk.total_income),
            "prev_spent": float(wk.prev_week_spent),
            "weekly_budget": float(wk.weekly_budget) if wk.weekly_budget is not None else None,
            "expense_count": wk.expense_count,
            "spending_days": wk.spending_days,
            "coach_tip": wk.coach_tip,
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
        mo = await build_monthly_summary(repo, user, reference_utc=month_ref_utc)
        summary_block = {
            "range": "month",
            "label": datetime(mo.year, mo.month, 1).strftime("%B %Y"),
            "month_key": f"{mo.year:04d}-{mo.month:02d}",
            "total_spent": float(mo.total_spent),
            "total_income": float(mo.total_income),
            "prev_spent": float(mo.prev_month_spent),
            "weekly_budget": float(user.weekly_budget) if user.weekly_budget is not None else None,
            "expense_count": mo.expense_count,
            "spending_days": mo.spending_days,
            "coach_tip": mo.coach_tip,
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

    # Editable recent log entries (latest 60) + tags
    all_entries = await repo.list_all_entries_for_user(user.id)
    latest = list(reversed(all_entries))[:60]
    tags_by_entry = await repo.list_tags_for_entries(
        [e.id for e in latest if e.id is not None]
    )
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
                "tags": tags_by_entry.get(e.id or -1, []),
                "date_local": ld.strftime("%Y-%m-%d"),
                "date_label": ld.strftime("%d %b"),
                "time_local": ld.strftime("%H:%M"),
            }
        )

    # Category budgets with current period utilization
    cat_budgets_out = []
    for cb in await repo.list_category_budgets(user.id):
        if cb.period == "week":
            _, _, s_u, e_u = get_week_bounds_utc(ref_utc, user.timezone)
        else:
            _, _, _, s_u, e_u = get_month_bounds_utc(month_ref_utc, user.timezone)
        p_entries = await repo.list_entries_between(user.id, s_u, e_u)
        spent_c = sum(
            (
                convert_amount(en.amount, en.currency, user.currency)
                for en in p_entries
                if en.kind == "expense" and en.category == cb.category and en.amount is not None
            ),
            Decimal("0"),
        )
        pct_c = round(float((spent_c / cb.limit_amount) * Decimal("100"))) if cb.limit_amount > 0 else 0
        cat_budgets_out.append(
            {
                "category": cb.category,
                "period": cb.period,
                "limit_amount": float(cb.limit_amount),
                "spent": float(spent_c),
                "pct": pct_c,
                "over": spent_c > cb.limit_amount,
            }
        )

    top_tags = [
        {"tag": t, "count": c}
        for t, c in (await repo.list_user_tags(user.id))[:8]
    ]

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
        "category_budgets": cat_budgets_out,
        "top_tags": top_tags,
        "recurring": recurring_out,
        "entries": entries_out,
    }


def _resolve_group_title(group_chat_id: int, entries: list[Any]) -> str:
    for e in reversed(entries):
        if e.group_title and str(e.group_title).strip():
            return str(e.group_title).strip()
    return f"Group #{abs(group_chat_id) % 10000}"


async def list_user_groups_payload(
    repo: TrackerRepository,
    telegram_user_id: int,
    default_currency: str = "INR",
) -> list[dict[str, Any]]:
    """List groups the verified Telegram user belongs to with quick balance previews."""
    group_ids = await repo.list_group_ids_for_user(telegram_user_id)
    results: list[dict[str, Any]] = []
    for gid in group_ids:
        members = await repo.list_group_members(gid)
        entries = await repo.list_group_entries(gid)
        expenses = [e for e in entries if e.kind == "expense" and e.amount is not None]
        total, _per_person, _paid, net, _transfers = compute_group_settlements(members, expenses)
        results.append(
            {
                "group_chat_id": gid,
                "title": _resolve_group_title(gid, entries),
                "currency": default_currency,
                "member_count": len(members),
                "entry_count": len(entries),
                "total_spent": float(total),
                "your_net": float(net.get(telegram_user_id, Decimal("0"))),
            }
        )
    return results


async def build_group_miniapp_dashboard(
    repo: TrackerRepository,
    group_chat_id: int,
    telegram_user_id: int,
    default_timezone: str = "Asia/Kolkata",
    default_currency: str = "INR",
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    """Build full JSON payload for one group's Mini App dashboard.

    Returns None if telegram_user_id is not a member of group_chat_id.
    """
    members = await repo.list_group_members(group_chat_id)
    member_ids = {m.telegram_user_id for m in members}
    if telegram_user_id not in member_ids:
        return None

    ref_utc = now_utc or datetime.now(timezone.utc)
    tz = safe_zoneinfo(default_timezone)
    all_entries = await repo.list_group_entries(group_chat_id)
    trips = await repo.list_group_trips(group_chat_id)
    if trips:
        archived_ids: set[int] = set()
        for tr in trips:
            if not tr.is_active and tr.id is not None:
                archived_ids.update(await repo.list_entry_ids_for_trip(tr.id))
        entries = [e for e in all_entries if e.id not in archived_ids]
    else:
        entries = all_entries

    settlements = await repo.list_group_settlements(group_chat_id)
    entry_splits = await repo.list_group_entry_splits([e.id for e in entries if e.id is not None])
    expenses = [e for e in entries if e.kind == "expense" and e.amount is not None]

    total, per_person, paid, net, detailed_transfers = compute_group_transfer_details(
        members, expenses, settlements=settlements, entry_splits=entry_splits
    )
    names = {m.telegram_user_id: m.display_name for m in members}
    for e in expenses:
        names.setdefault(e.paid_by_tg_id, e.paid_by_name)

    to_ids = list({tu for _fu, _fn, tu, _tn, _a in detailed_transfers})
    upi_map = await repo.get_upi_profiles(to_ids)

    balances_out = [
        {
            "tg_id": uid,
            "name": names[uid],
            "paid": float(amt),
            "net": float(net.get(uid, Decimal("0"))),
            "is_you": uid == telegram_user_id,
        }
        for uid, amt in sorted(paid.items(), key=lambda kv: kv[1], reverse=True)
    ]

    transfers_out = [
        {
            "from_tg_id": fu,
            "from_name": fn,
            "to_tg_id": tu,
            "to_name": tn,
            "amount": float(amt),
            "to_upi": upi_map[tu].upi_id if tu in upi_map else None,
        }
        for fu, fn, tu, tn, amt in detailed_transfers
    ]

    # Category breakdown for group expenses
    cat_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    cat_counts: dict[str, int] = defaultdict(int)
    for e in expenses:
        cat_totals[e.category] += e.amount or Decimal("0")
        cat_counts[e.category] += 1

    categories_out = []
    for cat, cat_sum in sorted(cat_totals.items(), key=lambda kv: kv[1], reverse=True):
        pct = round(float((cat_sum / total) * Decimal("100")), 1) if total > 0 else 0.0
        categories_out.append(
            {
                "category": cat,
                "total": float(cat_sum),
                "count": cat_counts[cat],
                "share_pct": pct,
            }
        )

    # Weekly habit leaderboard (Mon -> Sun in default timezone)
    ws, we, start_utc, end_utc = get_week_bounds_utc(ref_utc, default_timezone)
    week_habits = [
        e
        for e in entries
        if e.kind == "habit" and start_utc <= e.occurred_at < end_utc
    ]
    days_by_user: dict[int, set] = defaultdict(set)
    count_by_user: dict[int, int] = defaultdict(int)
    habit_names: dict[int, str] = {}
    for e in week_habits:
        habit_names[e.paid_by_tg_id] = e.paid_by_name
        days_by_user[e.paid_by_tg_id].add(e.occurred_at.astimezone(tz).date())
        count_by_user[e.paid_by_tg_id] += 1

    ranked = sorted(
        habit_names.keys(),
        key=lambda uid: (-len(days_by_user[uid]), -count_by_user[uid], habit_names[uid].lower()),
    )
    leaderboard_rows = [
        {
            "tg_id": uid,
            "name": habit_names[uid],
            "days_active": len(days_by_user[uid]),
            "log_count": count_by_user[uid],
            "is_you": uid == telegram_user_id,
        }
        for uid in ranked
    ]

    # Latest 60 group activity entries
    latest = list(reversed(entries))[:60]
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
                "paid_by_tg_id": e.paid_by_tg_id,
                "paid_by_name": e.paid_by_name,
                "date_local": ld.strftime("%Y-%m-%d"),
                "date_label": ld.strftime("%d %b"),
                "time_local": ld.strftime("%H:%M"),
                "can_delete": e.paid_by_tg_id == telegram_user_id,
            }
        )

    return {
        "group": {
            "group_chat_id": group_chat_id,
            "title": _resolve_group_title(group_chat_id, entries),
            "currency": default_currency,
            "member_count": len(paid),
            "expense_count": len(expenses),
            "entry_count": len(entries),
        },
        "split": {
            "total_spent": float(total),
            "per_person": float(per_person),
            "your_net": float(net.get(telegram_user_id, Decimal("0"))),
            "balances": balances_out,
            "transfers": transfers_out,
        },
        "categories": categories_out,
        "leaderboard": {
            "week_label": f"{ws.strftime('%d %b')} – {we.strftime('%d %b')}",
            "rows": leaderboard_rows,
        },
        "entries": entries_out,
    }
