from __future__ import annotations

import asyncio
from pathlib import Path

import aiosqlite


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.db: aiosqlite.Connection | None = None
        self.lock = asyncio.Lock()

    async def open(self, chat_id: int, thread_id: int | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS messages (
                message_id INTEGER PRIMARY KEY, role TEXT NOT NULL,
                author TEXT NOT NULL, text TEXT NOT NULL, timestamp REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS deliveries (timestamp REAL NOT NULL, day TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS attempts (timestamp REAL NOT NULL, day TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS deliveries_time ON deliveries(timestamp);
            CREATE INDEX IF NOT EXISTS deliveries_day ON deliveries(day);
            CREATE INDEX IF NOT EXISTS attempts_day ON attempts(day);
        """)
        scope = f"{chat_id}:{thread_id}"
        # A mistyped group ID must be fixable before any conversation is recorded.
        # Check and rebind atomically, retaining isolation once data or quotas exist.
        await self.db.execute("BEGIN IMMEDIATE")
        try:
            previous = await self.get("scope")
            if previous is not None and previous != scope:
                async with self.db.execute("""SELECT
                    EXISTS(SELECT 1 FROM messages) OR
                    EXISTS(SELECT 1 FROM deliveries) OR
                    EXISTS(SELECT 1 FROM attempts)""") as cursor:
                    has_activity = (await cursor.fetchone())[0]
                if has_activity:
                    raise ValueError("Эта база принадлежит другому чату/теме. Укажите новый DATABASE_PATH.")
                await self.db.execute("DELETE FROM state")
            await self.set("scope", scope)
        except BaseException:
            await self.db.rollback()
            raise

    async def close(self) -> None:
        if self.db is not None:
            await self.db.close()
            self.db = None

    async def get(self, key: str, default: str | None = None) -> str | None:
        async with self.lock:
            async with self.db.execute("SELECT value FROM state WHERE key = ?", (key,)) as cursor:
                row = await cursor.fetchone()
            return row[0] if row else default

    async def set(self, key: str, value: str) -> None:
        async with self.lock:
            await self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, value))
            await self.db.commit()

    async def record(self, message_id: int, role: str, author: str, text: str,
                     timestamp: float) -> bool:
        async with self.lock:
            cursor = await self.db.execute(
                "INSERT OR IGNORE INTO messages VALUES (?, ?, ?, ?, ?)",
                (message_id, role, author[:80], text[:1000], timestamp),
            )
            inserted = cursor.rowcount == 1
            await cursor.close()
            await self.db.execute("""DELETE FROM messages WHERE message_id NOT IN
                (SELECT message_id FROM messages ORDER BY timestamp DESC, message_id DESC LIMIT 200)""")
            await self.db.commit()
            return inserted

    async def history(self, limit: int) -> list[dict]:
        async with self.lock:
            async with self.db.execute(
                "SELECT * FROM messages ORDER BY timestamp DESC, message_id DESC LIMIT ?", (limit,)
            ) as cursor:
                return [dict(row) for row in reversed(await cursor.fetchall())]

    async def latest_human(self) -> dict | None:
        async with self.lock:
            async with self.db.execute(
                "SELECT * FROM messages WHERE role = 'user' ORDER BY timestamp DESC, message_id DESC LIMIT 1"
            ) as cursor:
                row = await cursor.fetchone()
            return dict(row) if row else None

    async def counts(self, now: float, day: str) -> tuple[int, int, int]:
        async with self.lock:
            async with self.db.execute("""SELECT
                (SELECT COUNT(*) FROM deliveries WHERE day = ?),
                (SELECT COUNT(*) FROM deliveries WHERE timestamp > ?),
                (SELECT COUNT(*) FROM attempts WHERE day = ?)""", (day, now - 3600, day)) as cursor:
                row = await cursor.fetchone()
            return tuple(row)

    async def attempt(self, now: float, day: str) -> None:
        async with self.lock:
            await self.db.execute("INSERT INTO attempts VALUES (?, ?)", (now, day))
            await self.db.execute("INSERT OR REPLACE INTO state VALUES ('last_attempt', ?)", (str(now),))
            await self.db.execute("DELETE FROM attempts WHERE timestamp < ?", (now - 7 * 86400,))
            await self.db.commit()

    async def delivered(self, message_id: int, author: str, text: str,
                        now: float, day: str) -> None:
        async with self.lock:
            await self.db.execute("INSERT INTO deliveries VALUES (?, ?)", (now, day))
            await self.db.execute(
                "INSERT OR IGNORE INTO messages VALUES (?, 'assistant', ?, ?, ?)",
                (message_id, author[:80], text[:1000], now),
            )
            await self.db.execute("INSERT OR REPLACE INTO state VALUES ('last_sent', ?)", (str(now),))
            await self.db.execute("DELETE FROM deliveries WHERE timestamp < ?", (now - 7 * 86400,))
            await self.db.commit()
