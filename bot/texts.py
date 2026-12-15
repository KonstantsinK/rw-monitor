"""Шаблоны сообщений бота (все пользовательские тексты — здесь)."""

STATE_LABELS = {
    "schedule_not_yet": "поезда ещё нет в расписании",
    "train_not_found": "номер не найден в расписании",
    "no_seats": "мест нет",
    "seats_available": "места есть",
    "expired": "истекла",
}

START = (
    "Привет! Я слежу за появлением билетов на поезда БЖД (pass.rw.by) и "
    "пришлю уведомление, когда появятся места.\n\n"
    "Команды:\n"
    "/new — создать подписку\n"
    "/list — мои подписки\n"
    "/cancel <id> — отменить подписку\n"
    "/status — состояние мониторинга\n"
    "/help — справка"
)

HELP = START

ACCESS_DENIED = "У вас нет доступа к этому боту."

ASK_ORIGIN = "Введите станцию отправления (начните печатать название):"
ASK_DESTINATION = "Введите станцию назначения:"
ASK_DATE = (
    "Введите дату поездки в формате ГГГГ-ММ-ДД (например, 2026-12-20), "
    "либо «сегодня»/«завтра»."
)
ASK_TRAIN = "Выберите поезд из списка или введите номер поезда:"
NO_STATIONS_FOUND = "Ничего не нашёл по запросу «{query}». Попробуйте уточнить название."

CONFIRM_TEMPLATE = (
    "Проверьте подписку:\n"
    "Откуда: {origin}\n"
    "Куда: {destination}\n"
    "Дата: {date}\n"
    "Поезд: {train_number}\n\n"
    "Подтвердить?"
)
CONFIRM_YES = "Подтвердить"
CONFIRM_NO = "Отмена"

SUBSCRIPTION_CREATED = "Подписка создана (id={id}). Я начну следить за местами."
SUBSCRIPTION_CANCELLED = "Подписка отменена."
WIZARD_CANCELLED = "Отменено."
SUBSCRIPTION_NOT_FOUND = "Подписка с id={id} не найдена или вам не принадлежит."
SUBSCRIPTION_WRONG_ARGS = "Используйте: /cancel <id>"

NO_SUBSCRIPTIONS = "У вас пока нет активных подписок."
LIST_HEADER = "Ваши подписки:"
LIST_ITEM = "{id}. {origin} → {destination}, {date}, поезд {train} — {state}"

STATUS_HEADER = "Состояние мониторинга:"
STATUS_ITEM = (
    "Активных подписок: {active}\n"
    "Интервал опроса: {poll} сек\n"
    "Лимит запросов: 1 раз в {rate} сек\n"
    "Часовой пояс: {tz}"
)


def notification_text(
    kind: str,
    seats: int | None = None,
    url: str | None = None,
    train_number: str | None = None,
) -> str:
    """Текст уведомления по типу события из monitor.Notification."""
    if kind == "seats_available":
        if seats is not None:
            return (
                f"✅ Появились места: поезд {train_number}, свободно мест: {seats}.\n"
                f"Купить билет: {url}"
            )
        return f"✅ Появились места на поезд {train_number}.\nКупить билет: {url}"
    if kind == "seats_gone":
        return f"⚠️ Места на поезд {train_number} закончились."
    if kind == "train_appeared":
        return f"🚂 Поезд {train_number} появился в расписании, но мест пока нет."
    if kind == "train_not_found":
        return f"❓ Поезд {train_number} не найден в расписании на дату."
    if kind == "expired":
        return "⏰ Дата поездки прошла — подписка деактивирована."
    return ""