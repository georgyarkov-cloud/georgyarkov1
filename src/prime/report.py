"""Недельный отчёт: выручка из баз плюс курс ЦБ.

Главное правило: рублёвая выручка в отчёте есть всегда. Если курса за день
нет, валютная сумма остаётся пустой, а в примечании стоит причина.
"""

import logging
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from prime import cbr
from prime.cbr import FetchResult, Rate
from prime.rates_store import RateStore
from prime.revenue import DayRevenue
from prime.week import Week

log = logging.getLogger("prime.report")

CENT = Decimal("0.01")


@dataclass(frozen=True)
class ReportRow:
    """Строка отчёта: рублёвые показатели и пересчёт в валюту."""

    day: date
    attempts: int
    successful: int
    revenue_kopecks: int
    currency: str
    rate_date: date | None  # дата курса по данным ЦБ
    rub_per_unit: Decimal | None  # рублей за одну единицу валюты
    revenue_currency: Decimal | None  # выручка в валюте; None — курса нет
    note: str = ""


def update_rates(store: RateStore, currency: str, days: list[date]) -> list[FetchResult]:
    """Запросить у ЦБ только те дни, которых ещё нет в локальной базе."""
    already_saved = store.load(currency, days)
    missing = [day for day in days if day not in already_saved]

    results = []
    for day in missing:
        result = cbr.fetch_rate(day, currency)
        if result.rate is not None:
            store.save(result.rate)
        else:
            log.error(
                "ЦБ, %s: курс %s не получен — %s (запросов: %d)",
                day, currency, result.error, result.requests_made,
            )
        results.append(result)
    return results


def to_currency(revenue_kopecks: int, rub_per_unit: Decimal) -> Decimal:
    """revenue_kopecks / 100 / курс, до двух знаков."""
    return (Decimal(revenue_kopecks) / 100 / rub_per_unit).quantize(CENT, rounding=ROUND_HALF_UP)


def build_rows(
    revenue: list[DayRevenue],
    currency: str,
    rates: dict[date, Rate],
    failures: dict[date, str],
) -> list[ReportRow]:
    """Соединить выручку с курсами по дню запроса."""
    rows = []
    for day in revenue:
        rate = rates.get(day.day)
        if rate is None:
            reason = failures.get(day.day, "курса нет в локальной базе")
            rows.append(ReportRow(
                day.day, day.attempts, day.successful, day.revenue_kopecks, currency,
                rate_date=None, rub_per_unit=None, revenue_currency=None,
                note=f"курс недоступен: {reason}",
            ))
        else:
            rows.append(ReportRow(
                day.day, day.attempts, day.successful, day.revenue_kopecks, currency,
                rate_date=rate.rate_date,
                rub_per_unit=rate.rub_per_unit,
                revenue_currency=to_currency(day.revenue_kopecks, rate.rub_per_unit),
            ))
    return rows


def prepare_report(
    revenue: list[DayRevenue], week: Week, store: RateStore
) -> tuple[list[ReportRow], list[FetchResult]]:
    """Догрузить недостающие курсы и собрать строки отчёта.

    Возвращает строки отчёта и итоги обращений к ЦБ за этот запуск.
    """
    results = update_rates(store, week.currency, week.days)
    failures = {result.day: result.error for result in results if result.rate is None}
    rates = store.load(week.currency, week.days)
    return build_rows(revenue, week.currency, rates, failures), results


def _cell(value) -> str:
    return "" if value is None else str(value)


def to_markdown(rows: list[ReportRow], week: Week, source_note: str) -> str:
    """Отчёт таблицей Markdown — её можно вставить в HW4.md."""
    code = week.currency.lower()
    lines = [
        f"## Утренняя выручка ПРАЙМ: вариант {week.variant}",
        "",
        f"- Неделя: {week.first_day} — {week.last_day}, дни по UTC "
        f"(с {week.start:%Y-%m-%d %H:%M} включительно до {week.end:%Y-%m-%d %H:%M} UTC исключительно)",
        f"- Валюта: {week.currency}; курс — рублей за 1 {week.currency} (VunitRate ЦБ)",
        f"- Выручка: {source_note}",
        "",
        f"| day | attempts | successful | revenue_kopecks | revenue_rub | currency | rate_date "
        f"| rub_per_unit | revenue_{code} | note |",
        "|---|---:|---:|---:|---:|---|---|---:|---:|---|",
    ]
    for row in rows:
        revenue_rub = (Decimal(row.revenue_kopecks) / 100).quantize(CENT)
        lines.append(
            f"| {row.day} | {row.attempts} | {row.successful} | {row.revenue_kopecks} | {revenue_rub} "
            f"| {row.currency} | {_cell(row.rate_date)} | {_cell(row.rub_per_unit)} "
            f"| {_cell(row.revenue_currency)} | {row.note} |"
        )
    return "\n".join(lines) + "\n"