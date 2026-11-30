from dataclasses import replace
from html import unescape
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.bot.handlers import comparisons
from app.bot.keyboards.main import main_keyboard
from app.bot.states.expense import ExpenseState
from app.bot.ui import ChatUI
from app.services.reports import Report
from tests.test_bot_ui import CHAT_ID, BotDouble, callback, make_state


@pytest.mark.parametrize("amount,baseline,expected", [
    (15000, 10000, "+50,00 zł (+50,0%)"),
    (5000, 10000, "−50,00 zł (-50,0%)"),
    (0, 10000, "−100,00 zł (-100,0%)"),
    (10000, 10000, "0,00 zł (0%)"),
    (0, 0, "0,00 zł (0%)"),
    (100, 0, "+1,00 zł (раніше витрат не було)"),
    (101, 100, "+0,01 zł (+1,0%)"),
])
def test_changes_and_zero_baseline(amount, baseline, expected):
    assert comparisons.change_text(amount, baseline) == expected


def test_categories_include_disappeared_and_new_and_escape_html(monkeypatch):
    monkeypatch.setattr(comparisons, "current_month", lambda: (2026, 11))
    current = Report(200, 1, [("Кава <3", 200)], [])
    old = Report(100, 1, [("👶 Діти", 100)], [])
    text = comparisons.comparison_text((2026, 11), (2025, 12), current, old)
    assert "Листопад 2026" in text and "Грудень 2025" in text
    assert "Кава &lt;3" in text and "👶 Діти" in text
    assert "+100,0%" in text and "-100,0%" in text
    assert "сума неповна" in text
    empty = Report(0, 0, [], [])
    assert "Витрат в обох місяцях немає" in comparisons.comparison_text((2025, 11), (2025, 10), empty, empty)


@pytest.mark.asyncio
async def test_navigation_compares_selected_months_and_reuses_message(monkeypatch):
    monkeypatch.setattr(comparisons, "current_month", lambda: (2026, 1))
    bot, ui, state = BotDouble(), ChatUI(), make_state()
    menu_id = await ui.show(bot, CHAT_ID, "Меню", main_keyboard())
    reports = SimpleNamespace(monthly_summary=AsyncMock(return_value=Report(100, 1, [], [])))
    await comparisons.compare_button(callback(bot, menu_id, "menu:compare"), reports, state, ui)
    assert [call.args for call in reports.monthly_summary.await_args_list] == [
        (CHAT_ID, 2026, 1), (CHAT_ID, 2025, 12),
    ]
    keys = {b.callback_data for row in bot.messages[menu_id].reply_markup.inline_keyboard for b in row}
    assert "compare:2025-12:2025-12" in keys
    assert "compare:2026-01:2025-11" in keys
    assert not any("2026-02" in key for key in keys)
    await comparisons.compare_button(callback(bot, menu_id, "compare:2025-10:2024-12"), reports, state, ui)
    assert "Жовтень 2025" in bot.messages[menu_id].text
    assert bot.send_message.await_count == 1
    assert "menu:compare" in str(main_keyboard())


@pytest.mark.asyncio
@pytest.mark.parametrize("data", ["compare:bad", "compare:2026-13:2025-12",
                                     "compare:0000-01:2025-12", "compare:2027-01:2025-12"])
async def test_invalid_months_preserve_form(monkeypatch, data):
    monkeypatch.setattr(comparisons, "current_month", lambda: (2026, 1))
    bot, ui, state = BotDouble(), ChatUI(), make_state()
    await state.set_state(ExpenseState.waiting_for_amount)
    reports = SimpleNamespace(monthly_summary=AsyncMock())
    call = callback(bot, 101, data)
    await comparisons.compare_button(call, reports, state, ui)
    reports.monthly_summary.assert_not_awaited()
    assert call.answer.await_args.kwargs["show_alert"]
    assert await state.get_state() == ExpenseState.waiting_for_amount.state


def test_report_fits_telegram_with_all_categories():
    report = Report(13000, 13, [(f"Категорія {index}", 1000) for index in range(14)], [])
    text = comparisons.comparison_text((2025, 11), (2025, 10), report, replace(report, total_grosz=0))
    visible = unescape(re.sub(r"<[^>]+>", "", text))
    assert len(visible.encode("utf-16-le")) // 2 < 4096


def test_member_breakdown_keeps_equal_names_separate_and_shows_zero():
    current = Report(300, 2, [("🛒 Продукти", 300)], [],
                     {"🛒 Продукти": [(1, "A <B>", 100), (2, "A <B>", 200)]})
    old = Report(50, 1, [("🛒 Продукти", 50)], [],
                 {"🛒 Продукти": [(1, "A <B>", 50), (2, "A <B>", 0)]})
    text = comparisons.comparison_text((2025, 11), (2025, 10), current, old)
    assert "Учасник 1 — A &lt;B&gt;" in text
    assert "Учасник 2 — A &lt;B&gt;" in text
    assert "│ Учасник 1 │    0,50 │    1,00 │" in text
    assert "│ Учасник 2 │    0,00 │    2,00 │" in text
    assert "<pre>┌" in text and "┘</pre>" in text
    table = re.search(r"<pre>(.*?)</pre>", text, re.S)[1]
    assert len({len(line) for line in table.splitlines()}) == 1


def test_category_pagination_fits_long_names_and_reaches_every_category():
    categories = [(f"Категорія {index}", 100000000) for index in range(14)]
    breakdown = {name: [(1, "👩" * 120, total), (2, "👨" * 120, 0)]
                 for name, total in categories}
    report = Report(1400000000, 14, categories, [], breakdown)
    seen = []
    for page in range(5):
        names, actual_page, pages = comparisons.category_page(report, report, page)
        seen.extend(names)
        assert actual_page == page and pages == 5
        text = comparisons.comparison_text((2025, 11), (2025, 10), report, report, page)
        visible = unescape(re.sub(r"<[^>]+>", "", text))
        assert len(visible.encode("utf-16-le")) // 2 < 4096
        keys = str(comparisons.comparison_keyboard((2025, 11), (2025, 10), page, pages))
        if page < 4:
            assert f"compare:2025-11:2025-10:{page + 1}" in keys
    assert len(set(seen)) == 14
    assert comparisons.category_page(report, report, 999)[1] == 4
