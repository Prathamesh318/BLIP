from __future__ import annotations

import hmac
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.bot.delivery import deliver_bot_reply
from app.bot.telegram_client import normalize_webhook_secret
from app.parser.dates import extract_relative_date
from app.scheduler.nudge_job import run_daily_nudge_dispatch
from app.scheduler.recurring_job import run_recurring_dispatch
from app.scheduler.sunday_job import run_sunday_summary_dispatch
from app.summary.service import build_weekly_summary, format_weekly_summary

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class ParseRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    default_currency: str = Field(default="INR", min_length=3, max_length=5)
    timezone: str = Field(default="Asia/Kolkata", min_length=1, max_length=64)


class ParsedEntryDTO(BaseModel):
    kind: str
    item: str
    category: str
    amount: str | None = None
    currency: str | None = None
    value: float | None = None
    unit: str | None = None
    parser_source: str
    confidence: float


class ParseResponse(BaseModel):
    entries: list[ParsedEntryDTO]
    unparsed_segments: list[str]
    used_llm: bool
    date_label: str | None = None


def create_router() -> APIRouter:
    router = APIRouter()

    @router.get("/", include_in_schema=False)
    async def landing_page() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @router.get("/api/v1/public/info")
    async def public_info(request: Request) -> dict[str, Any]:
        repo = request.app.state.repo
        settings = request.app.state.settings
        parser = request.app.state.parser
        profile = getattr(request.app.state, "bot_profile", {}) or {}

        username = str(profile.get("username") or "").lstrip("@").strip()
        bot_name = str(profile.get("name") or "Micro-Tracker").strip()

        db_ok = False
        stats = {"users": 0, "entries": 0}
        try:
            db_ok = await repo.ping()
            if db_ok:
                stats = await repo.get_public_stats()
        except Exception:
            db_ok = False

        llm_enabled = bool(parser.llm_parser and parser.llm_parser.is_enabled)
        return {
            "bot_name": bot_name,
            "bot_username": username,
            "telegram_url": f"https://t.me/{username}" if username else "",
            "llm_enabled": llm_enabled,
            "llm_model": settings.llm_model if llm_enabled else None,
            "default_currency": settings.default_currency,
            "default_timezone": settings.default_timezone,
            "db_ok": db_ok,
            "total_users": stats["users"],
            "total_entries": stats["entries"],
        }

    @router.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        repo = request.app.state.repo
        db_ok = await repo.ping()
        return {"status": "ok" if db_ok else "degraded", "database": db_ok}

    @router.post("/webhooks/telegram")
    async def telegram_webhook(
        request: Request,
        x_telegram_bot_api_secret_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        expected_secret = normalize_webhook_secret(settings.telegram_webhook_secret)
        if expected_secret:
            if not x_telegram_bot_api_secret_token or not hmac.compare_digest(
                x_telegram_bot_api_secret_token, expected_secret
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid webhook secret token",
                )

        update = await request.json()
        handler = request.app.state.bot_handler
        tg_client = request.app.state.tg_client

        reply = await handler.handle_update(update)
        if reply is not None and tg_client.is_configured:
            await deliver_bot_reply(tg_client, reply)

        return {
            "ok": True,
            "reply": reply.text if reply else None,
        }

    @router.post("/api/v1/parse", response_model=ParseResponse)
    async def preview_parse(request: Request, body: ParseRequest) -> ParseResponse:
        from datetime import datetime, timezone

        parser = request.app.state.parser
        date_info = extract_relative_date(
            body.text, datetime.now(timezone.utc), body.timezone
        )
        res = await parser.parse(
            date_info.cleaned_text, default_currency=body.default_currency
        )
        return ParseResponse(
            entries=[
                ParsedEntryDTO(
                    kind=e.kind,
                    item=e.item,
                    category=e.category,
                    amount=str(e.amount) if e.amount is not None else None,
                    currency=e.currency,
                    value=e.value,
                    unit=e.unit,
                    parser_source=e.parser_source,
                    confidence=e.confidence,
                )
                for e in res.entries
            ],
            unparsed_segments=res.unparsed_segments,
            used_llm=res.used_llm,
            date_label=date_info.date_label,
        )

    @router.get("/api/v1/users/{telegram_user_id}/summary")
    async def get_user_summary(request: Request, telegram_user_id: int) -> dict[str, Any]:
        repo = request.app.state.repo
        user = await repo.get_user_by_telegram_id(telegram_user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
            )
        summary = await build_weekly_summary(repo, user)
        return {
            "week_start": summary.week_start.isoformat(),
            "week_end": summary.week_end.isoformat(),
            "currency": summary.currency,
            "total_spent": str(summary.total_spent),
            "prev_week_spent": str(summary.prev_week_spent),
            "expense_count": summary.expense_count,
            "spending_days": summary.spending_days,
            "categories": [
                {
                    "category": c.category,
                    "total": str(c.total),
                    "count": c.count,
                    "share_pct": c.share_pct,
                }
                for c in summary.categories
            ],
            "habits": [
                {
                    "item": h.item,
                    "category": h.category,
                    "days_active": h.days_active,
                    "total_value": h.total_value,
                    "unit": h.unit,
                    "day_mask": h.day_mask,
                }
                for h in summary.habits
            ],
            "formatted_text": format_weekly_summary(summary),
        }

    @router.post("/api/v1/admin/send-sunday-summaries")
    async def trigger_sunday_summaries(
        request: Request,
        force: bool = False,
        x_admin_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        if settings.admin_api_key and x_admin_key != settings.admin_api_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin key"
            )
        tg_client = request.app.state.tg_client
        if not tg_client.is_configured:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="TELEGRAM_BOT_TOKEN is not configured",
            )
        sent = await run_sunday_summary_dispatch(
            request.app.state.repo,
            tg_client.send_message,
            force=force,
        )
        return {"sent": sent}

    @router.post("/api/v1/admin/run-jobs")
    async def trigger_all_jobs(
        request: Request,
        force_summary: bool = False,
        x_admin_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        if settings.admin_api_key and x_admin_key != settings.admin_api_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin key"
            )
        tg_client = request.app.state.tg_client
        if not tg_client.is_configured:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="TELEGRAM_BOT_TOKEN is not configured",
            )
        recurring_logged = await run_recurring_dispatch(
            request.app.state.repo,
            tg_client.send_message,
        )
        nudges_sent = await run_daily_nudge_dispatch(
            request.app.state.repo,
            tg_client.send_message,
        )
        summaries_sent = await run_sunday_summary_dispatch(
            request.app.state.repo,
            tg_client.send_message,
            force=force_summary,
        )
        return {
            "recurring_logged": recurring_logged,
            "evening_nudges_sent": nudges_sent,
            "sunday_summaries_sent": summaries_sent,
        }

    return router
