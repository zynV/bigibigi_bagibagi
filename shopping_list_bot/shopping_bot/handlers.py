from __future__ import annotations

import re
from html import escape
from uuid import uuid4

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, ForceReply, Message

from .products import parse_products
from .service import ShoppingService
from .ui import DELETE_NOTICE, ShoppingUI, clear_form, delete_message, label

router = Router(name="shopping")


class Form(StatesGroup):
    adding = State()
    editing = State()
    finishing = State()


async def start_entry(bot, user, state, ui, *, item=None):
    await clear_form(bot, ui.service.chat_id, state)
    await ui.render(bot)
    if item is None:
        text = "Надішліть продукти, кожен з нового рядка:\n<code>Молоко — 2 л\nЯйця — 10 шт\nХліб</code>"
    else:
        text = f"Нова назва та кількість замість:\n<code>{escape(label(item))}</code>"
    prompt = await bot.send_message(
        ui.service.chat_id,
        f'<a href="tg://user?id={user.id}">{escape(user.full_name)}</a>, {text}\nСкасувати: /cancel',
        reply_markup=ForceReply(selective=False, input_field_placeholder="Молоко — 2 л"),
    )
    await state.set_state(Form.editing if item else Form.adding)
    await state.update_data(prompt_id=prompt.message_id, request_id=uuid4().hex)
    if item:
        await state.update_data(item_id=item.id, version=item.version)


async def ask_finish(bot, state, ui, source_id=None):
    await clear_form(bot, ui.service.chat_id, state)
    if not any(item.status == "bought" for item in await ui.service.items()):
        await ui.render(bot, notice="Спочатку позначте продукти, які вже взяли.", source_id=source_id)
        return
    token = uuid4().hex
    await state.set_state(Form.finishing)
    await state.update_data(finish_token=token)
    await ui.show(
        bot, "<b>🏁 Завершити похід?</b>\nКуплене перейде в історію. Невзяті продукти залишаться у списку.",
        [[("✅ Завершити", f"finish:{token}"), ("⬅️ Назад", "list")]], source_id,
    )


@router.message(CommandStart())
@router.message(Command("list", "menu"))
async def list_command(message: Message, state: FSMContext, ui: ShoppingUI):
    await clear_form(message.bot, message.chat.id, state)
    await ui.render(message.bot)


@router.message(Command("add"))
async def add_command(message: Message, state: FSMContext, ui: ShoppingUI):
    await start_entry(message.bot, message.from_user, state, ui)


@router.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext, ui: ShoppingUI):
    await clear_form(message.bot, message.chat.id, state)
    await ui.render(message.bot, notice="Введення скасовано.")


@router.message(Command("done"))
async def done_command(message: Message, state: FSMContext, ui: ShoppingUI):
    await ask_finish(message.bot, state, ui)


@router.message(Command("history"))
async def history_command(message: Message, state: FSMContext, ui: ShoppingUI):
    await clear_form(message.bot, message.chat.id, state)
    await ui.history(message.bot)


@router.message(Command("help"))
async def help_command(message: Message, state: FSMContext, ui: ShoppingUI):
    await clear_form(message.bot, message.chat.id, state)
    await ui.show(
        message.bot,
        "<b>🛒 Спільний список покупок</b>\n"
        "➕ Додати → відповісти списком продуктів.\n"
        "Приклади: <code>Молоко — 2 л</code>, <code>Яйця — 10 шт</code>, <code>Хліб</code>.\n"
        "Без кількості додається 1 шт. Однакові непокуплені продукти з однаковою одиницею об’єднуються.\n"
        "Натискання на продукт: взяти / повернути. Зміни й видалення — через «✏️ Змінити / видалити».\n"
        "Завершення походу зберігає куплене в історії, а невзяте залишає.\n"
        "Команди: /list, /add, /done, /history, /cancel, /help.",
        [[("⬅️ До списку", "list")]],
    )


@router.message(StateFilter(Form.adding, Form.editing), F.text)
async def receive_products(message: Message, state: FSMContext, service: ShoppingService, ui: ShoppingUI):
    data = await state.get_data()
    if not message.reply_to_message or message.reply_to_message.message_id != data.get("prompt_id"):
        return
    inputs = list(data.get("input_ids", []))
    if message.message_id not in inputs:
        inputs.append(message.message_id)
    await state.update_data(input_ids=inputs)
    try:
        products = parse_products(message.text)
        if await state.get_state() == Form.editing.state:
            if len(products) != 1:
                raise ValueError("Для зміни надішліть лише один продукт.")
            changed = await service.edit(data["item_id"], data["version"], products[0])
            if not changed:
                await clear_form(message.bot, message.chat.id, state, keep_input=True)
                await ui.render(message.bot, notice="Цю позицію вже змінили. Відкрийте її ще раз.")
                return
            notice = "✅ Продукт змінено."
        else:
            changed = await service.add(products, message.from_user.full_name,
                                        f"add:{message.chat.id}:{data['request_id']}")
            notice = f"✅ Додано рядків: {len(products)}." if changed else "✅ Цей список уже збережено."
    except ValueError as exc:
        warning = await message.answer(f"⚠️ {escape(str(exc))}\nВідповідайте на попередній запит ще раз.")
        if data.get("error_id"):
            await delete_message(message.bot, message.chat.id, data["error_id"])
        await state.update_data(error_id=warning.message_id)
        return
    await ui.render(message.bot, notice=notice)
    if not await clear_form(message.bot, message.chat.id, state):
        await ui.render(message.bot, notice=f"{notice}\n{DELETE_NOTICE}")


@router.callback_query(F.data.in_({"list", "add", "manage", "finishask"}))
async def menu_button(call: CallbackQuery, state: FSMContext, ui: ShoppingUI):
    await call.answer()
    if call.data == "add":
        await start_entry(call.bot, call.from_user, state, ui)
    elif call.data == "finishask":
        await ask_finish(call.bot, state, ui, call.message.message_id)
    else:
        await clear_form(call.bot, call.message.chat.id, state)
        await ui.render(call.bot, manage=call.data == "manage", source_id=call.message.message_id)


@router.callback_query(F.data.regexp(r"^(page|managepage|history):\d+$"))
async def page_button(call: CallbackQuery, state: FSMContext, ui: ShoppingUI):
    action, raw_page = call.data.split(":")
    await call.answer()
    await clear_form(call.bot, call.message.chat.id, state)
    if action == "history":
        await ui.history(call.bot, page=int(raw_page), source_id=call.message.message_id)
    else:
        await ui.render(call.bot, page=int(raw_page), manage=action == "managepage",
                        source_id=call.message.message_id)


@router.callback_query(F.data.regexp(r"^trip:\d+:\d+$"))
async def trip_button(call: CallbackQuery, ui: ShoppingUI):
    _, raw_id, raw_page = call.data.split(":")
    if not 0 < int(raw_id) < 2**63:
        await call.answer("Некоректний похід.", show_alert=True)
        return
    await call.answer()
    await ui.trip(call.bot, int(raw_id), page=int(raw_page), source_id=call.message.message_id)


@router.callback_query(F.data.startswith("finish:"))
async def finish_button(call: CallbackQuery, state: FSMContext, service: ShoppingService, ui: ShoppingUI):
    data = await state.get_data()
    if await state.get_state() != Form.finishing.state or data.get("finish_token") != call.data.removeprefix("finish:"):
        await call.answer("Підтвердження застаріло або належить іншому учаснику.", show_alert=True)
        return
    await call.answer()
    trip_id, created = await service.finish(call.from_user.full_name, f"finish:{data['finish_token']}")
    notice = "🏁 Похід збережено. Невзяті продукти залишились." if trip_id else "Куплених продуктів поки немає."
    if not created:
        notice = "Цей похід уже збережено."
    await ui.render(call.bot, notice=notice)
    await clear_form(call.bot, call.message.chat.id, state)


@router.callback_query(F.data.regexp(r"^(take|put|item|edit|askdel|delete):\d+:\d+$"))
async def item_button(call: CallbackQuery, state: FSMContext, service: ShoppingService, ui: ShoppingUI):
    action, raw_id, raw_version = call.data.split(":")
    item_id, version = int(raw_id), int(raw_version)
    if not (0 < item_id < 2**63 and 0 < version < 2**63):
        await call.answer("Некоректна позиція.", show_alert=True)
        return
    await call.answer()
    try:
        if action in {"take", "put", "delete"}:
            if action == "delete":
                changed = await service.delete(item_id, version)
            else:
                changed = await service.set_bought(item_id, version, action == "take", call.from_user.full_name)
            await ui.render(call.bot, notice=None if changed else "Позицію вже оновлено. Список актуалізовано.",
                            source_id=call.message.message_id)
            return
        item = await service.get_item(item_id)
        if item is None or item.version != version:
            await ui.render(call.bot, notice="Позицію вже оновлено.", source_id=call.message.message_id)
            return
        if action == "edit":
            await start_entry(call.bot, call.from_user, state, ui, item=item)
        elif action == "askdel":
            await ui.show(call.bot, f"Видалити <b>{escape(label(item))}</b>?",
                          [[("🗑 Видалити", f"delete:{item.id}:{item.version}"), ("⬅️ Назад", "manage")]],
                          call.message.message_id)
        else:
            text = f"<b>{escape(label(item))}</b>\nДодав/ла: {escape(item.added_by)}"
            if item.bought_by:
                text += f"\nВзято: {escape(item.bought_by)}"
            await ui.show(call.bot, text, [
                [("✏️ Змінити", f"edit:{item.id}:{item.version}"), ("🗑 Видалити", f"askdel:{item.id}:{item.version}")],
                [("⬅️ До списку", "list")],
            ], call.message.message_id)
    except ValueError as exc:
        await ui.render(call.bot, notice=str(exc), source_id=call.message.message_id)
