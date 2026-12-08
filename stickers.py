import logging
from aiogram import Bot
from config import config

logger = logging.getLogger(__name__)

FALLBACK_PACKS = [
    config.sticker_pack,
    "UtyaNewYear",
    "FestiveNewYear",
    "MerryChristmas",
    "Snowman",
    "ChristmasTree",
]

STICKER_CACHE: list[str] = []


async def load_stickers(bot: Bot) -> None:
    global STICKER_CACHE
    for pack_name in FALLBACK_PACKS:
        if not pack_name:
            continue
        try:
            sticker_set = await bot.get_sticker_set(pack_name)
            if sticker_set and sticker_set.stickers:
                STICKER_CACHE = [s.file_id for s in sticker_set.stickers[:10]]
                logger.info(f"Loaded {len(STICKER_CACHE)} stickers from '{pack_name}'")
                return
        except Exception:
            continue
    logger.warning("No sticker pack loaded; bot will run without stickers.")


async def send_ny_sticker(bot: Bot, chat_id: int, index: int = 0) -> None:
    if not STICKER_CACHE:
        return
    try:
        file_id = STICKER_CACHE[index % len(STICKER_CACHE)]
        await bot.send_sticker(chat_id=chat_id, sticker=file_id)
    except Exception:
        pass