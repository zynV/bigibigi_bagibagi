from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import aiosqlite

from .products import Product, name_key, quantity_text


@dataclass(frozen=True)
class Item:
    id: int
    name: str
    quantity: str
    unit: str
    status: str
    version: int
    added_by: str
    bought_by: str | None
    created_at: str


@dataclass(frozen=True)
class Trip:
    id: int
    completed_at: str
    completed_by: str
    count: int


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class ShoppingService:
    def __init__(self, path: Path, chat_id: int):
        self.path, self.chat_id = path, chat_id

    @asynccontextmanager
    async def connection(self, *, write=False):
        async with aiosqlite.connect(self.path, timeout=30) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA foreign_keys=ON")
            await db.execute("PRAGMA busy_timeout=30000")
            try:
                if write:
                    await db.execute("BEGIN IMMEDIATE")
                yield db
                if write:
                    await db.commit()
            except Exception:
                await db.rollback()
                raise

    async def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self.connection() as db:
            await db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS trips (
                    id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL,
                    completed_at TEXT NOT NULL, completed_by TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL,
                    name TEXT NOT NULL, name_key TEXT NOT NULL,
                    quantity TEXT NOT NULL, unit TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending','bought','archived','deleted')),
                    version INTEGER NOT NULL DEFAULT 1,
                    added_by TEXT NOT NULL, bought_by TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    trip_id INTEGER REFERENCES trips(id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_pending_product
                    ON items(chat_id,name_key,unit) WHERE status='pending';
                CREATE INDEX IF NOT EXISTS ix_items_chat_status ON items(chat_id,status);
                CREATE TABLE IF NOT EXISTS requests (
                    request_id TEXT NOT NULL, chat_id INTEGER NOT NULL,
                    operation TEXT NOT NULL, result INTEGER NOT NULL,
                    PRIMARY KEY(chat_id,request_id)
                );
                CREATE TABLE IF NOT EXISTS menus (
                    chat_id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL
                );
            """)

    async def menu_id(self) -> int | None:
        async with self.connection() as db:
            row = await (await db.execute("SELECT message_id FROM menus WHERE chat_id=?", (self.chat_id,))).fetchone()
            return row[0] if row else None

    async def set_menu_id(self, message_id: int):
        async with self.connection(write=True) as db:
            await db.execute(
                "INSERT INTO menus(chat_id,message_id) VALUES(?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET message_id=excluded.message_id",
                (self.chat_id, message_id),
            )

    @staticmethod
    def item(row) -> Item:
        return Item(row["id"], row["name"], row["quantity"], row["unit"], row["status"],
                    row["version"], row["added_by"], row["bought_by"], row["created_at"])

    async def items(self) -> list[Item]:
        async with self.connection() as db:
            rows = await (await db.execute(
                "SELECT * FROM items WHERE chat_id=? AND status IN ('pending','bought') "
                "ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END,id", (self.chat_id,),
            )).fetchall()
            return [self.item(row) for row in rows]

    async def get_item(self, item_id: int) -> Item | None:
        async with self.connection() as db:
            row = await (await db.execute(
                "SELECT * FROM items WHERE chat_id=? AND id=? AND status IN ('pending','bought')",
                (self.chat_id, item_id),
            )).fetchone()
            return self.item(row) if row else None

    async def add(self, products: list[Product], author: str, request_id: str) -> bool:
        if not products:
            raise ValueError("Список продуктів порожній.")
        async with self.connection(write=True) as db:
            old = await (await db.execute(
                "SELECT 1 FROM requests WHERE request_id=? AND chat_id=?", (request_id, self.chat_id),
            )).fetchone()
            if old:
                return False
            for product in products:
                amount = quantity_text(Decimal(product.quantity))
                row = await (await db.execute(
                    "SELECT * FROM items WHERE chat_id=? AND name_key=? AND unit=? AND status='pending'",
                    (self.chat_id, name_key(product.name), product.unit),
                )).fetchone()
                if row:
                    total = quantity_text(Decimal(row["quantity"]) + Decimal(amount))
                    await db.execute(
                        "UPDATE items SET quantity=?,version=version+1,updated_at=? WHERE id=?",
                        (total, stamp(), row["id"]),
                    )
                else:
                    await db.execute(
                        "INSERT INTO items(chat_id,name,name_key,quantity,unit,status,added_by,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,'pending',?,?,?)",
                        (self.chat_id, product.name, name_key(product.name), amount, product.unit,
                         author[:120], stamp(), stamp()),
                    )
            await db.execute("INSERT INTO requests VALUES(?,?,?,?)",
                             (request_id, self.chat_id, "add", len(products)))
            return True

    async def _current(self, db, item_id, version):
        return await (await db.execute(
            "SELECT * FROM items WHERE chat_id=? AND id=? AND version=? AND status IN ('pending','bought')",
            (self.chat_id, item_id, version),
        )).fetchone()

    async def _merge_pending(self, db, row, product: Product) -> bool:
        other = await (await db.execute(
            "SELECT * FROM items WHERE chat_id=? AND name_key=? AND unit=? AND status='pending' AND id!=?",
            (self.chat_id, name_key(product.name), product.unit, row["id"]),
        )).fetchone()
        if not other:
            return False
        total = quantity_text(Decimal(other["quantity"]) + Decimal(product.quantity))
        await db.execute("UPDATE items SET quantity=?,version=version+1,updated_at=? WHERE id=?",
                         (total, stamp(), other["id"]))
        await db.execute("UPDATE items SET status='deleted',version=version+1,updated_at=? WHERE id=?",
                         (stamp(), row["id"]))
        return True

    async def set_bought(self, item_id: int, version: int, bought: bool, author: str) -> bool:
        async with self.connection(write=True) as db:
            row = await self._current(db, item_id, version)
            if not row or row["status"] != ("pending" if bought else "bought"):
                return False
            product = Product(row["name"], row["quantity"], row["unit"])
            if not bought and await self._merge_pending(db, row, product):
                return True
            await db.execute(
                "UPDATE items SET status=?,bought_by=?,version=version+1,updated_at=? WHERE id=?",
                ("bought" if bought else "pending", author[:120] if bought else None, stamp(), item_id),
            )
            return True

    async def edit(self, item_id: int, version: int, product: Product) -> bool:
        quantity_text(Decimal(product.quantity))
        async with self.connection(write=True) as db:
            row = await self._current(db, item_id, version)
            if not row:
                return False
            if row["status"] == "pending" and await self._merge_pending(db, row, product):
                return True
            await db.execute(
                "UPDATE items SET name=?,name_key=?,quantity=?,unit=?,version=version+1,updated_at=? WHERE id=?",
                (product.name, name_key(product.name), product.quantity, product.unit, stamp(), item_id),
            )
            return True

    async def delete(self, item_id: int, version: int) -> bool:
        async with self.connection(write=True) as db:
            row = await self._current(db, item_id, version)
            if not row:
                return False
            await db.execute("UPDATE items SET status='deleted',version=version+1,updated_at=? WHERE id=?",
                             (stamp(), item_id))
            return True

    async def finish(self, author: str, request_id: str) -> tuple[int, bool]:
        async with self.connection(write=True) as db:
            old = await (await db.execute(
                "SELECT result FROM requests WHERE request_id=? AND chat_id=?", (request_id, self.chat_id),
            )).fetchone()
            if old:
                return old[0], False
            row = await (await db.execute(
                "SELECT COUNT(*) FROM items WHERE chat_id=? AND status='bought'", (self.chat_id,),
            )).fetchone()
            trip_id = 0
            if row[0]:
                cursor = await db.execute(
                    "INSERT INTO trips(chat_id,completed_at,completed_by) VALUES(?,?,?)",
                    (self.chat_id, stamp(), author[:120]),
                )
                trip_id = cursor.lastrowid
                await db.execute(
                    "UPDATE items SET status='archived',trip_id=?,version=version+1,updated_at=? "
                    "WHERE chat_id=? AND status='bought'", (trip_id, stamp(), self.chat_id),
                )
            await db.execute("INSERT INTO requests VALUES(?,?,?,?)", (request_id, self.chat_id, "finish", trip_id))
            return trip_id, True

    async def trips(self) -> list[Trip]:
        async with self.connection() as db:
            rows = await (await db.execute(
                "SELECT t.id,t.completed_at,t.completed_by,COUNT(i.id) AS count "
                "FROM trips t JOIN items i ON i.trip_id=t.id AND i.chat_id=t.chat_id "
                "WHERE t.chat_id=? GROUP BY t.id ORDER BY t.id DESC", (self.chat_id,),
            )).fetchall()
            return [Trip(row["id"], row["completed_at"], row["completed_by"], row["count"]) for row in rows]

    async def trip_items(self, trip_id: int) -> list[Item]:
        async with self.connection() as db:
            rows = await (await db.execute(
                "SELECT * FROM items WHERE chat_id=? AND trip_id=? AND status='archived' ORDER BY id",
                (self.chat_id, trip_id),
            )).fetchall()
            return [self.item(row) for row in rows]
