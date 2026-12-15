"""Клиент портала pass.rw.by.

Реализован по результатам рекогносцировки (docs/DATA_SOURCE.md):

- поиск станций — `GET /ru/ajax/autocomplete/search/?term=...` (JSON);
- расписание — `GET /ru/route/?from=...&from_exp=...&to=...&to_exp=...&date=...`
  (серверный HTML; наличие мест определяется по классу ``w_places`` и значению
  ``t-quant > span``).

Парсеры (``parse_station_search``, ``parse_schedule``) — чистые функции, не
требуют сети и тестируются на fixtures (``tests/test_rw_api.py``). Прямой HTTP
работает стабильно, поэтому Playwright (fallback) не используется.
"""

from __future__ import annotations

import html as _html
import json
import re
from dataclasses import dataclass, field
from urllib.parse import urlencode

try:  # httpx — рантайм-зависимость; без неё доступны только чистые парсеры.
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

BASE_URL = "https://pass.rw.by"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_ROWWRAP_START = '<div class="sch-table__row-wrap'


@dataclass(frozen=True)
class Station:
    """Станция из справочника портала (автокомплит)."""

    value: str
    exp: str | None = None
    ecp: str | None = None
    gid: str | None = None
    prefix: str | None = None
    label: str | None = None


@dataclass(frozen=True)
class CarAvailability:
    """Наличие мест по типу вагона."""

    car_type: int
    free_seats: int | None


@dataclass
class Train:
    """Один поезд из расписания на дату."""

    train_id: str
    number: str
    raw_number: str
    train_type: str | None = None
    train_route: str | None = None
    station_from: str | None = None
    station_to: str | None = None
    departure_time: str | None = None
    arrival_time: str | None = None
    duration_text: str | None = None
    duration_minutes: int | None = None
    cost_byn: float | None = None
    ticket_selling_allowed: bool = False
    seats_available: bool = False
    left_train: bool = False
    total_free_seats: int | None = None
    car_types: tuple[CarAvailability, ...] = ()
    detail_url: str | None = None
    train_info: dict = field(default_factory=dict)


@dataclass
class Schedule:
    """Расписание на дату + каноническая ссылка на покупку."""

    trains: list[Train]
    url: str
    origin: Station
    destination: Station
    date: str

    def find(self, number: str) -> Train | None:
        return find_train(self.trains, number)


def _clean(text: str | None) -> str:
    """HTML-unescape и нормализация пробельных символов."""
    if text is None:
        return ""
    return " ".join(_html.unescape(text).replace("\xa0", " ").split())


def _to_int(value: object) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def parse_station_search(raw: str) -> list[Station]:
    """Разбирает JSON-ответ автокомплита станций в список Station."""
    data = json.loads(raw)
    stations: list[Station] = []
    for item in data:
        stations.append(
            Station(
                value=_clean(item.get("value")),
                exp=_clean(item.get("exp")),
                ecp=_clean(item.get("ecp")),
                gid=_clean(item.get("gid")),
                prefix=_clean(item.get("prefix")),
                label=_clean(item.get("label")),
            )
        )
    return stations


def _parse_train_info(opening_tag: str) -> dict:
    m = re.search(r'data-train-info="([^"]*)"', opening_tag)
    if not m:
        return {}
    try:
        return json.loads(_html.unescape(m.group(1)))
    except (json.JSONDecodeError, TypeError):
        return {}


def _parse_car_types(chunk: str) -> tuple[CarAvailability, ...]:
    items: list[CarAvailability] = []
    for car_type, seats in re.findall(
        r'data-car-type="([0-9]+)"[^>]*>\s*<span>([0-9]*)</span>', chunk
    ):
        items.append(CarAvailability(car_type=int(car_type), free_seats=_to_int(seats)))
    return tuple(items)


def _total_free_seats(car_types: tuple[CarAvailability, ...]) -> int | None:
    seats = [c.free_seats for c in car_types if c.free_seats is not None]
    if seats and len(seats) == len(car_types):
        return sum(seats)
    return None
def parse_schedule(raw: str) -> list[Train]:
    """Разбирает HTML расписания /ru/route/ в список Train.

    Каждый поезд — блок ``<div class="sch-table__row-wrap ...">``.
    """
    trains: list[Train] = []
    for part in raw.split(_ROWWRAP_START)[1:]:
        chunk = _ROWWRAP_START + part
        opening, _, rest = chunk.partition(">")

        class_m = re.search(r'class="([^"]*)"', opening)
        cls = class_m.group(1).split() if class_m else []
        train_info = _parse_train_info(opening)

        def _attr(name: str) -> str:
            m = re.search(rf'{name}="([^"]*)"', rest)
            return m.group(1) if m else ""

        raw_number = _attr("data-train-number")
        number_m = re.search(r'train-number">([^<]*)</span>', rest)
        number = _clean(number_m.group(1)) if number_m else raw_number.split("_")[0]

        duration_m = re.search(r'train-duration-time"[^>]*data-value="([0-9]+)"', rest)
        dur_text_m = re.search(r'train-duration-time"[^>]*>([^<]*)', rest)
        cost_m = re.search(r'sch-table__tickets"[^>]*data-value="([0-9.]+)"', rest)
        from_m = re.search(r'train-from-time"[^>]*>\s*([\d:.]+)', rest)
        to_m = re.search(r'train-to-time"[^>]*>\s*([\d:.]+)', rest)
        from_name_m = re.search(r'train-from-name">([^<]*)', rest)
        to_name_m = re.search(r'train-to-name">([^<]*)', rest)
        route_m = re.search(r'train-route">([^<]*)</span>', rest)
        detail_m = re.search(r'href="([^"]*)"[^>]*class="sch-table__route"', rest)

        car_types = _parse_car_types(rest)

        trains.append(
            Train(
                train_id=_attr("data-train-id"),
                number=number,
                raw_number=raw_number,
                train_type=_attr("data-train-type") or None,
                train_route=_clean(route_m.group(1)) if route_m else None,
                station_from=_clean(from_name_m.group(1)) if from_name_m else None,
                station_to=_clean(to_name_m.group(1)) if to_name_m else None,
                departure_time=from_m.group(1) if from_m else None,
                arrival_time=to_m.group(1) if to_m else None,
                duration_text=_clean(dur_text_m.group(1)) if dur_text_m else None,
                duration_minutes=_to_int(duration_m.group(1)) if duration_m else None,
                cost_byn=float(cost_m.group(1)) if cost_m else None,
                ticket_selling_allowed=_attr("data-ticket_selling_allowed") == "true",
                seats_available="w_places" in cls,
                left_train="started" in cls,
                total_free_seats=_total_free_seats(car_types),
                car_types=car_types,
                detail_url=_html.unescape(detail_m.group(1)) if detail_m else None,
                train_info=train_info,
            )
        )
    return trains


def find_train(trains: list[Train], number: str) -> Train | None:
    """Находит поезд по номеру (видимый номер или полный thread)."""
    q = str(number).strip()
    if not q:
        return None
    for train in trains:
        if (
            train.number == q
            or train.raw_number == q
            or train.raw_number.startswith(q + "_")
        ):
            return train
    return None


def build_route_url(origin: Station, destination: Station, date: str) -> str:
    """Каноническая ссылка на страницу покупки (расписание маршрута)."""
    params = urlencode(
        {
            "from": origin.value,
            "from_exp": origin.exp or "",
            "to": destination.value,
            "to_exp": destination.exp or "",
            "date": date,
        }
    )
    return f"{BASE_URL}/ru/route/?{params}"
class RwApi:
    """Асинхронный клиент портала (httpx, переиспользуемая cookie-сессия)."""

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        timeout: float = 30.0,
        client: "httpx.AsyncClient | None" = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client
        self._owns_client = client is None

    async def __aenter__(self) -> "RwApi":
        await self._ensure_client()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()

    async def _ensure_client(self) -> "httpx.AsyncClient":
        if self._client is None:
            if httpx is None:
                raise RuntimeError("httpx не установлен — установите зависимости")
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout),
                follow_redirects=True,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept-Language": "ru",
                },
            )
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def search_stations(self, term: str) -> list[Station]:
        client = await self._ensure_client()
        resp = await client.get(
            "/ru/ajax/autocomplete/search/",
            params={"term": term},
            headers={
                "X-Requested-With": "XMLHttpRequest",
                "Referer": f"{self.base_url}/ru/",
            },
        )
        resp.raise_for_status()
        return parse_station_search(resp.text)

    async def get_schedule(
        self, origin: Station, destination: Station, date: str
    ) -> Schedule:
        client = await self._ensure_client()
        resp = await client.get(
            "/ru/route/",
            params={
                "from": origin.value,
                "from_exp": origin.exp or "",
                "to": destination.value,
                "to_exp": destination.exp or "",
                "date": date,
            },
            headers={"Referer": f"{self.base_url}/ru/route/"},
        )
        resp.raise_for_status()
        return Schedule(
            trains=parse_schedule(resp.text),
            url=build_route_url(origin, destination, date),
            origin=origin,
            destination=destination,
            date=date,
        )
