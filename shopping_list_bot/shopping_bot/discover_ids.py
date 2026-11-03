"""Stop the regular shopping bot before using this helper."""
import asyncio
import os

from aiogram import Bot
from dotenv import load_dotenv


async def main():
    load_dotenv()
    bot = Bot(os.environ["BOT_TOKEN"])
    offset = None
    try:
        await bot.delete_webhook(drop_pending_updates=False)
        print("Send /id from each account in the shopping group. Ctrl+C to finish.", flush=True)
        while True:
            for update in await bot.get_updates(offset=offset, timeout=25, allowed_updates=["message"]):
                offset = update.update_id + 1
                message = update.message
                if message and message.text and message.text.split()[0].split("@")[0] == "/id":
                    print(f"GROUP_CHAT_ID={message.chat.id} USER_ID={message.from_user.id}", flush=True)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
