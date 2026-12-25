from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

from app.config import settings


class Base(DeclarativeBase):
    # Barqaror cheklov nomlari - Alembic migratsiyalari uchun
    metadata = MetaData(naming_convention={
        "ix": "ix_%(column_0_label)s", "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s", "pk": "pk_%(table_name)s",
    })


_kw = {} if settings().db_pool else {"poolclass": __import__("sqlalchemy.pool", fromlist=["NullPool"]).NullPool}
_engine = create_async_engine(settings().database_url, future=True, pool_pre_ping=True, **_kw)
SessionLocal = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)


async def init_db() -> None:
    """PostgreSQL: Alembic migratsiyalari (versiyalangan). SQLite (sinov, namoyish): jadvallarni yaratish."""
    import app.all_models  # noqa: F401  (barcha jadvallarni ro'yxatdan o'tkazadi)

    if settings().database_url.startswith("postgresql"):
        import asyncio
        await asyncio.to_thread(_alembic_upgrade)
        return
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def _alembic_upgrade() -> None:
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


@asynccontextmanager
async def session():
    async with SessionLocal() as s:
        try:
            yield s
            await s.commit()
        except Exception:
            await s.rollback()
            raise


def now() -> datetime:
    """Toshkent vaqti (bazada tz'siz saqlanadi)."""
    return datetime.now(ZoneInfo(settings().timezone)).replace(tzinfo=None)
