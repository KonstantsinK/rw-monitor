"""Чтение конфигурации из .env (pydantic-settings).

Поля соответствуют разделу 8 ТЗ v2.1 (см. .env.example).
"""

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки сервиса. Значения берутся из переменных окружения и файла .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Telegram
    bot_token: str
    allowed_user_ids: list[int]

    # Мониторинг
    poll_interval_seconds: int = 90
    rate_limit_seconds: float = 5.0
    notification_cooldown_minutes: int = 30
    max_requests_per_hour: int = 120

    # Общее
    tz: str = "Europe/Minsk"
    sqlite_path: str = "data/subscriptions.db"
    log_level: str = "INFO"

    @field_validator("allowed_user_ids", mode="before")
    @classmethod
    def _parse_allowed_ids(cls, value: object) -> object:
        """ALLOWED_USER_IDS задаётся строкой через запятую, напр. '123,456'.

        Одиночный id тоже допустим: как '123', так и целое число 123
        (pydantic-settings JSON-декодирует строку из одного числа в int).
        """
        if isinstance(value, int):
            return [value]
        if isinstance(value, str):
            return [int(part) for part in value.split(",") if part.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    """Возвращает синглтон настроек (файл .env читается один раз)."""
    return Settings()


settings = get_settings()