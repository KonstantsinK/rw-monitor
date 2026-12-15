"""Точка входа: запуск бота (long polling) с graceful shutdown.

Планировщик опроса (APScheduler) подключается на этапе интеграции (item 6).
"""

from __future__ import annotations

import asyncio
import logging
import os
from logging.handlers import RotatingFileHandler

from aiogram import Bot, Dispatcher

from bot import models, rw_api
from bot.config import settings
from bot.handlers import Deps, build_router


def setup_logging(level: str, log_dir: str = "logs") -> None:
    """Стандартный logging уровня INFO с ротацией 5 МБ × 5 (ТЗ §6.1)."""
    os.makedirs(log_dir, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level.upper())
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    file_handler = RotatingFileHandler(
        os.path.join(log_dir, "rw-monitor.log"),
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)

    root.addHandler(file_handler)
    root.addHandler(stream_handler)


async def main() -> None:
    setup_logging(settings.log_level)
    log = logging.getLogger("bot.main")

    engine, session_factory = models.create_engine_and_sessionmaker(
        settings.sqlite_path
    )
    await models.init_db(engine)

    api = rw_api.RwApi()

    deps = Deps(api=api, session_factory=session_factory, settings=settings)
    router = build_router(deps)

    bot = Bot(token=settings.bot_token)
    dp = Dispatcher()
    dp.include_router(router)

    log.info("starting long polling")
    try:
        await dp.start_polling(bot)
    finally:
        await api.aclose()
        await engine.dispose()
        log.info("shutdown complete")


if __name__ == "__main__":
    asyncio.run(main())