"""Локальная база курсов ЦБ: файл SQLite data/rates.sqlite3.

Ключ записи — день запроса и валюта. Повторная запись того же дня
не добавляет строку, а обновляет существующую, поэтому дублей не бывает.
Обе даты хранятся отдельно: в воскресенье request_date = воскресенье,
а rate_date может оказаться субботой — ЦБ по выходным курс не меняет.

Папка data/ и файлы *.sqlite3 закрыты в .gitignore.
"""

import sqlite3
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from prime.cbr import Rate

DEFAULT_PATH = Path("data/rates.sqlite3")

SCHEMA = """
CREATE TABLE IF NOT EXISTS cbr_rates (
    request_date TEXT NOT NULL,  -- день, за который спрашивали, ГГГГ-ММ-ДД
    currency     TEXT NOT NULL,  -- USD, CNY, JPY
    rate_date    TEXT NOT NULL,  -- дата курса из атрибута Date ответа ЦБ
    rub_per_unit TEXT NOT NULL,  -- рублей за одну единицу; текстом, чтобы не терять знаки
    loaded_at    TEXT NOT NULL,  -- когда записали, UTC
    PRIMARY KEY (request_date, currency)
)
"""


class RateStore:
    """Курсы, которые уже получены от ЦБ."""

    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.execute(SCHEMA)
        return connection

    def load(self, currency: str, days: list[date]) -> dict[date, Rate]:
        """Сохранённые курсы за эти дни: {день запроса: курс}."""
        placeholders = ", ".join("?" for _ in days)
        query = f"""
            SELECT request_date, rate_date, rub_per_unit
            FROM cbr_rates
            WHERE currency = ? AND request_date IN ({placeholders})
        """
        # Знаки «?» заполняет SQLite; в f-строке только их количество.
        with closing(self._connect()) as connection:
            rows = connection.execute(query, [currency, *(day.isoformat() for day in days)]).fetchall()
        return {
            date.fromisoformat(request_date): Rate(
                request_date=date.fromisoformat(request_date),
                currency=currency,
                rate_date=date.fromisoformat(rate_date),
                rub_per_unit=Decimal(rub_per_unit),
            )
            for request_date, rate_date, rub_per_unit in rows
        }

    def save(self, rate: Rate) -> None:
        """Записать курс. Если день уже есть — обновить, а не дописать вторую строку."""
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO cbr_rates (request_date, currency, rate_date, rub_per_unit, loaded_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (request_date, currency) DO UPDATE SET
                    rate_date    = excluded.rate_date,
                    rub_per_unit = excluded.rub_per_unit,
                    loaded_at    = excluded.loaded_at
                """,
                (
                    rate.request_date.isoformat(),
                    rate.currency,
                    rate.rate_date.isoformat(),
                    str(rate.rub_per_unit),
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )

    def count(self) -> int:
        """Сколько всего записей в базе курсов."""
        with closing(self._connect()) as connection:
            return connection.execute("SELECT count(*) FROM cbr_rates").fetchone()[0]