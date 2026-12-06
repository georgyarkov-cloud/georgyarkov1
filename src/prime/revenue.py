"""Дневная выручка за неделю: один и тот же расчёт в PostgreSQL и ClickHouse.

Все показатели считает сама база, в Python приезжают готовые 7 строк
(или меньше, если в какой-то день платежей не было). Дни — по UTC.
Границы недели передаются параметрами, а не вставляются в текст SQL.
"""

from dataclasses import dataclass
from datetime import date, datetime

from prime.week import Week


@dataclass(frozen=True)
class DayRevenue:
    """Одна строка отчёта о выручке."""

    day: date
    attempts: int  # все попытки оплаты за день
    successful: int  # из них со status = 'success'
    revenue_kopecks: int  # сумма успешных платежей в копейках


# Выручка в копейках — целое число. Его можно сравнивать между базами
# точно, без ошибок округления, как у дробных рублей.
POSTGRES_SQL = """
SELECT (paid_at AT TIME ZONE 'UTC')::date                AS day,
       count(*)                                         AS attempts,
       count(*) FILTER (WHERE status = 'success')       AS successful,
       coalesce(round(sum(amount) FILTER (WHERE status = 'success') * 100), 0)::bigint
                                                        AS revenue_kopecks
FROM prime.payments
WHERE paid_at >= :start
  AND paid_at <  :end
GROUP BY 1
ORDER BY 1
"""

# toDate(paid_at, 'UTC') — дата по UTC, какой бы часовой пояс ни стоял
# у колонки или сервера. Параметр {start:DateTime('UTC')} сервер читает
# как время UTC.
CLICKHOUSE_SQL = """
SELECT toDate(paid_at, 'UTC')                                  AS day,
       count()                                                 AS attempts,
       countIf(status = 'success')                             AS successful,
       toInt64(round(sumIf(amount, status = 'success') * 100)) AS revenue_kopecks
FROM prime.payments
WHERE paid_at >= {start:DateTime('UTC')}
  AND paid_at <  {end:DateTime('UTC')}
GROUP BY day
ORDER BY day
"""


def fetch_postgres(connection, week: Week) -> list[tuple]:
    """Выполнить запрос в PostgreSQL и получить все строки.

    connection — открытое соединение SQLAlchemy (engine.connect()).
    """
    from sqlalchemy import text

    result = connection.execute(text(POSTGRES_SQL), {"start": week.start, "end": week.end})
    return result.fetchall()


def fetch_clickhouse(client, week: Week) -> list[tuple]:
    """Выполнить запрос в ClickHouse и получить все строки.

    Границы передаём строкой «ГГГГ-ММ-ДД ЧЧ:ММ:СС» по UTC. Объект datetime
    с часовым поясом драйвер сам перевёл бы в пояс сервера, и тогда
    при сервере не в UTC граница сдвинулась бы на несколько часов.
    """
    params = {
        "start": week.start.strftime("%Y-%m-%d %H:%M:%S"),
        "end": week.end.strftime("%Y-%m-%d %H:%M:%S"),
    }
    return client.query(CLICKHOUSE_SQL, parameters=params).result_rows


def _as_date(value) -> date:
    """Дата из ответа базы: драйверы возвращают date или datetime."""
    if isinstance(value, datetime):
        return value.date()
    return value


def fill_week(rows: list[tuple], week: Week) -> list[DayRevenue]:
    """Ровно семь строк по порядку дней; за день без платежей — нули."""
    by_day = {_as_date(row[0]): row for row in rows}
    filled = []
    for day in week.days:
        row = by_day.get(day)
        if row is None:
            filled.append(DayRevenue(day, 0, 0, 0))
        else:
            filled.append(DayRevenue(day, int(row[1]), int(row[2]), int(row[3])))
    return filled


class RevenueMismatch(Exception):
    """Базы посчитали по-разному: в тексте — дата и расходящийся показатель."""


def compare(first: list[DayRevenue], second: list[DayRevenue], names=("PostgreSQL", "ClickHouse")) -> None:
    """Сверить три показателя по каждой дате.

    На первом расхождении — исключение с датой; дальше сравнение не идёт.
    """
    for a, b in zip(first, second, strict=True):
        for field in ("attempts", "successful", "revenue_kopecks"):
            value_a, value_b = getattr(a, field), getattr(b, field)
            if value_a != value_b:
                raise RevenueMismatch(
                    f"{a.day}: {field} не совпадает — {names[0]} {value_a}, {names[1]} {value_b}"
                )