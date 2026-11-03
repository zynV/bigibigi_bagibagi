from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .service import Item, ShoppingService

WARSAW = ZoneInfo("Europe/Warsaw")
logger = logging.getLogger(__name__)
PAGE_SIZE = 8
DELETE_NOTICE = "⚠️ Для прибирання ваших повідомлень надайте боту право адміністратора «Видаляти повідомлення»."


def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        for row in rows
    ])


def label(item: Item) -> str:
    return f"{item.name} — {item.quantity.replace('.', ',')} {item.unit}"


def page_slice(items, page, size=PAGE_SIZE):
    pages = max(1, (len(items) + size - 1) // size)
    page = max(0, min(page, pages - 1))
    return items[page * size:(page + 1) * size], page, pages


def navigation(page, pages, prefix):
    row = []
    if page:
        row.append(("⬅️ Попередні", f"{prefix}:{page - 1}"))
    if page + 1 < pages:
        row.append(("Наступні ➡️", f"{prefix}:{page + 1}"))
    return [row] if row else []


async def delete_message(bot, chat_id, message_id):
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
        return True
    except (TelegramBadRequest, TelegramForbiddenError) as exc:
        if "message to delete not found" in exc.message.lower():
            return True
        logger.warning("Cannot delete shopping message %s in %s: %s", message_id, chat_id, exc.message)
        return False


async def clear_form(bot, chat_id, state, *, keep_input=False):
    data = await state.get_data()
    await state.clear()
    bot_ids = {data.get("prompt_id"), data.get("error_id")} - {None}
    input_ids = set() if keep_input else set(data.get("input_ids", []))
    removed = True
    for message_id in sorted(bot_ids | input_ids):
        success = await delete_message(bot, chat_id, message_id)
        if message_id in input_ids and not success:
            removed = False
    return removed


class ShoppingUI:
    def __init__(self, service: ShoppingService, title: str):
        self.service, self.title = service, title
        self.lock = asyncio.Lock()

    async def _show(self, bot, text, markup, source_id=None):
        chat_id = self.service.chat_id
        target = await self.service.menu_id() or source_id
        obsolete = set()
        if target:
            try:
                await bot.edit_message_text(chat_id=chat_id, message_id=target, text=text, reply_markup=markup)
            except TelegramBadRequest as exc:
                error = exc.message.lower()
                if "message is not modified" in error:
                    pass
                elif "message to edit not found" in error or "message can't be edited" in error:
                    message = await bot.send_message(chat_id, text, reply_markup=markup)
                    obsolete.add(target)
                    target = message.message_id
                else:
                    raise
        else:
            message = await bot.send_message(chat_id, text, reply_markup=markup)
            target = message.message_id
        await self.service.set_menu_id(target)
        if source_id and source_id != target:
            obsolete.add(source_id)
        for message_id in obsolete:
            await delete_message(bot, chat_id, message_id)
        return target

    async def show(self, bot, text, rows, source_id=None):
        async with self.lock:
            return await self._show(bot, text, keyboard(rows), source_id)

    async def render(self, bot, *, page=0, manage=False, notice=None, source_id=None):
        async with self.lock:
            all_items = await self.service.items()
            selected, page, pages = page_slice(all_items, page)
            pending = sum(item.status == "pending" for item in all_items)
            text = f"<b>🛒 {escape(self.title)}</b>\nЗалишилось: <b>{pending}</b> · Взято: <b>{len(all_items) - pending}</b>"
            text += "\n\nОберіть продукт для зміни." if manage else "\n\nНатисніть на продукт, коли покладете його в кошик."
            if not all_items:
                text += "\nСписок порожній. Додайте продукти кнопкою нижче."
            if pages > 1:
                text += f"\nСторінка {page + 1} з {pages}"
            if notice:
                text += f"\n\n{escape(notice)}"
            rows = []
            for item in selected:
                action = "item" if manage else ("take" if item.status == "pending" else "put")
                mark = "⬜" if item.status == "pending" else "✅"
                rows.append([(f"{mark} {label(item)}", f"{action}:{item.id}:{item.version}")])
            rows += navigation(page, pages, "managepage" if manage else "page")
            if manage:
                rows.append([("⬅️ До списку", "list")])
            else:
                rows += [
                    [("➕ Додати", "add"), ("✏️ Змінити / видалити", "manage")],
                    [("🏁 Завершити похід", "finishask"), ("📜 Історія", "history:0")],
                ]
            return await self._show(bot, text, keyboard(rows), source_id)

    async def history(self, bot, *, page=0, source_id=None):
        async with self.lock:
            trips = await self.service.trips()
            selected, page, pages = page_slice(trips, page, 5)
            text = "<b>📜 Попередні походи в магазин</b>"
            if not trips:
                text += "\nЗавершених походів ще немає."
            rows = []
            for trip in selected:
                local = datetime.fromisoformat(trip.completed_at).astimezone(WARSAW)
                rows.append([(f"{local:%d.%m.%Y %H:%M} · {trip.count} поз.", f"trip:{trip.id}:0")])
            rows += navigation(page, pages, "history")
            rows.append([("⬅️ До списку", "list")])
            return await self._show(bot, text, keyboard(rows), source_id)

    async def trip(self, bot, trip_id, *, page=0, source_id=None):
        async with self.lock:
            items = await self.service.trip_items(trip_id)
            trips = await self.service.trips()
            trip = next((value for value in trips if value.id == trip_id), None)
            if trip is None:
                return await self._show(bot, "Цей похід недоступний.", keyboard([[("⬅️ Історія", "history:0")]]), source_id)
            selected, page, pages = page_slice(items, page)
            local = datetime.fromisoformat(trip.completed_at).astimezone(WARSAW)
            text = f"<b>🛍 Покупки {local:%d.%m.%Y %H:%M}</b>\nЗавершив/ла: {escape(trip.completed_by)}"
            text += "\n\n" + "\n".join(f"✅ {escape(label(item))}" for item in selected)
            if pages > 1:
                text += f"\n\nСторінка {page + 1} з {pages}"
            rows = navigation(page, pages, f"trip:{trip_id}")
            rows += [[("⬅️ Історія", "history:0"), ("🛒 Список", "list")]]
            return await self._show(bot, text, keyboard(rows), source_id)
