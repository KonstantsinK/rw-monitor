"""Цикл опроса портала, глобальный rate limiter и backoff.

Реализуется на этапе 4:
- APScheduler-задачи опроса подписок;
- глобальный лимит «не чаще 1 запроса в RATE_LIMIT_SECONDS»;
- экспоненциальный backoff при 403/429/5xx;
- состояния подписки (SCHEDULE_NOT_YET / NO_SEATS / SEATS_AVAILABLE / ...).
"""