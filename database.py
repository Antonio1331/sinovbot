from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from config import config
from models import Base, BotSetting

connect_args = {"statement_cache_size": 0} if "postgresql" in config.db_url else {}
engine = create_async_engine(config.db_url, echo=False, connect_args=connect_args)
async_session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

DEFAULT_SETTINGS = {
    "sub_check_enabled": "1",
    "santa_price_stars": "10",
    "unlock_price_stars": "15",
    "total_stars_earned": "0",
}


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        for key, default_val in DEFAULT_SETTINGS.items():
            exists = await session.get(BotSetting, key)
            if not exists:
                session.add(BotSetting(key=key, value=default_val))
        await session.commit()


async def get_setting(session: AsyncSession, key: str) -> str:
    row = await session.get(BotSetting, key)
    return row.value if row else DEFAULT_SETTINGS.get(key, "")


async def set_setting(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(BotSetting, key)
    if row:
        row.value = value
    else:
        session.add(BotSetting(key=key, value=value))
    await session.commit()