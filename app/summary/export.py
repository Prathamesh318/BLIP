from __future__ import annotations

import csv
import io

from app.domain.models import GroupEntry, LogEntry
from app.summary.service import safe_zoneinfo


def build_entries_csv(
    entries: list[LogEntry],
    tz_name: str = "UTC",
    tags_by_entry: dict[int, list[str]] | None = None,
) -> bytes:
    """Serialize user log entries into UTF-8 CSV bytes (with BOM for Excel)."""
    tz = safe_zoneinfo(tz_name)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "date_local",
            "time_local",
            "kind",
            "item",
            "category",
            "amount",
            "currency",
            "value",
            "unit",
            "tags",
            "raw_text",
        ]
    )
    for e in entries:
        local_dt = e.occurred_at.astimezone(tz)
        tags_str = " ".join(f"#{t}" for t in (tags_by_entry or {}).get(e.id or -1, []))
        writer.writerow(
            [
                e.id or "",
                local_dt.strftime("%Y-%m-%d"),
                local_dt.strftime("%H:%M"),
                e.kind,
                e.item,
                e.category,
                str(e.amount) if e.amount is not None else "",
                e.currency if e.kind in {"expense", "income"} else "",
                e.value if e.value is not None else "",
                e.unit or "",
                tags_str,
                e.raw_text,
            ]
        )
    return buf.getvalue().encode("utf-8-sig")


def build_group_entries_csv(entries: list[GroupEntry], tz_name: str = "UTC") -> bytes:
    """Serialize group entries into UTF-8 CSV bytes (with BOM for Excel)."""
    tz = safe_zoneinfo(tz_name)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "date_local",
            "time_local",
            "paid_by",
            "kind",
            "item",
            "category",
            "amount",
            "currency",
            "value",
            "unit",
            "raw_text",
        ]
    )
    for e in entries:
        local_dt = e.occurred_at.astimezone(tz)
        writer.writerow(
            [
                e.id or "",
                local_dt.strftime("%Y-%m-%d"),
                local_dt.strftime("%H:%M"),
                e.paid_by_name,
                e.kind,
                e.item,
                e.category,
                str(e.amount) if e.amount is not None else "",
                e.currency if e.kind == "expense" else "",
                e.value if e.value is not None else "",
                e.unit or "",
                e.raw_text,
            ]
        )
    return buf.getvalue().encode("utf-8-sig")
