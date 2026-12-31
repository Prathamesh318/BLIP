from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "micro-tracker"
    log_level: str = "INFO"

    # Database: PostgreSQL async URL by default, or sqlite:///./tracker.db for local dev
    database_url: str = "postgresql+asyncpg://tracker:tracker@localhost:5433/micro_tracker"

    # Telegram Bot
    telegram_bot_token: str = ""
    telegram_mode: str = "polling"  # "polling" | "webhook" | "disabled"
    telegram_webhook_secret: str = ""
    telegram_webhook_url: str = ""
    # Optional public metadata overrides for the landing page (auto-fetched via getMe if empty)
    bot_public_username: str = ""
    bot_display_name: str = ""

    # Defaults for new users
    default_timezone: str = "Asia/Kolkata"
    default_currency: str = "INR"

    # Optional LLM fallback for ambiguous natural language
    llm_provider: str = "none"  # "none" | "openai" | "gemini"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_base_url: str = ""
    llm_timeout_seconds: float = 8.0

    # Sunday summary scheduler
    summary_check_interval_seconds: int = 900

    # Optional admin key for manual endpoints
    admin_api_key: str = ""
