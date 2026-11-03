from __future__ import annotations

import asyncio
import logging

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation
from aiogram.fsm.strategy import FSMStrategy
from aiogram.types import CallbackQuery, Message

from .config import Settings
from .handlers import router
from .service import ShoppingService
from .ui import ShoppingUI, delete_message


class AccessMiddleware(BaseMiddleware):
    def __init__(self, settings: Settings):
        self.settings = settings

    async def __call__(self, handler, event, data):
        message = event.message if isinstance(event, CallbackQuery) else event
        chat_id = message.chat.id if message else None
        user_id = event.from_user.id if event.from_user else None
        if chat_id != self.settings.chat_id or user_id not in self.settings.users:
            if isinstance(event, CallbackQuery):
                await event.answer("Доступ заборонено.", show_alert=True)
            return None
        return await handler(event, data)


class CommandCleanupMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: Message, data):
        result = await handler(event, data)
        if data.get("command") is not None:
            await delete_message(event.bot, event.chat.id, event.message_id)
        return result


async def main():
    settings = Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    service = ShoppingService(settings.database, settings.chat_id)
    await service.initialize()
    dp = Dispatcher(storage=MemoryStorage(), events_isolation=SimpleEventIsolation(),
                    fsm_strategy=FSMStrategy.USER_IN_CHAT)
    dp["service"], dp["ui"] = service, ShoppingUI(service, settings.title)
    access = AccessMiddleware(settings)
    dp.message.outer_middleware(access)
    dp.callback_query.outer_middleware(access)
    dp.message.middleware(CommandCleanupMiddleware())
    dp.include_router(router)
    bot = Bot(settings.token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        await bot.delete_webhook(drop_pending_updates=False)
        logging.info("Shopping bot started with long polling (authorized chat %s)", settings.chat_id)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await dp.storage.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
