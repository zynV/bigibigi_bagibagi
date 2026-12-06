from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage

from ..party_bot.brain import Decision
from ..party_bot.config import Settings
from ..party_bot.engine import Engine
from ..party_bot.store import Store
from ..party_bot.tickets import FakeTicket


def moment(hour=14, minute=0, day=6):
    return datetime(2026, 12, day, hour, minute, tzinfo=ZoneInfo("Europe/Warsaw")).timestamp()


@pytest_asyncio.fixture
async def setup(tmp_path):
    settings = Settings("123:fake", "fake", -100123, frozenset({1}), tmp_path / "party.sqlite3")
    store = Store(settings.database)
    await store.open(settings.chat_id)
    brain = SimpleNamespace(decide=AsyncMock(return_value=Decision(
        send=True, message="Команда, держимся 🎄", next_check_minutes=60)))
    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=1000)))
    engine = Engine(settings, store, brain, bot)
    await engine.initialize(moment())
    yield engine, store, brain, bot
    await store.close()


async def human(engine, message_id=1, now=None, direct=False):
    now = moment() if now is None else now
    await engine.receive(message_id, "Анна", "Есть дом с камином", now, now, direct)


@pytest.mark.parametrize("hour, expected", [(0, True), (9, True), (10, False),
                                            (22, False), (23, True)])
@pytest.mark.asyncio
async def test_quiet_hours_cross_midnight(setup, hour, expected):
    engine, *_ = setup
    assert engine.quiet(moment(hour)) is expected
    engine.settings = replace(engine.settings, quiet_start=10, quiet_end=13)
    assert engine.quiet(moment(11))
    assert not engine.quiet(moment(14))
    engine.settings = replace(engine.settings, quiet_start=0, quiet_end=0)
    assert not engine.quiet(moment(hour))


@pytest.mark.asyncio
async def test_burst_is_one_decision_and_preserves_direct_reply(setup):
    engine, store, brain, bot = setup
    await human(engine, 1, moment(), True)
    await human(engine, 2, moment() + 2)
    await engine.tick(moment() + 9)
    brain.decide.assert_not_awaited()
    await engine.tick(moment() + 10)
    brain.decide.assert_awaited_once()
    assert brain.decide.await_args.args[0] == "direct"
    assert len(brain.decide.await_args.args[1]) == 2
    assert bot.send_message.await_args.kwargs["reply_parameters"].message_id == 1
    assert await store.counts(moment() + 10, "2026-12-06") == (1, 1, 1)


@pytest.mark.asyncio
async def test_model_can_choose_silence_and_limit_still_counts(setup):
    engine, store, brain, bot = setup
    brain.decide.return_value = Decision(send=False, message="", next_check_minutes=30)
    await human(engine)
    await engine.tick(moment() + 8)
    bot.send_message.assert_not_awaited()
    assert await store.counts(moment() + 8, "2026-12-06") == (0, 0, 1)
    assert float(await store.get("next_check")) == moment() + 8 + 45 * 60


@pytest.mark.asyncio
async def test_replayed_messages_do_not_cause_replies(setup):
    engine, _, brain, _ = setup
    await engine.receive(1, "Анна", "Старое", moment() - 600, moment(), True)
    assert engine.pending_due is None
    await human(engine, 2)
    await engine.tick(moment() + 8)
    await human(engine, 2, moment() + 900)
    assert engine.pending_due is None
    assert brain.decide.await_count == 1


@pytest.mark.asyncio
async def test_proactive_waits_for_people_then_only_nudges_once(setup):
    engine, store, brain, bot = setup
    assert not await engine.act("proactive", moment())
    await human(engine)
    engine.clear_pending()
    assert not await engine.act("proactive", moment() + 89 * 60)
    await store.set("next_check", str(moment() + 90 * 60))
    await engine.tick(moment() + 90 * 60)
    assert brain.decide.await_args.args[0] == "proactive"
    assert bot.send_message.await_args.kwargs["reply_parameters"] is None
    assert not await engine.act("proactive", moment() + 180 * 60)
    assert bot.send_message.await_count == 1
    await human(engine, 3, moment() + 181 * 60)
    engine.clear_pending()
    brain.decide.return_value = Decision(send=True, message="Другой повод улыбнуться", next_check_minutes=90)
    assert await engine.act("proactive", moment() + 271 * 60)


@pytest.mark.asyncio
async def test_night_blocks_ordinary_chat_but_allows_direct_reply(setup):
    engine, _, brain, bot = setup
    await human(engine, now=moment(23))
    assert not await engine.act("conversation", moment(23) + 10, 1)
    brain.decide.assert_not_awaited()
    assert await engine.act("direct", moment(23) + 10, 1)
    bot.send_message.assert_awaited_once()


@pytest.mark.parametrize("gate", ["day", "hour", "api"])
@pytest.mark.asyncio
async def test_budgets_survive_restart_and_block_before_api(setup, gate):
    engine, store, brain, bot = setup
    await human(engine)
    now = moment()
    settings = replace(engine.settings, daily_limit=1 if gate == "day" else 12,
                       hourly_limit=1 if gate == "hour" else 4, ai_daily_limit=1 if gate == "api" else 60)
    assert await engine.act("direct", now + 8, 1)
    await store.close()
    await store.open(settings.chat_id)
    restarted = Engine(settings, store, brain, bot)
    assert not await restarted.act("direct", now + 30, 1)
    assert brain.decide.await_count == 1
    # The daily/API budget resets at local midnight; hourly budget rolls over in UTC seconds.
    assert await store.counts(moment(0, day=7), "2026-12-07") == (0, 0, 0)


@pytest.mark.asyncio
async def test_pause_survives_restart_and_can_interrupt_generation(setup):
    engine, store, brain, bot = setup
    await human(engine)

    async def pause_during_call(*args):
        await engine.pause(True)
        return Decision(send=True, message="Не должно уйти", next_check_minutes=90)

    brain.decide.side_effect = pause_during_call
    assert not await engine.act("direct", moment() + 8, 1)
    bot.send_message.assert_not_awaited()
    await store.close()
    await store.open(engine.settings.chat_id)
    assert await store.get("paused") == "1"
    await engine.tick(moment() + 100)
    assert brain.decide.await_count == 1


@pytest.mark.parametrize("telegram_failure", [False, True])
@pytest.mark.asyncio
async def test_failed_calls_back_off_without_claiming_delivery(setup, telegram_failure):
    engine, store, brain, bot = setup
    await human(engine)
    if telegram_failure:
        bot.send_message.side_effect = TelegramRetryAfter(
            method=SendMessage(chat_id=-100123, text="test"), message="wait", retry_after=600)
    else:
        brain.decide.side_effect = RuntimeError("network unavailable")
    assert not await engine.act("direct", moment() + 8, 1)
    assert await store.counts(moment() + 8, "2026-12-06") == (0, 0, 1)
    assert not await engine.act("direct", moment() + 30, 1)
    assert brain.decide.await_count == 1
    assert float(await store.get("retry_after")) >= moment() + 308


@pytest.mark.asyncio
async def test_duplicate_generated_text_is_not_sent_twice(setup):
    engine, store, _, bot = setup
    await human(engine)
    assert await engine.act("direct", moment() + 8, 1)
    assert not await engine.act("direct", moment() + 30, 1)
    assert bot.send_message.await_count == 1
    assert await store.counts(moment() + 30, "2026-12-06") == (1, 1, 2)


@pytest.mark.parametrize("activity", ["history", "attempts", "deliveries"])
@pytest.mark.asyncio
async def test_populated_database_stays_bound_to_original_chat(setup, activity):
    engine, store, *_ = setup
    if activity == "history":
        await human(engine)
    elif activity == "attempts":
        await store.attempt(moment(), "2026-12-06")
    else:
        await store.delivered(1000, "Дух", "Уютный штаб", moment(), "2026-12-06")
        # Quotas alone must protect a database even if the message history was cleared.
        await store.db.execute("DELETE FROM messages")
        await store.db.commit()
    await store.close()
    with pytest.raises(ValueError, match="другому чату"):
        await store.open(-999)
    assert await store.get("scope") == f"{engine.settings.chat_id}:None"


@pytest.mark.asyncio
async def test_empty_database_allows_correcting_chat_id_and_resets_old_state(setup):
    _, store, *_ = setup
    await store.set("paused", "1")
    await store.close()
    await store.open(-1005934714472, 10)
    assert await store.get("scope") == "-1005934714472:10"
    assert await store.get("paused") is None
    assert await store.get("next_check") is None
    assert await store.history(30) == []
    assert await store.counts(moment(), "2026-12-06") == (0, 0, 0)


@pytest.mark.asyncio
async def test_requested_ticket_reaches_telegram_as_compact_html_and_plain_history(setup):
    engine, store, brain, bot = setup
    await human(engine, message_id=42, direct=True)
    brain.decide.return_value = Decision(send=True, message="", next_check_minutes=90, ticket=FakeTicket(
        summary="Поиск дома <для всех>", priority="High", status="To Do", assignee="Весь штаб",
        sprint="Операция Оливье\nи мандарины", story_points=5,
        done_when="Дом выбран & все в тапках"))
    await engine.tick(moment() + 8)
    request = bot.send_message.await_args.kwargs
    assert request["parse_mode"] == "HTML"
    assert "<code>NY-042</code>" in request["text"]
    assert "<b>Поиск дома &lt;для всех&gt;</b>" in request["text"]
    assert "High · To Do" in request["text"]
    assert "Операция Оливье и мандарины" in request["text"]
    assert "&amp;" in request["text"]
    assert len(request["text"].splitlines()) == 6
    assert request["reply_parameters"].message_id == 42
    saved = (await store.history(30))[-1]["text"]
    assert "🎭 Фейк-тикет · NY-042" in saved
    assert "Поиск дома <для всех>" in saved
    assert "<b>" not in saved
    assert await store.counts(moment() + 8, "2026-12-06") == (1, 1, 1)


@pytest.mark.asyncio
async def test_ticket_is_not_posted_as_an_unsolicited_assignment(setup):
    engine, _, brain, bot = setup
    await human(engine)
    brain.decide.return_value = Decision(send=True, message="", next_check_minutes=90, ticket=FakeTicket(
        summary="Найти дом", priority="High", status="To Do", assignee="Весь штаб",
        sprint="Оливье", story_points=5, done_when="Всем уютно"))
    assert not await engine.act("conversation", moment() + 8, 1)
    bot.send_message.assert_not_awaited()
