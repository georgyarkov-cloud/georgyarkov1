"""Командная строка: uv run prime <команда>.

    uv run prime report --variant 55   недельный отчёт: выручка + курсы ЦБ
    uv run prime bench  --variant 55   сравнение PostgreSQL и ClickHouse
"""

import argparse
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from prime import bench, report
from prime.db import clickhouse_client, hide_secrets, load_settings, postgres_engine
from prime.log import setup_logging
from prime.rates_store import DEFAULT_PATH, RateStore
from prime.revenue import RevenueMismatch, compare, fetch_clickhouse, fetch_postgres, fill_week
from prime.week import Week, week_for_variant

log = logging.getLogger("prime")


def _revenue_from(source: str, week: Week):
    """Выручка из одной базы; при сбое — запись в журнал и None."""
    try:
        if source == "postgres":
            with postgres_engine().connect() as connection:
                rows = fetch_postgres(connection, week)
        else:
            rows = fetch_clickhouse(clickhouse_client(), week)
        return fill_week(rows, week)
    except Exception as error:
        name = bench.ENGINES[source]
        log.error(
            "%s недоступен (%s UTC): %s",
            name,
            datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            hide_secrets(f"{type(error).__name__}: {error}"),
        )
        return None


def run_report(variant: int, source: str, rates_db: Path, out: Path | None) -> int:
    week = week_for_variant(variant)
    log.info("Вариант %d: %s — %s, валюта %s", variant, week.first_day, week.last_day, week.currency)

    sources = ["postgres", "clickhouse"] if source == "both" else [source]
    revenue = {name: _revenue_from(name, week) for name in sources}
    available = {name: days for name, days in revenue.items() if days is not None}
    if not available:
        log.error("Ни одна база не ответила — отчёт построить не из чего")
        return 1

    if len(available) == 2:
        try:
            compare(available["postgres"], available["clickhouse"])
        except RevenueMismatch as error:
            log.error("Базы разошлись, сравнение остановлено. %s", error)
            return 2
        source_note = "PostgreSQL и ClickHouse, совпадают по всем 7 дням"
    else:
        only = next(iter(available))
        source_note = f"только {bench.ENGINES[only]}"
        if source == "both":
            source_note += " (вторая база не ответила, сверка не выполнена)"
    days = next(iter(available.values()))

    store = RateStore(rates_db)
    rows, results = report.prepare_report(days, week, store)
    requests_made = sum(r.requests_made for r in results)
    log.info(
        "Запросов к ЦБ: %d (дней без курса в базе: %d). Записей в базе курсов: %d",
        requests_made, len(results), store.count(),
    )

    text = report.to_markdown(rows, week, source_note)
    print()
    print(text)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        log.info("Отчёт сохранён в %s", out)
    return 0


def run_bench(variant: int, repeats: int, out: Path | None) -> int:
    if repeats < 3:
        log.error("Нужно минимум 3 повтора")
        return 1
    try:
        text = bench.run_benchmark(variant, repeats)
    except RuntimeError as error:
        log.error("%s", error)
        return 1
    print()
    print(text)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        log.info("Замер сохранён в %s", out)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="prime", description="Мониторинг ПРАЙМ: утренняя выручка")
    commands = parser.add_subparsers(dest="command", required=True)

    p_report = commands.add_parser("report", help="недельный отчёт: выручка из баз и курсы ЦБ")
    p_report.add_argument("--variant", type=int, required=True, help="номер варианта ДЗ")
    p_report.add_argument("--source", choices=["both", "postgres", "clickhouse"], default="both",
                          help="откуда брать выручку (по умолчанию обе базы со сверкой)")
    p_report.add_argument("--rates-db", type=Path, default=DEFAULT_PATH,
                          help=f"файл локальной базы курсов (по умолчанию {DEFAULT_PATH})")
    p_report.add_argument("--out", type=Path, help="сохранить отчёт в файл Markdown")

    p_bench = commands.add_parser("bench", help="время и память: PostgreSQL против ClickHouse")
    p_bench.add_argument("--variant", type=int, required=True, help="номер варианта ДЗ")
    p_bench.add_argument("--repeats", type=int, default=5, help="число замеров после прогрева (от 3)")
    p_bench.add_argument("--out", type=Path, help="сохранить таблицу в файл Markdown")

    args = parser.parse_args()
    load_settings()
    setup_logging()

    if args.command == "report":
        code = run_report(args.variant, args.source, args.rates_db, args.out)
    else:
        code = run_bench(args.variant, args.repeats, args.out)
    sys.exit(code)