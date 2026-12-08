import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    bot_token: str
    admin_ids: list[int]
    db_url: str
    sticker_pack: str


def load_config() -> Config:
    raw_admins = os.getenv("ADMIN_IDS", "")
    admin_ids = [int(x.strip()) for x in raw_admins.split(",") if x.strip().isdigit()]
    return Config(
        bot_token=os.getenv("BOT_TOKEN", ""),
        admin_ids=admin_ids,
        db_url=os.getenv("DB_URL", "sqlite+aiosqlite:///sinov27.db"),
        sticker_pack=os.getenv("STICKER_PACK", "UtyaNewYear"),
    )


config = load_config()