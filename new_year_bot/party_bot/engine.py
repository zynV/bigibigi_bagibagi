from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import LinkPreviewOptions, ReplyParameters

from .config import MAX_MESSAGE_LENGTH, Settings
from .store import Store
from .tickets import render_ticket

logger = logging.getLogger(__name__)


class Engine:
    def __init__(self, settings: Settings, store: Store, brain, bot):
        self.settings, self.store, self.brain, self.bot = settings, store, brain, bot
        self.zone = ZoneInfo(settings.timezone)
        self.lock = asyncio.Lock()
        self.pending_due: float | None = None
        self.pending_started: float | None = None
        self.pending_direct = False
        self.pending_reply: int | None = None

    def local(self, now: float) -> datetime:
        return datetime.fromtimestamp(now, self.zone)

    def quiet(self, now: float) -> bool:
        hour = self.local(now).hour
        start, end = self.settings.quiet_start, self.settings.quiet_end
        if start == end:
            return False
        return start <= hour < end if start < end else hour >= start or hour < end

    async def initialize(self, now: float) -> None:
        if await self.store.get("next_check") is None:
            await self.store.set("next_check", str(now + random.randint(
                self.settings.check_min, self.settings.check_max) * 60))

    def clear_pending(self) -> None:
        self.pending_due = self.pending_started = self.pending_reply = None
        self.pending_direct = False

    async def pause(self, value: bool) -> None:
        # This can run while an API call is pending. act() rechecks before sending.
        await self.store.set("paused", "1" if value else "0")
        self.clear_pending()

    async def receive(self, message_id: int, author: str, text: str, timestamp: float,
                      now: float, direct: bool) -> None:
        if not await self.store.record(message_id, "user", author, text, timestamp):
            return
        if now - timestamp > 300 or await self.store.get("paused", "0") == "1":
            return
        if self.pending_started is None:
            self.pending_started = now
        # Coalesce a burst of messages, but do not postpone forever in a busy chat.
        self.pending_due = min(now + self.settings.debounce, self.pending_started + 30)
        if direct or not self.pending_direct:
            self.pending_reply = message_id
        self.pending_direct = self.pending_direct or direct

    async def tick(self, now: float) -> None:
        if await self.store.get("paused", "0") == "1":
            self.clear_pending()
            return
        if self.pending_due is not None:
            # Never initiate a separate message while a conversational reply is queued.
            if self.pending_due > now:
                return
            trigger = "direct" if self.pending_direct else "conversation"
            cooldown = self.settings.reply_cooldown if self.pending_direct else self.settings.chat_cooldown
            last = float(await self.store.get("last_attempt", "0"))
            if now < last + cooldown:
                self.pending_due = last + cooldown
                return
            reply_id = self.pending_reply
            self.clear_pending()
            await self.act(trigger, now, reply_id)
            return
        due = float(await self.store.get("next_check", str(now)))
        if now >= due:
            # Persist the next timer before evaluating, including when gates reject it.
            await self.store.set("next_check", str(now + random.randint(
                self.settings.check_min, self.settings.check_max) * 60))
            await self.act("proactive", now)

    async def act(self, trigger: str, now: float, reply_id: int | None = None) -> bool:
        async with self.lock:
            if await self.store.get("paused", "0") == "1":
                return False
            if now < float(await self.store.get("retry_after", "0")):
                return False
            if trigger != "direct" and self.quiet(now):
                return False
            cooldown = self.settings.reply_cooldown if trigger == "direct" else self.settings.chat_cooldown
            if now < float(await self.store.get("last_attempt", "0")) + cooldown:
                return False
            day = self.local(now).date().isoformat()
            daily, hourly, calls = await self.store.counts(now, day)
            if (daily >= self.settings.daily_limit or hourly >= self.settings.hourly_limit
                    or calls >= self.settings.ai_daily_limit):
                return False
            human = await self.store.latest_human()
            if human is None:
                return False
            if trigger == "proactive":
                if now - human["timestamp"] < self.settings.idle_minutes * 60:
                    return False
                if await self.store.get("proactive_for") == str(human["message_id"]):
                    return False
                last_sent = float(await self.store.get("last_sent", "0"))
                if now - last_sent < self.settings.check_min * 60:
                    return False
            history = await self.store.history(self.settings.history_limit)
            # Count failures and silent decisions too, so API cost is bounded.
            await self.store.attempt(now, day)
            try:
                decision = await self.brain.decide(trigger, history, self.local(now).isoformat(), reply_id)
                delay = min(self.settings.check_max, max(self.settings.check_min, decision.next_check_minutes))
                await self.store.set("next_check", str(now + delay * 60))
                if not decision.send:
                    return False
                if decision.ticket is not None:
                    # Cards are a response to a person, never an unsolicited task assignment.
                    if trigger != "direct":
                        return False
                    text, outgoing = render_ticket(decision.ticket, reply_id or human["message_id"])
                    parse_mode = "HTML"
                else:
                    text = " ".join(decision.message.split())[:MAX_MESSAGE_LENGTH].rstrip()
                    outgoing, parse_mode = text, None
                if not text:
                    return False
                if any(row["role"] == "assistant" and row["text"].strip() == text for row in history):
                    return False
                if await self.store.get("paused", "0") == "1":
                    return False
                result = await self.bot.send_message(
                    chat_id=self.settings.chat_id, text=outgoing, parse_mode=parse_mode,
                    message_thread_id=self.settings.thread_id,
                    reply_parameters=ReplyParameters(message_id=reply_id, allow_sending_without_reply=True)
                    if reply_id is not None else None,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
            except TelegramRetryAfter as exc:
                await self.store.set("retry_after", str(now + max(300, exc.retry_after)))
                logger.warning("Telegram rate limit; waiting before next attempt")
                return False
            except Exception as exc:
                # Do not log request bodies, chat text, URLs containing bot tokens or keys.
                await self.store.set("retry_after", str(now + 300))
                logger.warning("Companion attempt failed (%s); retry backoff enabled", type(exc).__name__)
                return False
            await self.store.delivered(result.message_id, self.settings.name, text, now, day)
            if trigger == "proactive":
                await self.store.set("proactive_for", str(human["message_id"]))
            return True
