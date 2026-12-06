from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

from .brain import Brain
from .config import Settings
from .engine import Engine
from .handlers import make_router
from .store import Store


async def scheduler(engine: Engine) -> None:
    while True:
        try:
            await engine.tick(time.time())
        except Exception as exc:
            logging.error("Scheduler error (%s)", type(exc).__name__)
            await asyncio.sleep(10)
        await asyncio.sleep(1)


async def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # HTTP debug logging can contain credentials and conversation fragments.
    for name in ("httpx", "httpcore", "openai"):
        logging.getLogger(name).setLevel(logging.WARNING)
    store = Store(settings.database)
    brain = Brain(settings)
    bot = Bot(settings.token)
    dispatcher = Dispatcher()
    task: asyncio.Task | None = None
    try:
        await store.open(settings.chat_id, settings.thread_id)
        me = await bot.me()
        if not me.can_read_all_group_messages:
            logging.warning("Disable Group Privacy using BotFather /setprivacy so the bot can follow the conversation")
        engine = Engine(settings, store, brain, bot)
        await engine.initialize(time.time())
        dispatcher.include_router(make_router(settings, engine, me.id, me.username or ""))
        await bot.set_my_commands([
            BotCommand(command="help", description="О боте"),
            BotCommand(command="status", description="Режим и лимиты"),
            BotCommand(command="pause", description="Приостановить реплики"),
            BotCommand(command="resume", description="Вернуть бота в разговор"),
            BotCommand(command="id", description="ID чата и пользователя"),
        ])
        await bot.delete_webhook(drop_pending_updates=False)
        task = asyncio.create_task(scheduler(engine))
        logging.info("New Year companion started for chat_id=%s thread_id=%s bot=@%s",
                     settings.chat_id, settings.thread_id, me.username)
        await dispatcher.start_polling(bot, allowed_updates=["message"], close_bot_session=False)
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await dispatcher.storage.close()
        await bot.session.close()
        await brain.close()
        await store.close()


if __name__ == "__main__":
    asyncio.run(main())
