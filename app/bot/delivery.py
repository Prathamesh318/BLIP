from __future__ import annotations

from app.bot.handler import BotReply
from app.bot.telegram_client import TelegramBotClient


async def deliver_bot_reply(tg_client: TelegramBotClient, reply: BotReply) -> None:
    """Send a BotReply using the right Telegram API method(s)."""
    if reply.callback_query_id:
        await tg_client.answer_callback_query(
            reply.callback_query_id,
            text=reply.callback_toast,
        )

    if reply.photo_bytes is not None:
        await tg_client.send_photo(
            chat_id=reply.chat_id,
            content=reply.photo_bytes,
            filename=reply.photo_filename or "blip.png",
            caption=reply.text,
            reply_markup=reply.reply_markup,
        )
        return

    if reply.document_bytes is not None and reply.document_filename:
        await tg_client.send_document(
            chat_id=reply.chat_id,
            filename=reply.document_filename,
            content=reply.document_bytes,
            caption=reply.text,
        )
        return

    if reply.edit_message_id is not None:
        await tg_client.edit_message_text(
            chat_id=reply.chat_id,
            message_id=reply.edit_message_id,
            text=reply.text,
            reply_markup=reply.reply_markup,
        )
        return

    await tg_client.send_message(
        chat_id=reply.chat_id,
        text=reply.text,
        reply_markup=reply.reply_markup,
    )
