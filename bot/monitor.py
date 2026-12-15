"""Цикл опроса портала: rate limiter, backoff и состояния подписки.

Чистая логика (``RateLimiter``, ``backoff_delays``, ``determine_state``,
``plan_transition``) тестируется без сети и БД в ``tests/test_monitor.py``.
Оркестрация опроса (APScheduler + БД) подключается на этапе интеграции.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from bot import rw_api
from bot.models import SubscriptionState

TZ_MINSK = ZoneInfo("Europe/Minsk")

# Экспоненциальный backoff (секунды) для 403/429/5xx, максимум 30 минут.
BACKOFF_SEQUENCE = (5.0, 15.0, 45.0, 120.0, 300.0, 600.0, 900.0, 1800.0)
BACKOFF_MAX = 1800.0


def backoff_delays() -> list[float]:
    """Последовательность задержек (сек), максимум 30 минут (ТЗ §5)."""
    return list(BACKOFF_SEQUENCE)


class RateLimiter:
    """Глобальный ограничитель: не чаще 1 запроса в ``min_interval`` секунд."""

    def __init__(self, min_interval: float = 5.0) -> None:
        self.min_interval = min_interval
        self._last = 0.0

    def seconds_to_wait(self, now: float | None = None) -> float:
        """Сколько ещё ждать до следующего запроса (0 — можно сразу)."""
        now = time.monotonic() if now is None else now
        return max(0.0, self.min_interval - (now - self._last))

    async def wait(self) -> None:
        delay = self.seconds_to_wait()
        if delay > 0:
            await asyncio.sleep(delay)
        self._last = time.monotonic()


@dataclass
class Notification:
    """Событие для уведомления пользователю (текст строит handlers/texts)."""

    kind: str  # seats_available | seats_gone | train_appeared | train_not_found | expired
    seats: int | None = None
    url: str | None = None
    train_number: str | None = None


@dataclass
class TransitionResult:
    state: SubscriptionState
    seats: int | None
    notifications: list[Notification]


def _minsk_today(now: datetime) -> date:
    return now.astimezone(TZ_MINSK).date()


def determine_state(
    train: rw_api.Train | None,
    schedule_empty: bool,
    travel_date: str,
    now: datetime | None = None,
) -> SubscriptionState:
    """Определяет новое состояние подписки по результату опроса расписания."""
    now = now or datetime.now(TZ_MINSK)
    travel = date.fromisoformat(travel_date)

    if travel < _minsk_today(now):
        return SubscriptionState.EXPIRED

    if train is None:
        # Расписание на дату пустое целиком → поезда ещё не опубликованы.
        # Расписание есть, но номера нет → неверный/ещё не появившийся номер.
        return (
            SubscriptionState.SCHEDULE_NOT_YET
            if schedule_empty
            else SubscriptionState.TRAIN_NOT_FOUND
        )

    if train.seats_available:
        return SubscriptionState.SEATS_AVAILABLE
    return SubscriptionState.NO_SEATS


def _cooldown_elapsed(now: datetime, last: datetime | None, minutes: int) -> bool:
    if last is None:
        return True
    return now - last >= timedelta(minutes=minutes)


def plan_transition(
    prev_state: str | SubscriptionState,
    new_state: SubscriptionState,
    seats: int | None,
    url: str | None,
    train_number: str | None,
    now: datetime,
    last_notified_at: datetime | None,
    cooldown_minutes: int = 30,
) -> TransitionResult:
    """Формирует уведомления по правилам анти-спама (ТЗ §4.4–4.5)."""
    prev = (
        SubscriptionState(prev_state)
        if not isinstance(prev_state, SubscriptionState)
        else prev_state
    )
    notifications: list[Notification] = []

    if new_state is SubscriptionState.SEATS_AVAILABLE:
        if prev is not SubscriptionState.SEATS_AVAILABLE:
            notifications.append(Notification("seats_available", seats, url, train_number))
        elif _cooldown_elapsed(now, last_notified_at, cooldown_minutes):
            # Повторное напоминание о местах — не чаще 1 раза в N минут.
            notifications.append(Notification("seats_available", seats, url, train_number))
    elif new_state is SubscriptionState.NO_SEATS:
        if prev is SubscriptionState.SEATS_AVAILABLE:
            notifications.append(Notification("seats_gone", None, url, train_number))
        elif prev is SubscriptionState.SCHEDULE_NOT_YET:
            notifications.append(Notification("train_appeared", None, url, train_number))
    elif new_state is SubscriptionState.TRAIN_NOT_FOUND:
        if prev is not SubscriptionState.TRAIN_NOT_FOUND:
            notifications.append(Notification("train_not_found", None, url, train_number))
    elif new_state is SubscriptionState.EXPIRED:
        if prev is not SubscriptionState.EXPIRED:
            notifications.append(Notification("expired", None, url, train_number))

    return TransitionResult(state=new_state, seats=seats, notifications=notifications)
@dataclass
class Target:
    """Параметры одной подписки (не зависит от SQLAlchemy)."""

    origin: rw_api.Station
    destination: rw_api.Station
    date: str
    train_number: str
    user_id: int = 0
    state: str = SubscriptionState.SCHEDULE_NOT_YET.value
    last_seats: int | None = None
    last_notified_at: datetime | None = None


def _is_retryable(exc: Exception) -> bool:
    """Стоит ли повторять запрос (403/429/5xx или сетевая ошибка)."""
    httpx_mod = rw_api.httpx
    if httpx_mod is not None:
        if isinstance(exc, httpx_mod.HTTPStatusError):
            code = exc.response.status_code
            return code in (403, 429) or code >= 500
        if isinstance(exc, httpx_mod.RequestError):
            return True
    return isinstance(exc, (TimeoutError, ConnectionError))


class Monitor:
    """Выполняет одну проверку подписки: fetch + rate limit + backoff + переход."""

    def __init__(
        self,
        api: rw_api.RwApi,
        limiter: RateLimiter | None = None,
        cooldown_minutes: int = 30,
    ) -> None:
        self.api = api
        self.limiter = limiter if limiter is not None else RateLimiter()
        self.cooldown_minutes = cooldown_minutes

    async def fetch_schedule(
        self, origin: rw_api.Station, destination: rw_api.Station, date: str
    ) -> rw_api.Schedule:
        """GET расписания с rate limit и экспоненциальным backoff."""
        last_error: Exception | None = None
        for delay in BACKOFF_SEQUENCE:
            await self.limiter.wait()
            try:
                return await self.api.get_schedule(origin, destination, date)
            except Exception as exc:  # noqa: BLE001 — httpx/сетевые ошибки
                last_error = exc
                if not _is_retryable(exc):
                    raise
                await asyncio.sleep(delay)
        raise last_error  # type: ignore[misc]

    async def check_one(
        self, target: Target, now: datetime | None = None
    ) -> list[Notification]:
        """Проверяет одну подписку и возвращает уведомления (если есть)."""
        now = now or datetime.now(TZ_MINSK)

        if date.fromisoformat(target.date) < _minsk_today(now):
            result = plan_transition(
                target.state,
                SubscriptionState.EXPIRED,
                None,
                None,
                target.train_number,
                now,
                target.last_notified_at,
                self.cooldown_minutes,
            )
            self._apply(target, result, now)
            return result.notifications

        schedule = await self.fetch_schedule(
            target.origin, target.destination, target.date
        )
        train = schedule.find(target.train_number)
        new_state = determine_state(train, len(schedule.trains) == 0, target.date, now)
        seats = (
            train.total_free_seats
            if train is not None and new_state is SubscriptionState.SEATS_AVAILABLE
            else None
        )
        result = plan_transition(
            target.state,
            new_state,
            seats,
            schedule.url,
            target.train_number,
            now,
            target.last_notified_at,
            self.cooldown_minutes,
        )
        self._apply(target, result, now)
        return result.notifications

    @staticmethod
    def _apply(target: Target, result: TransitionResult, now: datetime) -> None:
        target.state = result.state.value
        target.last_seats = result.seats
        if result.notifications:
            target.last_notified_at = now