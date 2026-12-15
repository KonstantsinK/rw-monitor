"""Тесты логики мониторинга (без сети, БД и httpx)."""

import asyncio
from datetime import datetime, timedelta

import bot.monitor as mon
import bot.rw_api as rw
from bot.models import SubscriptionState

NOW = datetime(2026, 12, 14, 12, 0)


def _train(number: str = "147Ч", seats: bool = True, free: int = 10) -> rw.Train:
    return rw.Train(
        train_id="1_147Ч_x_y",
        number=number,
        raw_number=number,
        seats_available=seats,
        total_free_seats=free if seats else None,
        car_types=(rw.CarAvailability(3, 2), rw.CarAvailability(4, 8))
        if (seats and free)
        else (),
    )


def test_backoff_sequence():
    delays = mon.backoff_delays()
    assert delays[0] == 5.0
    assert delays[-1] == 1800.0
    assert len(delays) == len(mon.BACKOFF_SEQUENCE)


def test_rate_limiter_seconds_to_wait():
    rl = mon.RateLimiter(min_interval=5.0)
    rl._last = 0.0
    assert rl.seconds_to_wait(now=3.0) == 2.0
    assert rl.seconds_to_wait(now=10.0) == 0.0


def test_determine_state():
    assert (
        mon.determine_state(_train(), False, "2026-12-13", NOW)
        is SubscriptionState.EXPIRED
    )
    assert (
        mon.determine_state(None, True, "2026-12-20", NOW)
        is SubscriptionState.SCHEDULE_NOT_YET
    )
    assert (
        mon.determine_state(None, False, "2026-12-20", NOW)
        is SubscriptionState.TRAIN_NOT_FOUND
    )
    assert (
        mon.determine_state(_train(seats=True), False, "2026-12-20", NOW)
        is SubscriptionState.SEATS_AVAILABLE
    )
    assert (
        mon.determine_state(_train(seats=False), False, "2026-12-20", NOW)
        is SubscriptionState.NO_SEATS
    )


def test_plan_transition_seats_appear():
    res = mon.plan_transition(
        SubscriptionState.NO_SEATS,
        SubscriptionState.SEATS_AVAILABLE,
        10,
        "http://x",
        "147Ч",
        NOW,
        None,
    )
    assert res.state is SubscriptionState.SEATS_AVAILABLE
    assert [n.kind for n in res.notifications] == ["seats_available"]
    assert res.notifications[0].seats == 10


def test_plan_transition_seats_gone():
    res = mon.plan_transition(
        SubscriptionState.SEATS_AVAILABLE,
        SubscriptionState.NO_SEATS,
        None,
        "http://x",
        "147Ч",
        NOW,
        NOW,
    )
    assert [n.kind for n in res.notifications] == ["seats_gone"]


def test_plan_transition_train_appeared_no_seats():
    res = mon.plan_transition(
        SubscriptionState.SCHEDULE_NOT_YET,
        SubscriptionState.NO_SEATS,
        None,
        "http://x",
        "147Ч",
        NOW,
        None,
    )
    assert [n.kind for n in res.notifications] == ["train_appeared"]


def test_plan_transition_train_not_found_once():
    first = mon.plan_transition(
        SubscriptionState.SCHEDULE_NOT_YET,
        SubscriptionState.TRAIN_NOT_FOUND,
        None,
        "http://x",
        "147Ч",
        NOW,
        None,
    )
    assert [n.kind for n in first.notifications] == ["train_not_found"]

    again = mon.plan_transition(
        SubscriptionState.TRAIN_NOT_FOUND,
        SubscriptionState.TRAIN_NOT_FOUND,
        None,
        "http://x",
        "147Ч",
        NOW,
        NOW,
    )
    assert again.notifications == []


def test_plan_transition_reminder_cooldown():
    within = mon.plan_transition(
        SubscriptionState.SEATS_AVAILABLE,
        SubscriptionState.SEATS_AVAILABLE,
        10,
        "http://x",
        "147Ч",
        NOW,
        NOW,
        cooldown_minutes=30,
    )
    assert within.notifications == []

    after = mon.plan_transition(
        SubscriptionState.SEATS_AVAILABLE,
        SubscriptionState.SEATS_AVAILABLE,
        10,
        "http://x",
        "147Ч",
        NOW,
        NOW - timedelta(minutes=31),
        cooldown_minutes=30,
    )
    assert [n.kind for n in after.notifications] == ["seats_available"]


def test_plan_transition_expired():
    res = mon.plan_transition(
        SubscriptionState.SEATS_AVAILABLE,
        SubscriptionState.EXPIRED,
        None,
        "http://x",
        "147Ч",
        NOW,
        None,
    )
    assert [n.kind for n in res.notifications] == ["expired"]


class FakeApi:
    def __init__(self, trains):
        self.trains = trains

    async def get_schedule(self, origin, destination, date):
        return rw.Schedule(
            trains=self.trains,
            url="http://x",
            origin=origin,
            destination=destination,
            date=date,
        )


def _target(date: str = "2026-12-20", number: str = "147Ч") -> mon.Target:
    return mon.Target(
        origin=rw.Station("Минск-Пассажирский", "2100001"),
        destination=rw.Station("Молодечно", "2100280"),
        date=date,
        train_number=number,
    )


def test_check_one_seats_available():
    async def run():
        monitor = mon.Monitor(FakeApi([_train(seats=True)]))
        target = _target()
        notifs = await monitor.check_one(target, now=NOW)
        return target, notifs

    target, notifs = asyncio.run(run())
    assert target.state == SubscriptionState.SEATS_AVAILABLE.value
    assert target.last_seats == 10
    assert [n.kind for n in notifs] == ["seats_available"]


def test_check_one_expired_without_network():
    async def run():
        monitor = mon.Monitor(FakeApi([]))  # сеть не должна дёргаться
        target = _target(date="2026-12-10")
        notifs = await monitor.check_one(target, now=NOW)
        return target, notifs

    target, notifs = asyncio.run(run())
    assert target.state == SubscriptionState.EXPIRED.value
    assert [n.kind for n in notifs] == ["expired"]


def test_check_one_train_not_found():
    async def run():
        monitor = mon.Monitor(FakeApi([_train("999Ч")]))
        target = _target(number="147Ч")
        notifs = await monitor.check_one(target, now=NOW)
        return target, notifs

    target, notifs = asyncio.run(run())
    assert target.state == SubscriptionState.TRAIN_NOT_FOUND.value
    assert [n.kind for n in notifs] == ["train_not_found"]