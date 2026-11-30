from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.bot.handlers.reports import latest_button
from app.bot.keyboards.main import main_keyboard
from app.bot.ui import ChatUI
from app.db.seed import seed_database
from app.services.budget import BudgetService
from app.services.dates import WARSAW
from app.services.reports import HistoryItem, ReportService
from tests.test_bot_ui import CHAT_ID, BotDouble, callback, make_state
from tests.test_month_archive import database


@pytest.mark.asyncio
async def test_latest_limits_each_member_and_excludes_deleted_and_other_families(database):
    cfg, _, sessions = database
    budget = BudgetService(sessions)
    category = (await budget.categories(CHAT_ID))[0]
    reporting = ReportService(sessions)
    assert [items for _, items in await reporting.latest_by_member(CHAT_ID)] == [[], []]
    for day in range(1, 6):
        receipt, _ = await budget.add_expense(
            CHAT_ID, 11, category.id, day * 100, f"Покупка {day}", uuid4().hex,
            display_name="Перший", when=datetime(2026, 11, day, 12, tzinfo=WARSAW),
        )
    await budget.delete_expense(CHAT_ID, 11, receipt.expense_id)
    await budget.add_expense(CHAT_ID, 22, category.id, 50, None, uuid4().hex,
                             display_name="Друга")
    other = replace(cfg, group_chat_id=-1009999999999)
    await seed_database(sessions, other)
    other_category = (await budget.categories(other.group_chat_id))[0]
    await budget.add_expense(other.group_chat_id, 11, other_category.id, 999, None, uuid4().hex)
    first, second = await reporting.latest_by_member(CHAT_ID)
    assert first[0] == "Перший"
    assert [item.amount_grosz for item in first[1]] == [400, 300, 200]
    assert [item.amount_grosz for item in second[1]] == [50]
    assert first[1][0].note == "Покупка 4"
    assert first[1][0].category == "🛒 Продукти"


@pytest.mark.asyncio
async def test_latest_button_formats_details_and_reuses_menu():
    bot, ui, state = BotDouble(), ChatUI(), make_state()
    menu_id = await ui.show(bot, CHAT_ID, "Меню", main_keyboard())
    item = HistoryItem(1, "2026-11-30T12:00:00+00:00", "🛒 Продукти", 12550,
                       "A <B>", 11, "Кава & хліб")
    reports = SimpleNamespace(latest_by_member=AsyncMock(return_value=[
        ("A <B>", [item, replace(item, note=None)]), ("Друга", []),
    ]))
    await latest_button(callback(bot, menu_id, "menu:latest"), reports, state, ui)
    text = bot.messages[menu_id].text
    assert "30.11.2026 13:00" in text and "125,50 zł" in text
    assert "Кава &amp; хліб" in text and "A &lt;B&gt;" in text
    assert "🛒 Продукти" in text and "Без назви" in text
    assert "Витрат поки немає" in text
    assert bot.send_message.await_count == 1
    assert "menu:main" in str(bot.messages[menu_id].reply_markup)
    assert "menu:latest" in str(main_keyboard())
