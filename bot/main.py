"""Точка входа: запуск бота (long polling) и планировщика опроса.

Связывает мониторинг (monitor.Monitor) с ботом: APScheduler периодически
опрашивает активные подписки и отправляет уведомления пользователям.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from bot import models, monitor as mon, rw_api
from bot.config import settings
from bot.handlers import Deps, build_router

TZ_MINSK = ZoneInfo("Europe/Minsk")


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


class PollService:
    """Цикл: считывает подписки, проверяет портал, сохраняет и уведомляет."""

    def __init__(self, api, session_factory, bot, settings_obj=settings) -> None:
        self.api = api
        self.session_factory = session_factory
        self.bot = bot
        self.settings = settings_obj
        self.monitor = mon.Monitor(
            api=api, limiter=mon.RateLimiter(settings_obj.rate_limit_seconds)
        )
        self.log = logging.getLogger("bot.poll")
        self._hour_started = datetime.now(TZ_MINSK).replace(
            minute=0, second=0, microsecond=0
        )
        self._hour_requests = 0

    async def _load_subscriptions(self) -> list[tuple]:
        async with self.session_factory() as session:
            result = await session.execute(
                select(models.Subscription).where(
                    models.Subscription.state != models.SubscriptionState.EXPIRED.value
                )
            )
            subs = result.scalars().all()
            return [
                (
                    s.id,
                    s.user_id,
                    s.origin_value,
                    s.origin_exp,
                    s.dest_value,
                    s.dest_exp,
                    s.date,
                    s.train_number,
                    s.state,
                    s.last_seats,
                    s.last_notified_at,
                )
                for s in subs
            ]

    @staticmethod
    def _to_target(row: tuple) -> mon.Target:
        (
            _id,
            user_id,
            ov,
            oe,
            dv,
            de,
            travel_date,
            train_number,
            state,
            seats,
            notified,
        ) = row
        return mon.Target(
            origin=rw_api.Station(value=ov, exp=oe),
            destination=rw_api.Station(value=dv, exp=de),
            date=travel_date,
            train_number=train_number,
            user_id=user_id,
            state=state,
            last_seats=seats,
            last_notified_at=notified,
        )

    async def _persist(self, sub_id: int, target: mon.Target) -> None:
        async with self.session_factory() as session:
            sub = await session.get(models.Subscription, sub_id)
            if sub is None:
                return
            sub.state = target.state
            sub.last_seats = target.last_seats
            sub.last_notified_at = target.last_notified_at
            await session.commit()

    async def _notify(self, user_id: int, notification: mon.Notification) -> None:
        from bot import texts

        text = texts.notification_text(
            notification.kind,
            notification.seats,
            notification.url,
            notification.train_number,
        )
        try:
            await self.bot.send_message(user_id, text)
        except Exception:
            self.log.exception("failed to notify user %s", user_id)

    async def poll_once(self) -> None:
        now = datetime.now(TZ_MINSK)
        if now - self._hour_started >= timedelta(hours=1):
            self._hour_started = now.replace(minute=0, second=0, microsecond=0)
            self._hour_requests = 0
        if self._hour_requests >= self.settings.max_requests_per_hour:
            self.log.warning("hourly request limit reached; skipping poll cycle")
            return

        rows = await self._load_subscriptions()
        if not rows:
            return

        checked = 0
        for row in rows:
            if self._hour_requests >= self.settings.max_requests_per_hour:
                self.log.warning("hourly request limit reached mid-cycle")
                break
            sub_id, user_id = row[0], row[1]
            target = self._to_target(row)
            try:
                notifications = await self.monitor.check_one(target, now=now)
            except Exception:
                self.log.exception("check failed for subscription %s", sub_id)
                continue
            self._hour_requests += 1
            checked += 1
            await self._persist(sub_id, target)
            for notification in notifications:
                await self._notify(user_id, notification)
        if checked:
            self.log.info("poll cycle checked %s subscription(s)", checked)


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

    poll = PollService(api=api, session_factory=session_factory, bot=bot)
    scheduler = AsyncIOScheduler(timezone=settings.tz)
    scheduler.add_job(
        poll.poll_once,
        "interval",
        seconds=settings.poll_interval_seconds,
        max_instances=1,
        coalesce=True,
        id="poll_subscriptions",
    )
    scheduler.start()

    log.info("starting long polling")
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await api.aclose()
        await engine.dispose()
        log.info("shutdown complete")


if __name__ == "__main__":
    asyncio.run(main())