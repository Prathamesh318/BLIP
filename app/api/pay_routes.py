from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse, Response

from app.payments.upi import build_upi_uri, is_valid_upi_id, render_qr_svg

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def create_pay_router() -> APIRouter:
    router = APIRouter()

    @router.get("/pay", include_in_schema=False)
    async def pay_page() -> FileResponse:
        return FileResponse(WEB_DIR / "pay.html")

    @router.get("/wrapped", include_in_schema=False)
    async def wrapped_page() -> FileResponse:
        return FileResponse(WEB_DIR / "wrapped.html")

    @router.get("/api/v1/pay/qr.svg")
    async def pay_qr_svg(
        pa: str = Query(..., min_length=3, max_length=128),
        pn: str = Query(default="Member", max_length=64),
        am: str | None = Query(default=None, max_length=20),
        cu: str = Query(default="INR", max_length=8),
        tn: str = Query(default="Blip split", max_length=64),
    ) -> Response:
        if not is_valid_upi_id(pa):
            return Response(content="Invalid UPI ID", status_code=400)
        uri = build_upi_uri(pa, pn, amount=am, currency=cu, note=tn)
        svg = render_qr_svg(uri, scale=6, border=4)
        return Response(content=svg, media_type="image/svg+xml")

    return router
