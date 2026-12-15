"""Команды и FSM-сценарии Telegram-бота (aiogram 3.x)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import func, select

from bot import models, texts
from bot import rw_api
from bot.config import Settings

TZ_MINSK = ZoneInfo("Europe/Minsk")
CALENDAR_DAYS = 90  # горизонт продаж портала (docs/DATA_SOURCE.md)

_MAX_VARIANTS = 10


@dataclass
class Deps:
    """Зависимости, внедряемые в обработчики."""

    api: rw_api.RwApi
    session_factory: Any
    settings: Settings


class NewSubFlow(StatesGroup):
    origin = State()
    destination = State()
    date = State()
    train = State()
    confirm = State()


class PickStation(CallbackData, prefix="st"):
    index: int


class PickTrain(CallbackData, prefix="tr"):
    index: int


class Confirm(CallbackData, prefix="cf"):
    action: str  # ok | cancel


class AccessMiddleware(BaseMiddleware):
    """Пропускает только пользователей из ALLOWED_USER_IDS."""

    def __init__(self, allowed_ids: list[int]) -> None:
        self.allowed = set(allowed_ids)

    async def __call__(self, handler, event, data):
        user = event.from_user
        if user is not None and user.id in self.allowed:
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            try:
                await event.answer(texts.ACCESS_DENIED, show_alert=True)
            except Exception:
                pass
        elif isinstance(event, Message):
            await event.answer(texts.ACCESS_DENIED)


def _station_to_dict(station: rw_api.Station) -> dict:
    return {
        "value": station.value,
        "exp": station.exp,
        "ecp": station.ecp,
        "gid": station.gid,
    }


def _dict_to_station(data: dict) -> rw_api.Station:
    return rw_api.Station(
        value=data["value"],
        exp=data.get("exp"),
        ecp=data.get("ecp"),
        gid=data.get("gid"),
    )


def _parse_date(text: str) -> str | None:
    """Парсит дату: ГГГГ-ММ-ДД / сегодня / завтра. None — невалидна."""
    raw = text.strip().lower()
    today = datetime.now(TZ_MINSK).date()
    if raw in ("сегодня", "today"):
        d = today
    elif raw in ("завтра", "tomorrow"):
        d = today + timedelta(days=1)
    else:
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            return None
    if d < today or d > today + timedelta(days=CALENDAR_DAYS):
        return None
    return d.isoformat()
def build_router(deps: Deps) -> Router:
    """Собирает Router: команды + FSM-мастер подписки."""
    router = Router()
    router.message.outer_middleware(AccessMiddleware(deps.settings.allowed_user_ids))
    router.callback_query.outer_middleware(
        AccessMiddleware(deps.settings.allowed_user_ids)
    )

    @router.message(CommandStart())
    async def start(message: Message) -> None:
        await message.answer(texts.START)

    @router.message(Command("help"))
    async def help_cmd(message: Message) -> None:
        await message.answer(texts.HELP)

    @router.message(Command("new"))
    async def new_cmd(message: Message, state: FSMContext) -> None:
        await state.clear()
        await state.set_state(NewSubFlow.origin)
        await message.answer(texts.ASK_ORIGIN)

    @router.message(Command("list"))
    async def list_cmd(message: Message) -> None:
        async with deps.session_factory() as session:
            result = await session.execute(
                select(models.Subscription).where(
                    models.Subscription.user_id == message.from_user.id
                )
            )
            subs = list(result.scalars().all())
        if not subs:
            await message.answer(texts.NO_SUBSCRIPTIONS)
            return
        lines = [texts.LIST_HEADER]
        for sub in subs:
            lines.append(
                texts.LIST_ITEM.format(
                    id=sub.id,
                    origin=sub.origin_value,
                    destination=sub.dest_value,
                    date=sub.date,
                    train=sub.train_number,
                    state=texts.STATE_LABELS.get(sub.state, sub.state),
                )
            )
        await message.answer("\n".join(lines))

    @router.message(Command("cancel"))
    async def cancel_cmd(message: Message) -> None:
        parts = message.text.split()
        if len(parts) != 2:
            await message.answer(texts.SUBSCRIPTION_WRONG_ARGS)
            return
        try:
            sub_id = int(parts[1])
        except ValueError:
            await message.answer(texts.SUBSCRIPTION_WRONG_ARGS)
            return
        async with deps.session_factory() as session:
            result = await session.execute(
                select(models.Subscription).where(
                    models.Subscription.id == sub_id,
                    models.Subscription.user_id == message.from_user.id,
                )
            )
            sub = result.scalar_one_or_none()
            if sub is None:
                await message.answer(texts.SUBSCRIPTION_NOT_FOUND.format(id=sub_id))
                return
            await session.delete(sub)
            await session.commit()
        await message.answer(texts.SUBSCRIPTION_CANCELLED)

    @router.message(Command("status"))
    async def status_cmd(message: Message) -> None:
        async with deps.session_factory() as session:
            result = await session.execute(
                select(func.count()).select_from(models.Subscription)
            )
            active = result.scalar_one()
        s = deps.settings
        await message.answer(
            texts.STATUS_HEADER
            + "\n"
            + texts.STATUS_ITEM.format(
                active=active,
                poll=s.poll_interval_seconds,
                rate=s.rate_limit_seconds,
                tz=s.tz,
            )
        )
# --- FSM: выбор станции отправления/назначения ---

    async def station_step(
        message: Message,
        state: FSMContext,
        *,
        key: str,
        next_state: State,
        current_prompt: str,
        next_prompt: str,
    ) -> None:
        stations = await deps.api.search_stations(message.text.strip())
        if not stations:
            await message.answer(
                texts.NO_STATIONS_FOUND.format(query=message.text.strip())
            )
            return
        if len(stations) == 1:
            await state.update_data({key: _station_to_dict(stations[0])})
            await state.set_state(next_state)
            await message.answer(next_prompt)
            return
        candidates = [_station_to_dict(s) for s in stations[:_MAX_VARIANTS]]
        await state.update_data({key + "_candidates": candidates})
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=s["value"], callback_data=PickStation(index=i).pack()
                    )
                ]
                for i, s in enumerate(candidates)
            ]
        )
        await message.answer(current_prompt, reply_markup=kb)

    @router.message(NewSubFlow.origin, F.text)
    async def origin_text(message: Message, state: FSMContext) -> None:
        await station_step(
            message,
            state,
            key="origin",
            next_state=NewSubFlow.destination,
            current_prompt=texts.ASK_ORIGIN,
            next_prompt=texts.ASK_DESTINATION,
        )

    @router.message(NewSubFlow.destination, F.text)
    async def destination_text(message: Message, state: FSMContext) -> None:
        await station_step(
            message,
            state,
            key="destination",
            next_state=NewSubFlow.date,
            current_prompt=texts.ASK_DESTINATION,
            next_prompt=texts.ASK_DATE,
        )

    async def station_pick(
        callback: CallbackQuery,
        callback_data: PickStation,
        state: FSMContext,
        *,
        key: str,
        next_state: State,
        next_prompt: str,
    ) -> None:
        data = await state.get_data()
        candidates = data.get(key + "_candidates", [])
        if callback_data.index >= len(candidates):
            await callback.answer()
            return
        await state.update_data({key: candidates[callback_data.index]})
        await state.set_state(next_state)
        await callback.message.edit_text(next_prompt)
        await callback.answer()

    @router.callback_query(NewSubFlow.origin, PickStation.filter())
    async def origin_pick(
        callback: CallbackQuery,
        callback_data: PickStation,
        state: FSMContext,
    ) -> None:
        await station_pick(
            callback,
            callback_data,
            state,
            key="origin",
            next_state=NewSubFlow.destination,
            next_prompt=texts.ASK_DESTINATION,
        )

    @router.callback_query(NewSubFlow.destination, PickStation.filter())
    async def destination_pick(
        callback: CallbackQuery,
        callback_data: PickStation,
        state: FSMContext,
    ) -> None:
        await station_pick(
            callback,
            callback_data,
            state,
            key="destination",
            next_state=NewSubFlow.date,
            next_prompt=texts.ASK_DATE,
        )
# --- FSM: дата + поезд + подтверждение ---

    @router.message(NewSubFlow.date, F.text)
    async def date_text(message: Message, state: FSMContext) -> None:
        parsed = _parse_date(message.text)
        if parsed is None:
            await message.answer(texts.ASK_DATE)
            return
        await state.update_data(date=parsed)
        data = await state.get_data()
        origin = _dict_to_station(data["origin"])
        destination = _dict_to_station(data["destination"])
        await state.set_state(NewSubFlow.train)
        schedule = None
        try:
            schedule = await deps.api.get_schedule(origin, destination, parsed)
        except Exception:
            schedule = None
        if schedule and schedule.trains:
            trains = [t for t in schedule.trains if not t.left_train][:_MAX_VARIANTS]
            await state.update_data(
                train_candidates=[
                    {"number": t.number, "time": t.departure_time or ""}
                    for t in trains
                ]
            )
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=f'{t.number} · {t.departure_time or "?"}',
                            callback_data=PickTrain(index=i).pack(),
                        )
                    ]
                    for i, t in enumerate(trains)
                ]
            )
            await message.answer(texts.ASK_TRAIN, reply_markup=kb)
        else:
            await state.update_data(train_candidates=[])
            await message.answer(texts.ASK_TRAIN)

    async def summary(target: Message | CallbackQuery, state: FSMContext) -> None:
        data = await state.get_data()
        text = texts.CONFIRM_TEMPLATE.format(
            origin=data["origin"]["value"],
            destination=data["destination"]["value"],
            date=data["date"],
            train_number=data["train_number"],
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=texts.CONFIRM_YES,
                        callback_data=Confirm(action="ok").pack(),
                    ),
                    InlineKeyboardButton(
                        text=texts.CONFIRM_NO,
                        callback_data=Confirm(action="cancel").pack(),
                    ),
                ]
            ]
        )
        if isinstance(target, Message):
            await target.answer(text, reply_markup=kb)
        else:
            await target.message.edit_text(text, reply_markup=kb)

    @router.message(NewSubFlow.train, F.text)
    async def train_text(message: Message, state: FSMContext) -> None:
        await state.update_data(train_number=message.text.strip())
        await state.set_state(NewSubFlow.confirm)
        await summary(message, state)

    @router.callback_query(NewSubFlow.train, PickTrain.filter())
    async def train_pick(
        callback: CallbackQuery,
        callback_data: PickTrain,
        state: FSMContext,
    ) -> None:
        data = await state.get_data()
        candidates = data.get("train_candidates", [])
        if callback_data.index >= len(candidates):
            await callback.answer()
            return
        await state.update_data(train_number=candidates[callback_data.index]["number"])
        await state.set_state(NewSubFlow.confirm)
        await summary(callback, state)

    @router.callback_query(NewSubFlow.confirm, Confirm.filter())
    async def confirm_pick(
        callback: CallbackQuery,
        callback_data: Confirm,
        state: FSMContext,
    ) -> None:
        if callback_data.action == "cancel":
            await state.clear()
            await callback.message.edit_text(texts.WIZARD_CANCELLED)
            await callback.answer()
            return
        data = await state.get_data()
        async with deps.session_factory() as session:
            sub = models.Subscription(
                user_id=callback.from_user.id,
                origin_value=data["origin"]["value"],
                origin_exp=data["origin"].get("exp") or "",
                dest_value=data["destination"]["value"],
                dest_exp=data["destination"].get("exp") or "",
                date=data["date"],
                train_number=data["train_number"],
            )
            session.add(sub)
            await session.commit()
            await session.refresh(sub)
            sub_id = sub.id
        await state.clear()
        await callback.message.edit_text(texts.SUBSCRIPTION_CREATED.format(id=sub_id))
        await callback.answer()

    return router