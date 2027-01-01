from __future__ import annotations

from decimal import Decimal

from app.domain.models import MonthlySummary, WeeklySummary


def generate_weekly_coach_tip(summary: WeeklySummary) -> str | None:
    """Produce one concise, encouraging coach insight for a weekly recap."""
    parts: list[str] = []
    if summary.total_spent > 0 and summary.categories:
        top = summary.categories[0]
        if summary.prev_week_spent > 0:
            delta_pct = round(
                float((summary.total_spent - summary.prev_week_spent) / summary.prev_week_spent * Decimal("100"))
            )
            if delta_pct >= 15:
                parts.append(f"Spending rose {delta_pct}% vs last week, led by {top.category} ({int(round(top.share_pct))}%).")
            elif delta_pct <= -15:
                parts.append(f"Nice discipline—spending dropped {abs(delta_pct)}% vs last week!")
        elif top.share_pct >= 50:
            parts.append(f"{top.category.title()} made up {int(round(top.share_pct))}% of this week's spend.")

    if summary.total_income > 0:
        saved = summary.total_income - summary.total_spent
        rate = round(float(saved / summary.total_income * Decimal("100")))
        if rate >= 20:
            parts.append(f"Strong {rate}% savings rate.")
        elif saved < 0:
            parts.append("Spent more than logged income this week.")

    if summary.habits:
        best = max(summary.habits, key=lambda h: (h.days_active, h.entries_count))
        if best.days_active >= 5:
            parts.append(f"MVP habit: {best.item} ({best.days_active}/7 days)!")
        elif best.days_active > best.prev_days_active and best.prev_days_active > 0:
            parts.append(f"{best.item.title()} jumped from {best.prev_days_active}d to {best.days_active}d.")

    return " ".join(parts[:2]) if parts else None


def generate_monthly_coach_tip(summary: MonthlySummary) -> str | None:
    """Produce one concise coach insight for a monthly recap."""
    parts: list[str] = []
    if summary.total_income > 0:
        saved = summary.total_income - summary.total_spent
        rate = round(float(saved / summary.total_income * Decimal("100")))
        parts.append(f"Savings rate: {rate}% this month.")
    if summary.categories and summary.total_spent > 0:
        top = summary.categories[0]
        parts.append(f"Top category: {top.category} ({int(round(top.share_pct))}%).")
    if summary.habits:
        best = max(summary.habits, key=lambda h: h.days_active)
        if best.days_active >= 10:
            parts.append(f"Most consistent: {best.item} ({best.days_active} days).")
    return " ".join(parts[:2]) if parts else None
