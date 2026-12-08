import asyncio
import logging
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from config import config
from database import init_db
from handlers.admin import admin_router
from handlers.user import router as user_router
from stickers import load_stickers

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


async def main() -> None:
    if not config.bot_token:
        raise RuntimeError("BOT_TOKEN не задан в .env")

    await init_db()
    bot = Bot(token=config.bot_token)
    await load_stickers(bot)

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(admin_router)
    dp.include_router(user_router)

    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Бот SINOV 27 // ПРОВЕРКА запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())