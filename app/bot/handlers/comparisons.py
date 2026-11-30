"""Compare any two calendar months using the existing monthly summaries."""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from html import escape

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from app.bot.ui import ChatUI, clear_expense
from app.services.dates import current_month, month_label, shift_month
from app.services.money import money
from app.services.reports import Report, ReportService

router = Router(name="comparisons")


def change_text(amount: int, baseline: int) -> str:
    difference = amount - baseline
    signed = ("+" if difference > 0 else "") + money(difference)
    if baseline == 0:
        return f"{signed} (раніше витрат не було)" if amount else f"{signed} (0%)"
    percent = (Decimal(difference) * 100 / Decimal(baseline)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP,
    )
    percent_text = format(percent, "+.1f").replace(".", ",") if percent else "0"
    return f"{signed} ({percent_text}%)"


def comparison_text(selected: tuple[int, int], baseline: tuple[int, int],
                    report: Report, previous: Report) -> str:
    lines = [
        "<b>📈 Порівняння місяців</b>",
        f"Обраний: <b>{month_label(*selected)}</b>",
        f"Порівнюємо з: <b>{month_label(*baseline)}</b>",
        "", f"💰 Обраний: <b>{money(report.total_grosz)}</b> · операцій: {report.count}",
        f"💰 Для порівняння: <b>{money(previous.total_grosz)}</b> · операцій: {previous.count}",
        f"Зміна: <b>{change_text(report.total_grosz, previous.total_grosz)}</b>",
    ]
    if current_month() in (selected, baseline):
        lines.extend(["", "ℹ️ Поточний місяць ще триває: його сума неповна."])
    current_categories, old_categories = dict(report.categories), dict(previous.categories)
    names = sorted(current_categories.keys() | old_categories.keys(),
                   key=lambda name: (-current_categories.get(name, 0), name))
    if not names:
        lines.extend(["", "Витрат в обох місяцях немає."])
    else:
        lines.extend(["", "<b>За категоріями</b>", "Для порівняння → обраний:"])
        for name in names:
            amount, old = current_categories.get(name, 0), old_categories.get(name, 0)
            lines.append(f"\n{escape(name)}\n{money(old)} → {money(amount)}\n{change_text(amount, old)}")
    return "\n".join(lines)


def comparison_keyboard(selected: tuple[int, int], baseline: tuple[int, int]) -> InlineKeyboardMarkup:
    rows = []
    for index, (month, title) in enumerate(((selected, "Обраний"), (baseline, "Порівняння"))):
        row = []
        for offset, label in ((-1, f"⬅️ {title}"), (1, f"{title} ➡️")):
            if (offset == -1 and month == (1, 1)) or (offset == 1 and month >= current_month()):
                continue
            changed = shift_month(*month, offset)
            first, second = (changed, baseline) if index == 0 else (selected, changed)
            row.append(InlineKeyboardButton(
                text=label, callback_data=f"compare:{first[0]:04d}-{first[1]:02d}:{second[0]:04d}-{second[1]:02d}",
            ))
        if row:
            rows.append(row)
    rows.extend([
        [InlineKeyboardButton(text="📅 Поточний і попередній", callback_data="menu:compare")],
        [InlineKeyboardButton(text="⬅️ Головне меню", callback_data="menu:main")],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "menu:compare")
@router.callback_query(F.data.startswith("compare:"))
async def compare_button(call: CallbackQuery, reports: ReportService, state: FSMContext, ui: ChatUI):
    try:
        if call.data == "menu:compare":
            selected = current_month()
            baseline = shift_month(*selected, -1)
        else:
            match = re.fullmatch(r"compare:(\d{4})-(\d{2}):(\d{4})-(\d{2})", call.data)
            if match is None:
                raise ValueError("Invalid comparison")
            selected, baseline = (int(match[1]), int(match[2])), (int(match[3]), int(match[4]))
        for year, month in (selected, baseline):
            datetime(year, month, 1)
            if (year, month) > current_month():
                raise ValueError("Future month")
    except ValueError:
        await call.answer("Оберіть поточний або попередні місяці.", show_alert=True)
        return
    await call.answer()
    report = await reports.monthly_summary(call.message.chat.id, *selected)
    previous = await reports.monthly_summary(call.message.chat.id, *baseline)
    await clear_expense(call.bot, call.message.chat.id, state)
    await ui.show(call.bot, call.message.chat.id,
                  comparison_text(selected, baseline, report, previous),
                  comparison_keyboard(selected, baseline), message_id=call.message.message_id)
