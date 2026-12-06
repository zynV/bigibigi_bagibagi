from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.types import Chat, Message, Update, User

from ..party_bot.config import Settings
from ..party_bot.handlers import addressed, allowed, make_router


def message(text="Привет", user_id=1, chat_id=-100123, bot=False, **kwargs):
    return Message(message_id=5, date=datetime.now(timezone.utc),
                   chat=Chat(id=chat_id, type="supergroup"),
                   from_user=User(id=user_id, is_bot=bot, first_name="Анна"), text=text, **kwargs)


def settings(**kwargs):
    return Settings("123:fake", "fake", -100123, frozenset({1}), Path("unused.sqlite3"), **kwargs)


def test_chat_and_topic_filters_exclude_other_chats_and_bots():
    assert allowed(message(user_id=99), settings())
    assert not allowed(message(chat_id=-999), settings())
    assert not allowed(message(bot=True), settings())
    assert not allowed(message(), settings(thread_id=10))
    assert allowed(message(message_thread_id=10), settings(thread_id=10))


def test_mentions_and_replies_only_address_this_bot():
    assert addressed(message("Эй @Party_Bot, поддержи"), 42, "party_bot")
    assert not addressed(message("@party_bot_other"), 42, "party_bot")
    assert addressed(message(reply_to_message=message(user_id=42, bot=True)), 42, "party_bot")
    assert not addressed(message(reply_to_message=message(user_id=43)), 42, "party_bot")


@pytest.mark.parametrize("admin, paused", [(True, True), (True, False), (False, True)])
@pytest.mark.asyncio
async def test_dispatcher_routes_pause_and_checks_configured_admin(admin, paused):
    engine = SimpleNamespace(pause=AsyncMock(), receive=AsyncMock())
    dispatcher = Dispatcher()
    dispatcher.include_router(make_router(settings(), engine, 42, "party_bot"))
    bot = Bot("123:fake")
    bot.get_me = AsyncMock(return_value=User(id=42, is_bot=True, first_name="Дух", username="party_bot"))
    bot.session.make_request = AsyncMock(return_value=message("ok", user_id=42, bot=True))
    try:
        value = message("/pause@party_bot" if paused else "/resume", user_id=1 if admin else 99)
        await dispatcher.feed_update(bot, Update(update_id=1, message=value))
        if admin:
            engine.pause.assert_awaited_once_with(paused)
        else:
            engine.pause.assert_not_awaited()
        engine.receive.assert_not_awaited()
    finally:
        await dispatcher.storage.close()
        await bot.session.close()


@pytest.mark.asyncio
async def test_unrelated_chat_never_reaches_engine():
    engine = SimpleNamespace(receive=AsyncMock())
    dispatcher = Dispatcher()
    dispatcher.include_router(make_router(settings(), engine, 42, "party_bot"))
    bot = Bot("123:fake")
    try:
        await dispatcher.feed_update(bot, Update(update_id=1, message=message(chat_id=-999)))
        engine.receive.assert_not_awaited()
    finally:
        await dispatcher.storage.close()
        await bot.session.close()
