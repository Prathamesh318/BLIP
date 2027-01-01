from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.miniapp_routes import create_miniapp_router
from app.api.pay_routes import create_pay_router
from app.api.routes import create_router
from app.bot.delivery import deliver_bot_reply
from app.bot.handler import TrackerBotHandler
from app.bot.telegram_client import TelegramBotClient, normalize_webhook_secret
from app.config import Settings
from app.db.repository_protocol import TrackerRepository
from app.db.sqlite_repo import SQLiteRepository
from app.parser.hybrid import HybridParser
from app.parser.llm import LLMFallbackParser, LLMParserConfig
from app.parser.media import MediaParser
from app.scheduler.group_summary_job import run_group_sunday_summary_dispatch
from app.scheduler.nudge_job import run_daily_nudge_dispatch
from app.scheduler.recurring_job import run_recurring_dispatch
from app.scheduler.sunday_job import run_sunday_summary_dispatch

logger = logging.getLogger(__name__)


async def _sunday_scheduler_loop(
    app: FastAPI, interval_seconds: int, stop_event: asyncio.Event
) -> None:
    while not stop_event.is_set():
        tg_client: TelegramBotClient = app.state.tg_client
        if tg_client.is_configured:
            try:
                rec_sent = await run_recurring_dispatch(
                    app.state.repo, tg_client.send_message
                )
                if rec_sent:
                    logger.info("Auto-logged %d recurring entries", rec_sent)
                nudge_sent = await run_daily_nudge_dispatch(
                    app.state.repo, tg_client.send_message
                )
                if nudge_sent:
                    logger.info("Sent %d evening nudges", nudge_sent)
                sent = await run_sunday_summary_dispatch(
                    app.state.repo, tg_client.send_message
                )
                if sent:
                    logger.info("Dispatched %d Sunday summaries", sent)
                grp_sent = await run_group_sunday_summary_dispatch(
                    app.state.repo,
                    tg_client.send_message,
                    default_timezone=app.state.settings.default_timezone,
                    default_currency=app.state.settings.default_currency,
                )
                if grp_sent:
                    logger.info("Dispatched %d group Sunday summaries", grp_sent)
            except Exception as exc:
                logger.exception("Scheduler iteration failed: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            continue


async def _telegram_polling_loop(app: FastAPI, stop_event: asyncio.Event) -> None:
    tg_client: TelegramBotClient = app.state.tg_client
    handler: TrackerBotHandler = app.state.bot_handler

    try:
        await tg_client.delete_webhook(drop_pending_updates=False)
    except Exception as exc:
        logger.warning("Could not clear webhook before polling: %s", exc)

    offset: int | None = None
    logger.info("Started Telegram long-polling loop")

    while not stop_event.is_set():
        try:
            updates = await tg_client.get_updates(offset=offset, timeout=25)
            for upd in updates:
                update_id = upd.get("update_id")
                if isinstance(update_id, int):
                    offset = update_id + 1
                reply = await handler.handle_update(upd)
                if reply is not None:
                    await deliver_bot_reply(tg_client, reply)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Telegram polling error: %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                continue


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = None
        repo: TrackerRepository

        if cfg.database_url.startswith("sqlite:"):
            path = cfg.database_url.removeprefix("sqlite:///") or ":memory:"
            repo = SQLiteRepository(path)
        else:
            from app.db.postgres_repo import (
                PostgresRepository,
                create_engine_and_sessionmaker,
                init_db,
            )

            engine, session_factory = create_engine_and_sessionmaker(cfg.database_url)
            await init_db(engine)
            repo = PostgresRepository(session_factory)

        llm_parser = LLMFallbackParser(
            LLMParserConfig(
                provider=cfg.llm_provider,
                api_key=cfg.llm_api_key,
                model=cfg.llm_model,
                base_url=cfg.llm_base_url,
                timeout_seconds=cfg.llm_timeout_seconds,
            )
        )
        parser = HybridParser(llm_parser=llm_parser)
        public_base_url = ""
        miniapp_url = ""
        if cfg.telegram_webhook_url.strip().startswith("https://"):
            parts = urlsplit(cfg.telegram_webhook_url.strip())
            public_base_url = f"{parts.scheme}://{parts.netloc}"
            miniapp_url = f"{public_base_url}/miniapp"

        media_parser = MediaParser(
            provider=cfg.llm_provider,
            api_key=cfg.llm_api_key,
            model=cfg.llm_model,
            base_url=cfg.llm_base_url,
            timeout_seconds=max(15.0, cfg.llm_timeout_seconds),
        )
        tg_client = TelegramBotClient(token=cfg.telegram_bot_token)
        bot_handler = TrackerBotHandler(
            repo=repo,
            parser=parser,
            default_timezone=cfg.default_timezone,
            default_currency=cfg.default_currency,
            miniapp_url=miniapp_url,
            public_base_url=public_base_url,
            media_parser=media_parser,
            tg_client=tg_client,
        )

        app.state.settings = cfg
        app.state.repo = repo
        app.state.parser = parser
        app.state.bot_handler = bot_handler
        app.state.tg_client = tg_client
        app.state.bot_profile = {
            "name": cfg.bot_display_name.strip() or "Micro-Tracker",
            "username": cfg.bot_public_username.lstrip("@").strip(),
        }

        if tg_client.is_configured and not app.state.bot_profile["username"]:
            try:
                me = await tg_client.get_me()
                if me.get("username"):
                    app.state.bot_profile["username"] = str(me["username"])
                    bot_handler.set_bot_username(str(me["username"]))
                if me.get("first_name") and not cfg.bot_display_name.strip():
                    app.state.bot_profile["name"] = str(me["first_name"])
            except Exception as exc:
                logger.warning("Could not fetch Telegram bot profile via getMe: %s", exc)
        elif app.state.bot_profile["username"]:
            bot_handler.set_bot_username(app.state.bot_profile["username"])

        stop_event = asyncio.Event()
        tasks: list[asyncio.Task[None]] = []

        tasks.append(
            asyncio.create_task(
                _sunday_scheduler_loop(app, cfg.summary_check_interval_seconds, stop_event)
            )
        )

        mode = cfg.telegram_mode.lower()
        if tg_client.is_configured:
            if mode == "polling":
                tasks.append(asyncio.create_task(_telegram_polling_loop(app, stop_event)))
            elif mode == "webhook" and cfg.telegram_webhook_url:
                try:
                    webhook_url = cfg.telegram_webhook_url.strip()
                    secret = normalize_webhook_secret(cfg.telegram_webhook_secret) or None
                    await tg_client.set_webhook(webhook_url, secret_token=secret)
                    logger.info("Registered Telegram webhook at %s", webhook_url)
                except Exception as exc:
                    logger.warning("Failed to set Telegram webhook: %s", exc)
            if miniapp_url:
                try:
                    await tg_client.set_chat_menu_button(miniapp_url, label="Dashboard")
                    logger.info("Configured Telegram Mini App menu button at %s", miniapp_url)
                except Exception as exc:
                    logger.warning("Failed to set Telegram menu button: %s", exc)

        try:
            yield
        finally:
            stop_event.set()
            for task in tasks:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if engine is not None:
                await engine.dispose()
            if isinstance(repo, SQLiteRepository):
                repo.close()

    app = FastAPI(title="Micro-Tracker API", version="0.1.0", lifespan=lifespan)
    web_dir = Path(__file__).resolve().parent / "web"
    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")
    app.include_router(create_router())
    app.include_router(create_miniapp_router())
    app.include_router(create_pay_router())
    return app


app = create_app()
