import asyncio
import logging
import os
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from config import config
from database import init_db
from handlers.admin import admin_router
from handlers.user import router as user_router
from stickers import load_stickers

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


async def health_check(request: web.Request) -> web.Response:
    return web.Response(text="SINOV 27 is running")


async def start_dummy_server() -> None:
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logging.info(f"HTTP healthcheck server started on port {port}")


async def main() -> None:
    if not config.bot_token:
        raise RuntimeError("BOT_TOKEN не задан в .env")

    await init_db()
    await start_dummy_server()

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