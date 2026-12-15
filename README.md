# rw-monitor — AI-агент мониторинга билетов на поезда БЖД (Telegram-бот)

Следит за появлением в продаже билетов на поезда Белорусской железной дороги
(pass.rw.by) и уведомляет пользователя через Telegram. Автоматическая покупка
билетов **не** реализуется — только уведомление и ссылка на страницу покупки.

## Возможности
- Мастер подписки: станция отправления → станция назначения → дата → поезд.
- Периодический опрос портала (не чаще 1 раза в 60–120 сек, глобальный лимит
  1 запрос в `RATE_LIMIT_SECONDS`).
- Уведомления: появление мест / их исчезновение / повторное появление / появление
  поезда в расписании / дата истекла. Анти-спам: напоминание о местах не чаще
  1 раза в 30 мин.
- Доступ только для `ALLOWED_USER_IDS`.

## Требования
- Docker Engine + Compose-плагин (установка — Приложение В ТЗ).
- Токен Telegram-бота от @BotFather и ваш `user_id`.

## Быстрый старт
```bash
cd /opt/rw-monitor
cp .env.example .env       # заполнить BOT_TOKEN и ALLOWED_USER_IDS
docker compose up -d --build
docker compose logs -f --tail=100
```

## Переменные окружения (.env)
См. `.env.example`:

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `BOT_TOKEN` | токен Telegram-бота | — (обязательно) |
| `ALLOWED_USER_IDS` | разрешённые user_id через запятую | — (обязательно) |
| `POLL_INTERVAL_SECONDS` | период опроса подписок | 90 |
| `RATE_LIMIT_SECONDS` | глобальный интервал между запросами | 5 |
| `NOTIFICATION_COOLDOWN_MINUTES` | анти-спам напоминаний | 30 |
| `MAX_REQUESTS_PER_HOUR` | верхняя граница запросов/час | 120 |
| `TZ` | часовой пояс | Europe/Minsk |
| `SQLITE_PATH` | файл БД | data/subscriptions.db |
| `LOG_LEVEL` | уровень логирования | INFO |

## Команды бота
`/start`, `/help`, `/new`, `/list`, `/cancel <id>`, `/status`.

## Обновление
```bash
cd /opt/rw-monitor
git pull
docker compose up -d --build
```

## Бэкап БД
```bash
cd /opt/rw-monitor
sqlite3 data/subscriptions.db ".backup data/backup.db"
```
Ежедневный бэкап через cron (Приложение В.6 ТЗ):
```
0 4 * * * cd /opt/rw-monitor && sqlite3 data/subscriptions.db ".backup data/backup-$(date +\%F).db"
```

## Логи
- Внутри контейнера: `/app/logs/rw-monitor.log` (ротация 5 МБ × 5), смонтирован в
  `./logs` на хосте.
- `docker compose logs -f` — stdout контейнера.

## Разработка и тесты
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pytest
python -m pytest tests/
```
Парсеры и логика мониторинга тестируются на fixtures без сети.

## Структура
```
bot/            # пакет бота: main, handlers, monitor, rw_api, models, texts, config
fixtures/       # примеры ответов портала pass.rw.by (этап 0)
docs/DATA_SOURCE.md  # описание эндпоинтов портала
tests/          # тесты парсеров и мониторинга
```

## Этические/правовые ограничения
Агент не имитирует приложение БЖД, не обходит капчи/антибот, не массово опрашивает
портал; хранит данные пользователей только локально на VPS. Подробнее — Приложение Г ТЗ.