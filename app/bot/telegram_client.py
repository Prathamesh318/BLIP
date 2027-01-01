from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)

_TG_SECRET_ALLOWED_RE = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


def normalize_webhook_secret(secret: str) -> str:
    """Ensure webhook secret conforms to Telegram's [A-Za-z0-9_-]{1,256} rule."""
    cleaned = secret.strip()
    if not cleaned:
        return ""
    if _TG_SECRET_ALLOWED_RE.match(cleaned):
        return cleaned
    # Render generateValue:true may include '=', '+', or '/' which Telegram rejects with 400
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


class TelegramBotClient:
    """Async Telegram Bot API client supporting both webhook delivery and long polling."""

    def __init__(self, token: str, timeout_seconds: float = 30.0) -> None:
        self.token = token.strip()
        self.timeout_seconds = timeout_seconds
        self.base_url = f"https://api.telegram.org/bot{self.token}"

    @property
    def is_configured(self) -> bool:
        return bool(self.token)

    async def _post(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
        url = f"{self.base_url}/{method}"

        try:
            import httpx  # type: ignore

            async with httpx.AsyncClient(timeout=self.timeout_seconds + 5.0) as client:
                resp = await client.post(url, json=payload)
                if resp.is_error:
                    raise RuntimeError(
                        f"Telegram HTTP {resp.status_code} ({method}): {resp.text[:500]}"
                    )
                return resp.json()
        except ImportError:
            pass

        def _blocking() -> dict[str, Any]:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_seconds + 5.0) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")[:500]
                raise RuntimeError(f"Telegram HTTP {exc.code} ({method}): {body}") from exc

        return await asyncio.to_thread(_blocking)

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        await self._post("sendMessage", payload)

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        await self._post("editMessageText", payload)

    async def answer_callback_query(
        self, callback_query_id: str, text: str | None = None
    ) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        await self._post("answerCallbackQuery", payload)

    async def send_document(
        self,
        chat_id: int,
        filename: str,
        content: bytes,
        caption: str | None = None,
        mime_type: str = "text/csv",
    ) -> None:
        if not self.is_configured:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
        url = f"{self.base_url}/sendDocument"
        data: dict[str, str] = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = caption

        try:
            import httpx  # type: ignore

            files = {"document": (filename, content, mime_type)}
            async with httpx.AsyncClient(timeout=self.timeout_seconds + 5.0) as client:
                resp = await client.post(url, data=data, files=files)
                resp.raise_for_status()
                return
        except ImportError:
            pass

        def _blocking_multipart() -> None:
            boundary = "----BlipMultipartBoundary7MA4YWxkTrZu0gW"
            parts: list[bytes] = []
            for key, val in data.items():
                parts.append(
                    (
                        f"--{boundary}\r\n"
                        f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
                        f"{val}\r\n"
                    ).encode("utf-8")
                )
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="document"; filename="{filename}"\r\n'
                    f"Content-Type: {mime_type}\r\n\r\n"
                ).encode("utf-8")
                + content
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            body = b"".join(parts)
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout_seconds + 5.0):
                return

        await asyncio.to_thread(_blocking_multipart)

    async def send_photo(
        self,
        chat_id: int,
        content: bytes,
        filename: str = "qr.png",
        caption: str | None = None,
        mime_type: str = "image/png",
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        if not self.is_configured:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
        url = f"{self.base_url}/sendPhoto"
        data: dict[str, str] = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = caption
        if reply_markup is not None:
            data["reply_markup"] = json.dumps(reply_markup)

        try:
            import httpx  # type: ignore

            files = {"photo": (filename, content, mime_type)}
            async with httpx.AsyncClient(timeout=self.timeout_seconds + 5.0) as client:
                resp = await client.post(url, data=data, files=files)
                resp.raise_for_status()
                return
        except ImportError:
            pass

        def _blocking_photo() -> None:
            boundary = "----BlipPhotoBoundary7MA4YWxkTrZu0gW"
            parts: list[bytes] = []
            for key, val in data.items():
                parts.append(
                    (
                        f"--{boundary}\r\n"
                        f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
                        f"{val}\r\n"
                    ).encode("utf-8")
                )
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="photo"; filename="{filename}"\r\n'
                    f"Content-Type: {mime_type}\r\n\r\n"
                ).encode("utf-8")
                + content
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            body = b"".join(parts)
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout_seconds + 5.0):
                return

        await asyncio.to_thread(_blocking_photo)

    async def get_file_bytes(self, file_id: str) -> tuple[bytes, str]:
        """Download a Telegram file by file_id and return (bytes, file_path)."""
        meta = await self._post("getFile", {"file_id": file_id})
        result = meta.get("result") or {}
        file_path = str(result.get("file_path") or "")
        if not file_path:
            raise RuntimeError("Telegram getFile returned no file_path")
        dl_url = f"https://api.telegram.org/file/bot{self.token}/{file_path}"

        try:
            import httpx  # type: ignore

            async with httpx.AsyncClient(timeout=self.timeout_seconds + 5.0) as client:
                resp = await client.get(dl_url)
                resp.raise_for_status()
                return resp.content, file_path
        except ImportError:
            pass

        def _blocking_dl() -> bytes:
            with urllib.request.urlopen(dl_url, timeout=self.timeout_seconds + 5.0) as resp:
                return resp.read()

        return await asyncio.to_thread(_blocking_dl), file_path

    async def get_updates(
        self, offset: int | None = None, timeout: int = 25
    ) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset
        data = await self._post("getUpdates", payload)
        if not data.get("ok"):
            return []
        result = data.get("result")
        return result if isinstance(result, list) else []

    async def set_webhook(self, url: str, secret_token: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "url": url,
            "allowed_updates": ["message", "callback_query"],
        }
        if secret_token:
            payload["secret_token"] = secret_token
        return await self._post("setWebhook", payload)

    async def delete_webhook(self, drop_pending_updates: bool = False) -> dict[str, Any]:
        return await self._post(
            "deleteWebhook", {"drop_pending_updates": drop_pending_updates}
        )

    async def get_me(self) -> dict[str, Any]:
        data = await self._post("getMe", {})
        result = data.get("result")
        return result if isinstance(result, dict) else {}

    async def set_chat_menu_button(
        self, web_app_url: str, label: str = "Dashboard"
    ) -> dict[str, Any]:
        return await self._post(
            "setChatMenuButton",
            {
                "menu_button": {
                    "type": "web_app",
                    "text": label,
                    "web_app": {"url": web_app_url},
                }
            },
        )
