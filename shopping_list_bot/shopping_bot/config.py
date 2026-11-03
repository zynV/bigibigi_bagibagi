from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    token: str
    chat_id: int
    users: frozenset[int]
    database: Path
    title: str = "Список покупок"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        token = os.getenv("BOT_TOKEN", "").strip()
        if ":" not in token or "REPLACE" in token:
            raise ValueError("Set a NEW shopping bot BOT_TOKEN in .env")
        try:
            chat_id = int(os.environ["GROUP_CHAT_ID"])
            ids = [int(value.strip()) for value in os.environ["ALLOWED_USER_IDS"].split(",")]
        except (KeyError, ValueError) as exc:
            raise ValueError("Set numeric GROUP_CHAT_ID and ALLOWED_USER_IDS") from exc
        if chat_id >= 0 or len(ids) != 2 or len(set(ids)) != 2 or any(value <= 0 for value in ids):
            raise ValueError("Use a negative group ID and exactly two distinct positive user IDs")
        title = os.getenv("LIST_TITLE", "Список покупок").strip()
        return cls(token, chat_id, frozenset(ids),
                   Path(os.getenv("DATABASE_PATH", "data/shopping.sqlite3")).expanduser().resolve(),
                   (title or "Список покупок")[:80])
