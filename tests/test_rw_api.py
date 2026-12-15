"""Тесты клиента портала на fixtures (этап 3).

Проверяют чистые парсеры — не требуют сети и httpx.
"""

from pathlib import Path

import bot.rw_api as rw

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_station_search():
    stations = rw.parse_station_search(_read("stations_autocomplete.json"))
    assert len(stations) == 3
    first = stations[0]
    assert first.value == "Молодечно"
    assert first.exp == "2100280"
    assert first.ecp == "162900"
    assert first.gid == "255"
    assert first.prefix == "ст."


def test_parse_schedule_extracts_three_states():
    trains = rw.parse_schedule(_read("schedule.html"))
    assert len(trains) == 3

    # (a) региональный экономкласс: места есть, но число не публикуется
    regional = rw.find_train(trains, "6103")
    assert regional is not None
    assert regional.number == "6103"
    assert regional.raw_number == "6103_0_9613989_g25_4"
    assert regional.seats_available is True
    assert regional.total_free_seats is None  # пустой <span></span>
    assert regional.ticket_selling_allowed is True
    assert regional.left_train is False
    assert regional.departure_time == "04:30"
    assert regional.arrival_time == "06:10"
    assert regional.duration_text == "1 ч 40 мин"
    assert regional.duration_minutes == 100
    assert regional.cost_byn == 4.26
    assert regional.station_from == "Минск-Пассажирский"
    assert regional.station_to == "Молодечно"
    assert regional.detail_url and regional.detail_url.startswith("/ru/train/")

    # (b) поезд с нумерованными местами (2 плацкарт + 8 купе)
    numbered = rw.find_train(trains, "147Ч")
    assert numbered is not None
    assert numbered.seats_available is True
    assert numbered.total_free_seats == 10
    assert numbered.ticket_selling_allowed is True
    assert numbered.train_type == "international"
    car = {c.car_type: c.free_seats for c in numbered.car_types}
    assert car == {3: 2, 4: 8}
    assert numbered.cost_byn == 19.43

    # (c) отправленный поезд / нет онлайн-продажи
    departed = trains[2]
    assert departed.raw_number == "147Ч"
    assert departed.seats_available is False
    assert departed.left_train is True
    assert departed.ticket_selling_allowed is False
    assert departed.cost_byn == 0.0


def test_find_train_returns_none_for_unknown():
    trains = rw.parse_schedule(_read("schedule.html"))
    assert rw.find_train(trains, "999") is None


def test_build_route_url():
    origin = rw.Station(value="Минск-Пассажирский", exp="2100001")
    dest = rw.Station(value="Молодечно", exp="2100280")
    url = rw.build_route_url(origin, dest, "2026-12-16")
    assert url.startswith("https://pass.rw.by/ru/route/?")
    assert "from_exp=2100001" in url
    assert "to_exp=2100280" in url
    assert "date=2026-12-16" in url