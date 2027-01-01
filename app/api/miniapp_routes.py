from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.domain.models import GroupEntry, GroupSettlement, LogEntry, UserProfile
from app.miniapp.auth import VerifiedWebAppUser, verify_telegram_init_data
from app.miniapp.service import (
    build_group_miniapp_dashboard,
    build_miniapp_dashboard,
    list_user_groups_payload,
)
from app.parser.dates import extract_relative_date
from app.parser.tags import extract_tags
from app.summary.export import build_entries_csv

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class EntryUpdateRequest(BaseModel):
    item: str | None = Field(default=None, min_length=1, max_length=64)
    category: str | None = Field(default=None, min_length=1, max_length=32)
    amount: str | None = None
    value: float | None = Field(default=None, gt=0)


class QuickAddRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)


class GoalCreateRequest(BaseModel):
    item: str = Field(..., min_length=1, max_length=40)
    target_value: float = Field(..., gt=0)
    period: str = Field(..., pattern="^(day|week)$")
    unit: str | None = Field(default=None, max_length=16)


class CategoryBudgetRequest(BaseModel):
    category: str = Field(..., min_length=1, max_length=32)
    limit_amount: float = Field(..., gt=0)
    period: str = Field(default="month", pattern="^(week|month)$")


class MarkPaidRequest(BaseModel):
    from_tg_id: int
    to_tg_id: int
    amount: float = Field(..., gt=0)


async def _verify_init_data(
    request: Request, init_data: str | None
) -> VerifiedWebAppUser:
    settings = request.app.state.settings
    if not settings.telegram_bot_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Bot token not configured",
        )
    verified = verify_telegram_init_data(
        init_data or "", settings.telegram_bot_token
    )
    if verified is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Open this dashboard from Telegram to authenticate.",
        )
    return verified


async def _authenticate_miniapp_user(
    request: Request, init_data: str | None
) -> UserProfile:
    settings = request.app.state.settings
    verified = await _verify_init_data(request, init_data)
    repo = request.app.state.repo
    user = await repo.upsert_user(
        telegram_user_id=verified.telegram_user_id,
        chat_id=verified.telegram_user_id,
        username=verified.username,
        first_name=verified.first_name,
        default_timezone=settings.default_timezone,
        default_currency=settings.default_currency,
    )
    return user


def create_miniapp_router() -> APIRouter:
    router = APIRouter()

    @router.get("/miniapp", include_in_schema=False)
    async def miniapp_page() -> FileResponse:
        return FileResponse(WEB_DIR / "miniapp.html")

    @router.get("/api/v1/miniapp/dashboard")
    async def miniapp_dashboard(
        request: Request,
        range_name: str = Query(default="month", alias="range", pattern="^(week|month)$"),
        month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = await _authenticate_miniapp_user(request, x_telegram_init_data)
        return await build_miniapp_dashboard(
            request.app.state.repo, user, range_name=range_name, month_override=month
        )

    @router.get("/api/v1/miniapp/export")
    async def miniapp_export_csv(
        request: Request,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> Response:
        user = await _authenticate_miniapp_user(request, x_telegram_init_data)
        assert user.id is not None
        repo = request.app.state.repo
        entries = await repo.list_all_entries_for_user(user.id)
        tags_by_entry = await repo.list_tags_for_entries(
            [e.id for e in entries if e.id is not None]
        )
        csv_bytes = build_entries_csv(entries, user.timezone, tags_by_entry=tags_by_entry)
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="blip-export.csv"'},
        )

    @router.post("/api/v1/miniapp/category-budgets")
    async def miniapp_save_category_budget(
        request: Request,
        body: CategoryBudgetRequest,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = await _authenticate_miniapp_user(request, x_telegram_init_data)
        assert user.id is not None
        saved = await request.app.state.repo.upsert_category_budget(
            user.id, body.category, Decimal(str(body.limit_amount)), period=body.period
        )
        return {"ok": True, "category": saved.category}

    @router.delete("/api/v1/miniapp/category-budgets/{category}")
    async def miniapp_delete_category_budget(
        request: Request,
        category: str,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = await _authenticate_miniapp_user(request, x_telegram_init_data)
        assert user.id is not None
        ok = await request.app.state.repo.delete_category_budget(user.id, category)
        if not ok:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Budget not found")
        return {"ok": True}

    @router.post("/api/v1/miniapp/entries")
    async def miniapp_quick_add(
        request: Request,
        body: QuickAddRequest,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = await _authenticate_miniapp_user(request, x_telegram_init_data)
        assert user.id is not None
        repo = request.app.state.repo
        parser = request.app.state.parser

        now_utc = datetime.now(timezone.utc)
        text_no_tags, tags = extract_tags(body.text)
        date_info = extract_relative_date(text_no_tags, now_utc, user.timezone)
        parsed = await parser.parse(
            date_info.cleaned_text, default_currency=user.currency
        )
        if not parsed.entries:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Try a note like 'auto 140 #commute', 'gym 45m', or 'salary 60000'.",
            )

        alias_map = {a.alias_key: a.category for a in await repo.list_user_aliases(user.id)}
        to_create: list[LogEntry] = []
        for p in parsed.entries:
            cat = alias_map.get(p.item, p.category) if p.kind == "expense" else p.category
            to_create.append(
                LogEntry(
                    user_id=user.id,
                    kind=p.kind,
                    raw_text=body.text,
                    item=p.item,
                    category=cat,
                    amount=p.amount,
                    currency=p.currency or user.currency,
                    value=p.value,
                    unit=p.unit,
                    parser_source=p.parser_source,
                    confidence=p.confidence,
                    occurred_at=date_info.occurred_at,
                    created_at=now_utc,
                )
            )
        created = await repo.create_entries(to_create)
        if tags:
            for e in created:
                if e.id is not None:
                    await repo.add_entry_tags(user.id, e.id, tags)
        return {"created": len(created)}

    @router.patch("/api/v1/miniapp/entries/{entry_id}")
    async def miniapp_update_entry(
        request: Request,
        entry_id: int,
        body: EntryUpdateRequest,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = await _authenticate_miniapp_user(request, x_telegram_init_data)
        assert user.id is not None

        update_kwargs: dict[str, Any] = {}
        if body.item is not None:
            update_kwargs["item"] = body.item
        if body.category is not None:
            update_kwargs["category"] = body.category
        if body.amount is not None:
            try:
                dec = Decimal(body.amount.replace(",", ""))
                if dec <= 0:
                    raise InvalidOperation
                update_kwargs["amount"] = dec
            except InvalidOperation as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Amount must be a positive number.",
                ) from exc
        if body.value is not None:
            update_kwargs["value"] = body.value

        updated = await request.app.state.repo.update_entry(
            user.id, entry_id, **update_kwargs
        )
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Entry not found"
            )
        return {"ok": True, "id": updated.id}

    @router.delete("/api/v1/miniapp/entries/{entry_id}")
    async def miniapp_delete_entry(
        request: Request,
        entry_id: int,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = await _authenticate_miniapp_user(request, x_telegram_init_data)
        assert user.id is not None
        deleted = await request.app.state.repo.delete_entry_by_id(user.id, entry_id)
        if deleted is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Entry not found"
            )
        return {"ok": True, "id": deleted.id}

    @router.post("/api/v1/miniapp/goals")
    async def miniapp_save_goal(
        request: Request,
        body: GoalCreateRequest,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = await _authenticate_miniapp_user(request, x_telegram_init_data)
        assert user.id is not None
        if body.period == "week" and body.target_value > 7:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Weekly goal must be between 1 and 7 days.",
            )
        goal = await request.app.state.repo.upsert_habit_goal(
            user.id, body.item, body.target_value, body.period, unit=body.unit
        )
        return {"ok": True, "item": goal.item}

    @router.delete("/api/v1/miniapp/goals/{item}")
    async def miniapp_delete_goal(
        request: Request,
        item: str,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        user = await _authenticate_miniapp_user(request, x_telegram_init_data)
        assert user.id is not None
        ok = await request.app.state.repo.delete_habit_goal(user.id, item)
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found"
            )
        return {"ok": True}

    @router.get("/api/v1/miniapp/groups")
    async def miniapp_list_groups(
        request: Request,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        verified = await _verify_init_data(request, x_telegram_init_data)
        settings = request.app.state.settings
        groups = await list_user_groups_payload(
            request.app.state.repo,
            verified.telegram_user_id,
            default_currency=settings.default_currency,
        )
        return {"groups": groups}

    @router.get("/api/v1/miniapp/groups/{group_chat_id}")
    async def miniapp_group_detail(
        request: Request,
        group_chat_id: int,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        verified = await _verify_init_data(request, x_telegram_init_data)
        settings = request.app.state.settings
        payload = await build_group_miniapp_dashboard(
            request.app.state.repo,
            group_chat_id,
            verified.telegram_user_id,
            default_timezone=settings.default_timezone,
            default_currency=settings.default_currency,
        )
        if payload is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Join this group in Telegram with /join first.",
            )
        return payload

    @router.post("/api/v1/miniapp/groups/{group_chat_id}/entries")
    async def miniapp_group_add_entry(
        request: Request,
        group_chat_id: int,
        body: QuickAddRequest,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        verified = await _verify_init_data(request, x_telegram_init_data)
        settings = request.app.state.settings
        repo = request.app.state.repo
        parser = request.app.state.parser

        members = await repo.list_group_members(group_chat_id)
        member = next((m for m in members if m.telegram_user_id == verified.telegram_user_id), None)
        if member is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Join this group in Telegram with /join first.",
            )

        existing = await repo.list_group_entries(group_chat_id)
        group_title = next(
            (e.group_title for e in reversed(existing) if e.group_title),
            None,
        )
        sender_name = (
            (verified.first_name or "").strip()
            or (verified.username or "").strip()
            or member.display_name
        )

        now_utc = datetime.now(timezone.utc)
        date_info = extract_relative_date(body.text, now_utc, settings.default_timezone)
        parsed = await parser.parse(
            date_info.cleaned_text, default_currency=settings.default_currency
        )
        if not parsed.entries:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Try a note like 'dinner 1200' or 'gym 45m'.",
            )

        to_create = [
            GroupEntry(
                group_chat_id=group_chat_id,
                group_title=group_title,
                paid_by_tg_id=verified.telegram_user_id,
                paid_by_name=sender_name,
                kind=p.kind,
                raw_text=body.text,
                item=p.item,
                category=p.category,
                amount=p.amount,
                currency=p.currency or settings.default_currency,
                value=p.value,
                unit=p.unit,
                occurred_at=date_info.occurred_at,
                created_at=now_utc,
            )
            for p in parsed.entries
        ]
        created = await repo.create_group_entries(to_create)
        return {"created": len(created)}

    @router.delete("/api/v1/miniapp/groups/{group_chat_id}/entries/{entry_id}")
    async def miniapp_group_delete_entry(
        request: Request,
        group_chat_id: int,
        entry_id: int,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        verified = await _verify_init_data(request, x_telegram_init_data)
        deleted = await request.app.state.repo.delete_group_entry_by_id(
            group_chat_id, entry_id, actor_tg_id=verified.telegram_user_id
        )
        if deleted is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Entry not found or only the person who logged it can remove it.",
            )
        return {"ok": True, "id": deleted.id}

    @router.post("/api/v1/miniapp/groups/{group_chat_id}/settle")
    async def miniapp_group_mark_paid(
        request: Request,
        group_chat_id: int,
        body: MarkPaidRequest,
        x_telegram_init_data: str | None = Header(default=None),
    ) -> dict[str, Any]:
        verified = await _verify_init_data(request, x_telegram_init_data)
        settings = request.app.state.settings
        repo = request.app.state.repo
        members = await repo.list_group_members(group_chat_id)
        member_map = {m.telegram_user_id: m.display_name for m in members}
        if verified.telegram_user_id not in member_map:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Join this group in Telegram with /join first.",
            )
        await repo.create_group_settlement(
            GroupSettlement(
                group_chat_id=group_chat_id,
                from_tg_id=body.from_tg_id,
                from_name=member_map.get(body.from_tg_id, "Member"),
                to_tg_id=body.to_tg_id,
                to_name=member_map.get(body.to_tg_id, "Member"),
                amount=Decimal(str(body.amount)).quantize(Decimal("0.01")),
                currency=settings.default_currency,
                created_by_tg_id=verified.telegram_user_id,
            )
        )
        return {"ok": True}

    return router
