import asyncio

import pytest
import pytest_asyncio

from ..shopping_bot.products import parse_products
from ..shopping_bot.service import ShoppingService

CHAT = -1001234567890


@pytest_asyncio.fixture
async def service(tmp_path):
    instance = ShoppingService(tmp_path / "shopping.sqlite3", CHAT)
    await instance.initialize()
    return instance


@pytest.mark.asyncio
async def test_duplicates_merge_and_replayed_add_is_idempotent(service):
    values = parse_products("Молоко — 1 л\nмолоко — 0,5 л\nМолоко — 1 шт")
    assert await service.add(values, "A", "request")
    assert not await service.add(values, "A", "request")
    items = await service.items()
    assert [(item.quantity, item.unit) for item in items] == [("1.5", "л"), ("1", "шт")]


@pytest.mark.asyncio
async def test_batch_rolls_back_if_a_merged_quantity_is_invalid(service):
    await service.add(parse_products("Молоко — 9999 л"), "A", "initial")
    with pytest.raises(ValueError):
        await service.add(parse_products("Хліб\nМолоко — 1 л"), "B", "batch")
    assert [(item.name, item.quantity) for item in await service.items()] == [("Молоко", "9999")]
    assert await service.add(parse_products("Хліб"), "B", "batch")


@pytest.mark.asyncio
async def test_concurrent_adds_do_not_lose_quantities(service):
    await asyncio.gather(*[
        service.add(parse_products("Молоко — 1 л"), f"User {index}", f"r{index}")
        for index in range(5)
    ])
    items = await service.items()
    assert len(items) == 1 and items[0].quantity == "5"


@pytest.mark.asyncio
async def test_old_buttons_cannot_toggle_or_overwrite_a_changed_item(service):
    await service.add(parse_products("Молоко"), "A", "initial")
    item = (await service.items())[0]
    assert await service.set_bought(item.id, item.version, True, "A")
    assert not await service.set_bought(item.id, item.version, True, "B")
    assert not await service.edit(item.id, item.version, parse_products("Хліб")[0])
    current = await service.get_item(item.id)
    assert current.status == "bought" and current.bought_by == "A"
    assert await service.set_bought(current.id, current.version, False, "B")
    assert (await service.get_item(item.id)).status == "pending"


@pytest.mark.asyncio
async def test_restoring_and_renaming_products_merge_pending_positions(service):
    await service.add(parse_products("Молоко — 1 л"), "A", "one")
    old = (await service.items())[0]
    await service.set_bought(old.id, old.version, True, "A")
    bought = await service.get_item(old.id)
    await service.add(parse_products("молоко — 2 л\nСік — 1 л"), "B", "two")
    assert await service.set_bought(bought.id, bought.version, False, "B")
    pending = await service.items()
    milk = next(item for item in pending if item.name.lower() == "молоко")
    juice = next(item for item in pending if item.name == "Сік")
    assert milk.quantity == "3"
    assert await service.edit(juice.id, juice.version, parse_products("молоко — 0,5 л")[0])
    remaining = await service.items()
    assert len(remaining) == 1 and remaining[0].quantity == "3.5"


@pytest.mark.asyncio
async def test_only_one_concurrent_edit_can_use_the_same_version(service):
    await service.add(parse_products("Молоко"), "A", "one")
    item = (await service.items())[0]
    results = await asyncio.gather(
        service.edit(item.id, item.version, parse_products("Молоко — 2 шт")[0]),
        service.edit(item.id, item.version, parse_products("Молоко — 3 шт")[0]),
    )
    assert sorted(results) == [False, True]
    assert (await service.get_item(item.id)).quantity in {"2", "3"}


@pytest.mark.asyncio
async def test_finish_archives_only_bought_and_cannot_repeat_for_new_items(service):
    await service.add(parse_products("Молоко\nХліб"), "A", "one")
    milk, bread = await service.items()
    await service.set_bought(milk.id, milk.version, True, "A")
    trip_id, created = await service.finish("A", "finish-one")
    assert trip_id and created
    assert [item.name for item in await service.items()] == ["Хліб"]
    assert [item.name for item in await service.trip_items(trip_id)] == ["Молоко"]
    assert not await service.delete(milk.id, milk.version)
    await service.set_bought(bread.id, bread.version, True, "B")
    assert await service.finish("A", "finish-one") == (trip_id, False)
    assert (await service.items())[0].status == "bought"
    assert len(await service.trips()) == 1


@pytest.mark.asyncio
async def test_empty_finish_and_restart_preserve_history_and_menu(service):
    assert await service.finish("A", "empty") == (0, True)
    await service.add(parse_products("Хліб"), "A", "one")
    item = (await service.items())[0]
    await service.set_bought(item.id, item.version, True, "A")
    assert await service.finish("A", "empty") == (0, False)
    trip_id, _ = await service.finish("A", "real")
    await service.set_menu_id(123)
    reopened = ShoppingService(service.path, service.chat_id)
    await reopened.initialize()
    assert await reopened.menu_id() == 123
    assert (await reopened.trips())[0].id == trip_id
    assert len(await reopened.trip_items(trip_id)) == 1


@pytest.mark.asyncio
async def test_groups_are_isolated_even_when_request_keys_match(service):
    other = ShoppingService(service.path, -1009876543210)
    await other.initialize()
    await service.add(parse_products("Молоко"), "A", "same")
    await other.add(parse_products("Хліб"), "B", "same")
    item = (await service.items())[0]
    assert await other.get_item(item.id) is None
    assert not await other.delete(item.id, item.version)
    assert not await other.set_bought(item.id, item.version, True, "B")
    assert [value.name for value in await service.items()] == ["Молоко"]
    assert [value.name for value in await other.items()] == ["Хліб"]
