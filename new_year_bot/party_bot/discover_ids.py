"""Run before configuring the group. Prints IDs without calling OpenAI."""
from __future__ import annotations

import asyncio
import os

from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message
from dotenv import load_dotenv

from .config import PROJECT_DIR


async def main() -> None:
    load_dotenv(PROJECT_DIR / ".env")
    token = os.getenv("BOT_TOKEN", "").strip()
    if ":" not in token:
        raise ValueError("Укажите BOT_TOKEN в new_year_bot/.env")
    bot, dispatcher = Bot(token), Dispatcher()

    @dispatcher.message(Command("id"))
    async def identify(message: Message):
        if message.from_user is None:
            return
        # Print locally; do not send setup messages into an unconfigured chat.
        print(f"GROUP_CHAT_ID={message.chat.id}\nADMIN_USER_IDS={message.from_user.id}\n"
              f"MESSAGE_THREAD_ID={message.message_thread_id or ''}", flush=True)

    try:
        await bot.delete_webhook(drop_pending_updates=False)
        print("Отправьте /id в нужной группе. Затем остановите helper: Ctrl+C.", flush=True)
        await dispatcher.start_polling(bot, allowed_updates=["message"], close_bot_session=False)
    finally:
        await dispatcher.storage.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
