from __future__ import annotations

import re
import time

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from .config import Settings
from .engine import Engine

HELP = (
    "Я Дачный дух — бот за новогодний движ 🎄\n"
    "Зови через @ или ответом. Контекст чата передаю в OpenAI.\n"
    "/pause · /resume · /status · /id"
)


def allowed(message: Message, settings: Settings) -> bool:
    return (
        message.chat.id == settings.chat_id
        and message.from_user is not None
        and not message.from_user.is_bot
        and (settings.thread_id is None or message.message_thread_id == settings.thread_id)
    )


def addressed(message: Message, bot_id: int, username: str) -> bool:
    reply = message.reply_to_message
    if reply and reply.from_user and reply.from_user.id == bot_id:
        return True
    text = message.text or message.caption or ""
    return bool(username and re.search(r"(?<!\w)@" + re.escape(username) + r"(?!\w)", text, re.I))


def make_router(settings: Settings, engine: Engine, bot_id: int, username: str) -> Router:
    router = Router(name="new_year_companion")
    router.message.filter(lambda message: allowed(message, settings))

    @router.message(Command("start", "help"))
    async def help_command(message: Message):
        await message.answer(HELP.replace("Дачный дух", settings.name))

    @router.message(Command("id"))
    async def ids(message: Message):
        await message.answer(f"GROUP_CHAT_ID={message.chat.id}\nADMIN_USER_IDS={message.from_user.id}\n"
                             f"MESSAGE_THREAD_ID={message.message_thread_id or ''}")

    @router.message(Command("pause", "resume"))
    async def change_mode(message: Message):
        if message.from_user.id not in settings.admins:
            await message.answer("Переключать режим может администратор бота.")
            return
        paused = message.text.split()[0].split("@")[0] == "/pause"
        await engine.pause(paused)
        await message.answer("Ушёл в тихий режим. Вернуть меня: /resume." if paused
                             else "Снова в новогоднем штабе 🎄")

    @router.message(Command("status"))
    async def status(message: Message):
        now = time.time()
        daily, hourly, calls = await engine.store.counts(now, engine.local(now).date().isoformat())
        paused = await engine.store.get("paused", "0") == "1"
        await message.answer(
            f"{'На паузе' if paused else 'В штабе 🎄'} · {daily}/{settings.daily_limit} за день · "
            f"{hourly}/{settings.hourly_limit} за час\n"
            f"ИИ: {calls}/{settings.ai_daily_limit} · "
            f"Тишина: {settings.quiet_start:02}–{settings.quiet_end:02} ({settings.timezone})"
        )

    @router.message()
    async def conversation(message: Message):
        text = message.text or message.caption
        if not text or text.startswith("/"):
            return
        now = time.time()
        await engine.receive(
            message_id=message.message_id, author=message.from_user.full_name,
            text=text, timestamp=message.date.timestamp(), now=now,
            direct=addressed(message, bot_id, username),
        )

    return router
