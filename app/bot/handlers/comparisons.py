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
CATEGORIES_PER_PAGE = 3


def category_page(report: Report, previous: Report, page: int):
    current, old = dict(report.categories), dict(previous.categories)
    names = sorted(current.keys() | old.keys(), key=lambda name: (-current.get(name, 0), name))
    pages = max(1, (len(names) + CATEGORIES_PER_PAGE - 1) // CATEGORIES_PER_PAGE)
    page = max(0, min(page, pages - 1))
    return names[page * CATEGORIES_PER_PAGE:(page + 1) * CATEGORIES_PER_PAGE], page, pages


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


def spending_table(selected: tuple[int, int], baseline: tuple[int, int],
                   rows: list[tuple[str, int, int]]) -> str:
    """Keep names/emoji in a legend; the grid contains fixed-width text and numbers."""
    cells = [("Хто", f"{baseline[1]:02d}.{baseline[0]:04d}",
              f"{selected[1]:02d}.{selected[0]:04d}")]
    cells.extend((label, money(old).removesuffix(" zł"), money(amount).removesuffix(" zł"))
                 for label, old, amount in rows)
    widths = [max(len(row[column]) for row in cells) for column in range(3)]

    def border(left, middle, right):
        return left + middle.join("─" * (width + 2) for width in widths) + right

    def row_text(row):
        return "│ " + " │ ".join(
            value.ljust(widths[index]) if index == 0 else value.rjust(widths[index])
            for index, value in enumerate(row)
        ) + " │"

    lines = [border("┌", "┬", "┐"), row_text(cells[0]), border("├", "┼", "┤")]
    lines.extend(row_text(row) for row in cells[1:])
    lines.append(border("└", "┴", "┘"))
    return "<pre>" + escape("\n".join(lines)) + "</pre>"


def comparison_text(selected: tuple[int, int], baseline: tuple[int, int],
                    report: Report, previous: Report, page: int = 0) -> str:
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
    names, page, pages = category_page(report, previous, page)
    if not names:
        lines.extend(["", "Витрат в обох місяцях немає."])
    else:
        participants = {}
        for source in (previous, report):
            for members in source.category_authors.values():
                for user_id, author, _ in members:
                    participants[user_id] = author
        numbers = {user_id: index for index, user_id in enumerate(sorted(participants), 1)}
        lines.extend(["", "<b>За категоріями · суми в zł</b>"])
        lines.extend(f"Учасник {numbers[user_id]} — {escape(participants[user_id])}"
                     for user_id in sorted(participants))
        for name in names:
            amount, old = current_categories.get(name, 0), old_categories.get(name, 0)
            lines.append(f"\n<b>{escape(name)}</b>")
            rows = []
            current_members = {user_id: (author, value)
                               for user_id, author, value in report.category_authors.get(name, [])}
            old_members = {user_id: (author, value)
                           for user_id, author, value in previous.category_authors.get(name, [])}
            for user_id in sorted(current_members.keys() | old_members.keys()):
                if user_id in current_members:
                    author, value = current_members[user_id]
                else:
                    author, value = old_members[user_id][0], 0
                old_value = old_members.get(user_id, (author, 0))[1]
                rows.append((f"Учасник {numbers[user_id]}", old_value, value))
            rows.append(("Разом", old, amount))
            lines.append(spending_table(selected, baseline, rows))
            lines.append(f"Зміна: {change_text(amount, old)}")
    if pages > 1:
        lines.append(f"\nСторінка {page + 1} з {pages}")
    return "\n".join(lines)


def comparison_keyboard(selected: tuple[int, int], baseline: tuple[int, int],
                        page: int = 0, pages: int = 1) -> InlineKeyboardMarkup:
    rows = []
    navigation = []
    for target, label in ((page - 1, "⬅️ Категорії"), (page + 1, "Категорії ➡️")):
        if 0 <= target < pages:
            navigation.append(InlineKeyboardButton(
                text=label, callback_data=f"compare:{selected[0]:04d}-{selected[1]:02d}:{baseline[0]:04d}-{baseline[1]:02d}:{target}",
            ))
    if navigation:
        rows.append(navigation)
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
        page = 0
        if call.data == "menu:compare":
            selected = current_month()
            baseline = shift_month(*selected, -1)
        else:
            match = re.fullmatch(r"compare:(\d{4})-(\d{2}):(\d{4})-(\d{2})(?::(\d+))?", call.data)
            if match is None:
                raise ValueError("Invalid comparison")
            selected, baseline = (int(match[1]), int(match[2])), (int(match[3]), int(match[4]))
            page = int(match[5] or 0)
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
    _, page, pages = category_page(report, previous, page)
    await clear_expense(call.bot, call.message.chat.id, state)
    await ui.show(call.bot, call.message.chat.id,
                  comparison_text(selected, baseline, report, previous, page),
                  comparison_keyboard(selected, baseline, page, pages), message_id=call.message.message_id)
