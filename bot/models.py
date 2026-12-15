"""Модели данных (SQLAlchemy + aiosqlite).

`SubscriptionState` — чистый enum без внешних зависимостей (используется в
monitor.py и handlers.py). SQLAlchemy-модель подписки определена ниже; импорт
sqlalchemy/aiosqlite защищён try/except, чтобы чистые части можно было
тестировать локально без установки зависимостей.
"""

from __future__ import annotations

import enum
from datetime import datetime

# --------------------------------------------------------------------------- #
# Состояния мониторинга подписки (ТЗ v2.1, раздел 4.4)                        #
# --------------------------------------------------------------------------- #


class SubscriptionState(str, enum.Enum):
    """Состояние подписки в цикле мониторинга."""

    SCHEDULE_NOT_YET = "schedule_not_yet"
    TRAIN_NOT_FOUND = "train_not_found"
    NO_SEATS = "no_seats"
    SEATS_AVAILABLE = "seats_available"
    EXPIRED = "expired"


# --------------------------------------------------------------------------- #
# SQLAlchemy-модель (рантайм-зависимость)                                      #
# --------------------------------------------------------------------------- #

try:  # sqlalchemy — рантайм-зависимость; без неё доступен только enum выше.
    from sqlalchemy import DateTime, Integer, String, func
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

    _SQLALCHEMY_AVAILABLE = True
except ImportError:  # pragma: no cover
    _SQLALCHEMY_AVAILABLE = False


if _SQLALCHEMY_AVAILABLE:

    class Base(DeclarativeBase):
        """Общая база моделей."""

    class Subscription(Base):
        """Подписка пользователя на мониторинг конкретного поезда."""

        __tablename__ = "subscriptions"

        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
        user_id: Mapped[int] = mapped_column(Integer, index=True)
        origin_value: Mapped[str] = mapped_column(String(128))
        origin_exp: Mapped[str] = mapped_column(String(32))
        dest_value: Mapped[str] = mapped_column(String(128))
        dest_exp: Mapped[str] = mapped_column(String(32))
        date: Mapped[str] = mapped_column(String(10))  # "YYYY-MM-DD"
        train_number: Mapped[str] = mapped_column(String(32))
        state: Mapped[str] = mapped_column(
            String(32), default=SubscriptionState.SCHEDULE_NOT_YET.value
        )
        last_seats: Mapped[int | None] = mapped_column(Integer, nullable=True)
        last_notified_at: Mapped[datetime | None] = mapped_column(
            DateTime(timezone=True), nullable=True
        )
        created_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), server_default=func.now()
        )

    def create_engine_and_sessionmaker(sqlite_path: str):
        """Создаёт асинхронный движок SQLite и фабрику сессий."""
        engine = create_async_engine(f"sqlite+aiosqlite:///{sqlite_path}")
        return engine, async_sessionmaker(engine, expire_on_commit=False)

    async def init_db(engine) -> None:
        """Создаёт таблицы, если их ещё нет."""
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)