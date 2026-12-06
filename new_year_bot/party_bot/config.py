from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parents[1]
MAX_MESSAGE_LENGTH = 160


@dataclass(frozen=True)
class Settings:
    token: str
    api_key: str
    chat_id: int
    admins: frozenset[int]
    database: Path
    thread_id: int | None = None
    model: str = "gpt-4.1-mini"
    name: str = "Дачный дух"
    timezone: str = "Europe/Warsaw"
    quiet_start: int = 23
    quiet_end: int = 10
    daily_limit: int = 12
    hourly_limit: int = 4
    ai_daily_limit: int = 60
    reply_cooldown: int = 15
    chat_cooldown: int = 180
    debounce: int = 8
    idle_minutes: int = 90
    check_min: int = 45
    check_max: int = 120
    history_limit: int = 30

    @classmethod
    def from_env(cls) -> "Settings":
        # Do not accidentally pick up the budget bot's .env in the parent folder.
        load_dotenv(PROJECT_DIR / ".env")
        token = os.getenv("BOT_TOKEN", "").strip()
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if ":" not in token or not key or "REPLACE" in token + key:
            raise ValueError("Заполните BOT_TOKEN и OPENAI_API_KEY в new_year_bot/.env")

        def number(name: str, default: int | None = None, minimum: int = 1,
                   maximum: int = 10000) -> int:
            raw = os.getenv(name, str(default) if default is not None else "")
            try:
                result = int(raw)
            except ValueError:
                raise ValueError(f"{name}: требуется целое число") from None
            if not minimum <= result <= maximum:
                raise ValueError(f"{name}: допустимы значения от {minimum} до {maximum}")
            return result

        chat = number("GROUP_CHAT_ID", minimum=-(2**63), maximum=-1)
        try:
            admins = frozenset(int(x.strip()) for x in os.getenv("ADMIN_USER_IDS", "").split(","))
        except ValueError:
            raise ValueError("ADMIN_USER_IDS: укажите числовые ID администраторов через запятую") from None
        if not admins or any(x <= 0 for x in admins):
            raise ValueError("ADMIN_USER_IDS: требуется хотя бы один положительный ID")
        tz = os.getenv("TIMEZONE", "Europe/Warsaw").strip()
        ZoneInfo(tz)
        low = number("CHECK_MIN_MINUTES", 45)
        high = number("CHECK_MAX_MINUTES", 120)
        if high < low:
            raise ValueError("CHECK_MAX_MINUTES должен быть не меньше CHECK_MIN_MINUTES")
        database = Path(os.getenv("DATABASE_PATH", "data/new_year.sqlite3")).expanduser()
        return cls(
            token=token, api_key=key, chat_id=chat, admins=admins,
            database=(PROJECT_DIR / database).resolve(),
            thread_id=number("MESSAGE_THREAD_ID") if os.getenv("MESSAGE_THREAD_ID", "").strip() else None,
            model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip() or "gpt-4.1-mini",
            name=(os.getenv("BOT_NAME", "Дачный дух").strip() or "Дачный дух")[:80],
            timezone=tz, quiet_start=number("QUIET_START_HOUR", 23, 0, 23),
            quiet_end=number("QUIET_END_HOUR", 10, 0, 23),
            daily_limit=number("MAX_MESSAGES_PER_DAY", 12),
            hourly_limit=number("MAX_MESSAGES_PER_HOUR", 4),
            ai_daily_limit=number("MAX_AI_CALLS_PER_DAY", 60),
            reply_cooldown=number("REPLY_COOLDOWN_SECONDS", 15),
            chat_cooldown=number("CHAT_COOLDOWN_SECONDS", 180),
            debounce=number("DEBOUNCE_SECONDS", 8, 1, 30),
            idle_minutes=number("IDLE_MINUTES", 90), check_min=low, check_max=high,
            history_limit=number("HISTORY_LIMIT", 30, 5, 80),
        )
