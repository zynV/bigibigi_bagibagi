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
async def test_unrelated_chat_never_reaches_engine(caplog):
    engine = SimpleNamespace(receive=AsyncMock())
    dispatcher = Dispatcher()
    dispatcher.include_router(make_router(settings(), engine, 42, "party_bot"))
    bot = Bot("123:fake")
    try:
        with caplog.at_level("INFO"):
            await dispatcher.feed_update(bot, Update(update_id=1, message=message(chat_id=-999)))
        engine.receive.assert_not_awaited()
        assert "chat_id=-999 configured_chat_id=-100123" in caplog.text
        assert "Привет" not in caplog.text
        assert "Анна" not in caplog.text
    finally:
        await dispatcher.storage.close()
        await bot.session.close()


@pytest.mark.parametrize("user_id,thread_id,permitted", [(1, None, True), (99, None, False),
                                                        (1, 10, True), (99, 10, False)])
@pytest.mark.asyncio
async def test_only_admin_can_discover_ids_outside_configured_chat(user_id, thread_id, permitted):
    engine = SimpleNamespace(receive=AsyncMock())
    dispatcher = Dispatcher()
    dispatcher.include_router(make_router(settings(thread_id=20), engine, 42, "party_bot"))
    bot = Bot("123:fake")
    bot.get_me = AsyncMock(return_value=User(id=42, is_bot=True, first_name="Дух", username="party_bot"))
    bot.session.make_request = AsyncMock(return_value=message("ok", user_id=42, bot=True))
    try:
        value = message("/id@party_bot", user_id=user_id, chat_id=-999, message_thread_id=thread_id)
        await dispatcher.feed_update(bot, Update(update_id=1, message=value))
        if permitted:
            bot.session.make_request.assert_awaited_once()
            request = bot.session.make_request.await_args.args[1]
            assert request.chat_id == -999
            assert "GROUP_CHAT_ID=-999" in request.text
            assert "В .env сейчас: -100123" in request.text
        else:
            bot.session.make_request.assert_not_awaited()
        engine.receive.assert_not_awaited()
    finally:
        await dispatcher.storage.close()
        await bot.session.close()


@pytest.mark.asyncio
async def test_start_replies_without_ai_even_during_quiet_hours():
    engine = SimpleNamespace(receive=AsyncMock())
    dispatcher = Dispatcher()
    dispatcher.include_router(make_router(settings(), engine, 42, "party_bot"))
    bot = Bot("123:fake")
    bot.get_me = AsyncMock(return_value=User(id=42, is_bot=True, first_name="Дух", username="party_bot"))
    bot.session.make_request = AsyncMock(return_value=message("ok", user_id=42, bot=True))
    try:
        value = message("/start@party_bot").model_copy(update={
            "date": datetime(2026, 12, 6, 0, 0, tzinfo=timezone.utc)})
        await dispatcher.feed_update(bot, Update(update_id=1, message=value))
        bot.session.make_request.assert_awaited_once()
        assert "новогодний движ" in bot.session.make_request.await_args.args[1].text
        engine.receive.assert_not_awaited()
    finally:
        await dispatcher.storage.close()
        await bot.session.close()
