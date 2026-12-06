"""Подключения к PostgreSQL и ClickHouse.

Логины и пароли читаются из .env и нигде не печатаются. Перед записью
ошибки в журнал её текст проходит через hide_secrets().

Драйверы импортируются внутри функций, а не в начале файла. Замер памяти
(bench.py) запускает каждую базу в своём процессе Python, и процесс
PostgreSQL не должен загружать драйвер ClickHouse, а процесс ClickHouse —
SQLAlchemy и psycopg. Иначе чужой драйвер попадёт в пик памяти.
"""

import os
from urllib.parse import urlsplit

from dotenv import find_dotenv, load_dotenv


def load_settings() -> None:
    """Прочитать .env. Файл ищется вверх от текущей папки."""
    load_dotenv(find_dotenv(usecwd=True))


def setting(name: str) -> str:
    """Значение настройки из .env; понятная ошибка, если её нет."""
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(
            f"В .env нет настройки {name}. Скопируйте .env.example в .env "
            "и впишите значения, которые бот курса присылает по команде /db."
        )
    return value


def postgres_engine():
    """Движок SQLAlchemy для учебного PostgreSQL."""
    from sqlalchemy import create_engine

    return create_engine(setting("PRIME_DSN"))


def clickhouse_client():
    """Клиент ClickHouse. Порт — числом, TLS включён (secure=True)."""
    import clickhouse_connect

    return clickhouse_connect.get_client(
        host=setting("CH_HOST"),
        port=int(setting("CH_PORT")),
        username=setting("CH_USER"),
        password=setting("CH_PASSWORD"),
        database=os.environ.get("CH_DATABASE") or "default",
        secure=os.environ.get("CH_SECURE", "1") != "0",
    )


def hide_secrets(text: str) -> str:
    """Заменить пароли в тексте (например, в сообщении об ошибке) на ***."""
    secrets = [os.environ.get("CH_PASSWORD", "")]
    try:
        secrets.append(urlsplit(os.environ.get("PRIME_DSN", "")).password or "")
    except ValueError:
        pass
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


def server_addresses() -> str:
    """Где находятся базы: адреса серверов без логинов и паролей."""
    parts = []
    try:
        pg = urlsplit(os.environ.get("PRIME_DSN", ""))
        if pg.hostname:
            parts.append(f"PostgreSQL {pg.hostname}:{pg.port}")
    except ValueError:
        pass
    if os.environ.get("CH_HOST"):
        parts.append(f"ClickHouse {os.environ['CH_HOST']}:{os.environ.get('CH_PORT', '')}")
    return ", ".join(parts)