from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import DeleteMessage, EditMessageText

from ..shopping_bot.config import Settings
from ..shopping_bot.handlers import Form, receive_products, start_entry
from ..shopping_bot.main import AccessMiddleware
from ..shopping_bot.service import ShoppingService
from ..shopping_bot.ui import DELETE_NOTICE, ShoppingUI

CHAT = -1001234567890


class FakeBot:
    def __init__(self):
        self.counter, self.input_counter, self.messages = 100, 10000, {}
        self.send_message = AsyncMock(side_effect=self.send)
        self.edit_message_text = AsyncMock(side_effect=self.edit)
        self.delete_message = AsyncMock(side_effect=self.delete)

    async def send(self, chat_id, text, reply_markup=None):
        self.counter += 1
        message = SimpleNamespace(message_id=self.counter, chat=SimpleNamespace(id=chat_id),
                                  text=text, reply_markup=reply_markup)
        self.messages[message.message_id] = message
        return message

    async def edit(self, chat_id, message_id, text, reply_markup=None):
        if message_id not in self.messages:
            raise TelegramBadRequest(method=EditMessageText(chat_id=chat_id, message_id=message_id, text=text),
                                     message="message to edit not found")
        message = self.messages[message_id]
        message.text, message.reply_markup = text, reply_markup
        return message

    async def delete(self, chat_id, message_id):
        self.messages.pop(message_id, None)


def state(storage=None, user_id=11):
    return FSMContext(storage=storage or MemoryStorage(),
                      key=StorageKey(bot_id=1, chat_id=CHAT, user_id=user_id))


def user(user_id=11):
    return SimpleNamespace(id=user_id, full_name=f"User {user_id}")


def message(bot, text, reply_id=None, user_id=11):
    bot.input_counter += 1

    async def answer(text, **kwargs):
        return await bot.send_message(CHAT, text, **kwargs)

    return SimpleNamespace(bot=bot, chat=SimpleNamespace(id=CHAT), text=text,
                           message_id=bot.input_counter, from_user=user(user_id),
                           reply_to_message=SimpleNamespace(message_id=reply_id) if reply_id else None,
                           answer=answer)


@pytest.mark.asyncio
async def test_save_cleans_input_and_reuses_menu_after_ui_restart(tmp_path):
    service = ShoppingService(tmp_path / "list.sqlite3", CHAT)
    await service.initialize()
    bot, form = FakeBot(), state()
    ui = ShoppingUI(service, "Покупки")
    await start_entry(bot, user(), form, ui)
    draft = await form.get_data()
    value = message(bot, "Молоко — 2 л\nХліб", draft["prompt_id"])
    await receive_products(value, form, service, ui)
    assert len(await service.items()) == 2
    assert await form.get_state() is None
    bot.delete_message.assert_any_await(chat_id=CHAT, message_id=value.message_id)
    assert len(bot.messages) == 1
    menu_id = await service.menu_id()
    await ShoppingUI(service, "Покупки").render(bot)
    assert list(bot.messages) == [menu_id]
    assert bot.send_message.await_count == 2


@pytest.mark.asyncio
async def test_invalid_bulk_input_saves_nothing_and_keeps_retry_prompt(tmp_path):
    service = ShoppingService(tmp_path / "list.sqlite3", CHAT)
    await service.initialize()
    bot, form = FakeBot(), state()
    ui = ShoppingUI(service, "Покупки")
    await start_entry(bot, user(), form, ui)
    prompt = (await form.get_data())["prompt_id"]
    value = message(bot, "Хліб\nМолоко — 0 л", prompt)
    await receive_products(value, form, service, ui)
    assert await service.items() == []
    assert prompt in bot.messages
    assert await form.get_state() == Form.adding.state
    assert all(call.kwargs["message_id"] != value.message_id for call in bot.delete_message.await_args_list)
    await receive_products(message(bot, "Молоко — 1 л", prompt), form, service, ui)
    assert len(await service.items()) == 1
    assert len(bot.messages) == 1


@pytest.mark.asyncio
async def test_two_people_have_separate_prompts_and_unrelated_chat_is_ignored(tmp_path):
    service = ShoppingService(tmp_path / "list.sqlite3", CHAT)
    await service.initialize()
    bot, storage = FakeBot(), MemoryStorage()
    first, second = state(storage, 11), state(storage, 22)
    ui = ShoppingUI(service, "Покупки")
    await start_entry(bot, user(11), first, ui)
    await start_entry(bot, user(22), second, ui)
    a, b = await first.get_data(), await second.get_data()
    await receive_products(message(bot, "Привіт", user_id=11), first, service, ui)
    assert await service.items() == []
    await receive_products(message(bot, "Молоко", a["prompt_id"], 11), first, service, ui)
    assert b["prompt_id"] in bot.messages
    assert await second.get_state() == Form.adding.state
    await receive_products(message(bot, "Яйця — 10 шт", b["prompt_id"], 22), second, service, ui)
    assert len(await service.items()) == 2
    assert len(bot.messages) == 1


@pytest.mark.asyncio
async def test_missing_delete_permission_does_not_lose_the_saved_list(tmp_path):
    service = ShoppingService(tmp_path / "list.sqlite3", CHAT)
    await service.initialize()
    bot, form = FakeBot(), state()
    ui = ShoppingUI(service, "Покупки")
    await start_entry(bot, user(), form, ui)
    prompt = (await form.get_data())["prompt_id"]
    value = message(bot, "Хліб", prompt)

    async def denied(chat_id, message_id):
        if message_id == value.message_id:
            raise TelegramBadRequest(method=DeleteMessage(chat_id=chat_id, message_id=message_id),
                                     message="not enough rights")
        return await bot.delete(chat_id, message_id)

    bot.delete_message.side_effect = denied
    await receive_products(value, form, service, ui)
    assert len(await service.items()) == 1
    assert DELETE_NOTICE in bot.messages[await service.menu_id()].text
    assert await form.get_state() is None


@pytest.mark.asyncio
async def test_access_blocks_other_users_and_chats():
    settings = Settings("123:token", CHAT, frozenset({11, 22}), Path("unused.sqlite3"))
    access = AccessMiddleware(settings)
    handler = AsyncMock()
    event = SimpleNamespace(chat=SimpleNamespace(id=CHAT), from_user=user(33))
    await access(handler, event, {})
    handler.assert_not_awaited()
    event.from_user = user(11)
    event.chat.id = -999
    await access(handler, event, {})
    handler.assert_not_awaited()
    event.chat.id = CHAT
    await access(handler, event, {})
    handler.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_after_a_failed_telegram_response_does_not_add_twice(tmp_path):
    service = ShoppingService(tmp_path / "list.sqlite3", CHAT)
    await service.initialize()
    bot, form = FakeBot(), state()
    ui = ShoppingUI(service, "Покупки")
    await start_entry(bot, user(), form, ui)
    prompt = (await form.get_data())["prompt_id"]
    original_render = ui.render
    ui.render = AsyncMock(side_effect=RuntimeError("Telegram unavailable"))
    with pytest.raises(RuntimeError, match="Telegram unavailable"):
        await receive_products(message(bot, "Молоко — 1 л", prompt), form, service, ui)
    assert (await service.items())[0].quantity == "1"
    assert await form.get_state() == Form.adding.state

    ui.render = original_render
    await receive_products(message(bot, "Молоко — 1 л", prompt), form, service, ui)
    assert len(await service.items()) == 1
    assert (await service.items())[0].quantity == "1"
    assert await form.get_state() is None
    assert len(bot.messages) == 1
