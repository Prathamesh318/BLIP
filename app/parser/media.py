from __future__ import annotations

import base64
import json
import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domain.models import ParsedEntry

logger = logging.getLogger(__name__)


def _extract_json_obj(raw: str) -> dict[str, Any] | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    candidate = fenced.group(1) if fenced else cleaned
    if not candidate.startswith("{"):
        brace = re.search(r"\{.*\}", candidate, re.DOTALL)
        if not brace:
            return None
        candidate = brace.group(0)
    try:
        data = json.loads(candidate)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


class MediaParser:
    """Optional OCR / voice-note transcription via configured OpenAI-compatible or Gemini API."""

    def __init__(
        self,
        provider: str = "none",
        api_key: str = "",
        model: str = "",
        base_url: str = "",
        timeout_seconds: float = 20.0,
    ) -> None:
        self.provider = (provider or "none").lower().strip()
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip()
        self.base_url = (base_url or "").rstrip("/").strip()
        self.timeout_seconds = timeout_seconds

    @property
    def is_enabled(self) -> bool:
        return self.provider in {"openai", "gemini"} and bool(self.api_key)

    async def extract_receipt_entry(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        default_currency: str = "INR",
    ) -> ParsedEntry | None:
        """Extract a single expense/income proposal from a receipt or GPay screenshot."""
        if not self.is_enabled or not image_bytes:
            return None
        b64 = base64.b64encode(image_bytes).decode("ascii")
        prompt = (
            "Extract the primary payment/receipt from this image. "
            "Respond ONLY with JSON: "
            '{"kind":"expense"|"income","item":"merchant or short name","amount":123.45,'
            f'"currency":"{default_currency}","category":"food|transport|groceries|bills|shopping|health|personal|income|other"}}. '
            "If no payment amount is visible, return {}."
        )

        try:
            raw_text = await self._call_vision(prompt, b64, mime_type)
        except Exception as exc:
            logger.warning("Receipt OCR call failed (%s): %s", self.provider, exc)
            return None

        obj = _extract_json_obj(raw_text)
        if not obj or "amount" not in obj:
            return None
        try:
            amount = Decimal(str(obj["amount"]).replace(",", ""))
            if amount <= 0:
                return None
        except (InvalidOperation, ValueError):
            return None

        kind = str(obj.get("kind") or "expense").lower()
        if kind not in {"expense", "income"}:
            kind = "expense"
        item = str(obj.get("item") or "payment").strip().lower()[:64] or "payment"
        category = str(obj.get("category") or ("income" if kind == "income" else "other")).strip().lower()[:32]
        currency = str(obj.get("currency") or default_currency).strip().upper()[:8]

        return ParsedEntry(
            kind=kind,  # type: ignore[arg-type]
            item=item,
            category=category,
            amount=amount,
            currency=currency,
            parser_source="ocr",
            confidence=0.85,
        )

    async def transcribe_voice_note(
        self, audio_bytes: bytes, filename: str = "voice.ogg", mime_type: str = "audio/ogg"
    ) -> str | None:
        """Transcribe short Telegram voice notes to text when supported by provider."""
        if not self.is_enabled or not audio_bytes:
            return None
        try:
            import httpx  # type: ignore
        except ImportError:
            return None

        try:
            if self.provider == "gemini":
                b64 = base64.b64encode(audio_bytes).decode("ascii")
                model = self.model or "gemini-2.0-flash"
                url = (
                    f"{self.base_url or 'https://generativelanguage.googleapis.com/v1beta'}"
                    f"/models/{model}:generateContent?key={self.api_key}"
                )
                payload = {
                    "contents": [
                        {
                            "parts": [
                                {"text": "Transcribe this short audio note verbatim. Return only the spoken words."},
                                {"inlineData": {"mimeType": mime_type, "data": b64}},
                            ]
                        }
                    ]
                }
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    resp = await client.post(url, json=payload)
                    resp.raise_for_status()
                    data = resp.json()
                return (
                    data["candidates"][0]["content"]["parts"][0]["text"].strip() or None
                )

            # OpenAI / OpenRouter compatible audio transcription endpoint
            base = self.base_url or "https://api.openai.com/v1"
            url = f"{base}/audio/transcriptions"
            headers = {"Authorization": f"Bearer {self.api_key}"}
            files = {"file": (filename, audio_bytes, mime_type)}
            form = {"model": "whisper-1"}
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(url, headers=headers, data=form, files=files)
                if resp.is_error:
                    logger.warning("Voice transcription failed (%s): %s", resp.status_code, resp.text[:300])
                    return None
                data = resp.json()
            text = str(data.get("text") or "").strip()
            return text or None
        except Exception as exc:
            logger.warning("Voice transcription error (%s): %s", self.provider, exc)
            return None

    async def _call_vision(self, prompt: str, b64_image: str, mime_type: str) -> str:
        import httpx  # type: ignore

        if self.provider == "gemini":
            model = self.model or "gemini-2.0-flash"
            url = (
                f"{self.base_url or 'https://generativelanguage.googleapis.com/v1beta'}"
                f"/models/{model}:generateContent?key={self.api_key}"
            )
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": prompt},
                            {"inlineData": {"mimeType": mime_type, "data": b64_image}},
                        ]
                    }
                ]
            }
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                return resp.json()["candidates"][0]["content"]["parts"][0]["text"]

        base = self.base_url or "https://api.openai.com/v1"
        url = f"{base}/chat/completions"
        model = self.model or "gpt-4o-mini"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://blip-tracker.onrender.com",
            "X-Title": "Blip Tracker",
        }
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime_type};base64,{b64_image}"},
                        },
                    ],
                }
            ],
            "temperature": 0.1,
        }
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.is_error:
                raise RuntimeError(f"Vision HTTP {resp.status_code}: {resp.text[:300]}")
            return resp.json()["choices"][0]["message"]["content"]
