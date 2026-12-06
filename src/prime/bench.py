"""Сравнение PostgreSQL и ClickHouse: время запроса и пик памяти клиента.

Каждая база меряется в отдельном процессе Python. run_benchmark() запускает
этот же файл дважды как подпроцесс:

    python -m prime.bench --engine postgres   --variant 55 --repeats 5
    python -m prime.bench --engine clickhouse --variant 55 --repeats 5

Подпроцесс подключается, делает один прогревочный запрос, потом repeats
замеров и печатает результат одной строкой JSON. Если мерить обе базы
в одном процессе, драйвер, загруженный первым, попадёт в пик памяти второго.
"""

import argparse
import json
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone

from prime.db import clickhouse_client, hide_secrets, load_settings, postgres_engine, server_addresses
from prime.revenue import fetch_clickhouse, fetch_postgres, fill_week
from prime.week import Week, week_for_variant

ENGINES = {"postgres": "PostgreSQL", "clickhouse": "ClickHouse"}


def peak_mib() -> float:
    """Пик резидентной памяти текущего процесса за всё время его работы, МиБ."""
    if sys.platform == "win32":
        import psutil

        return psutil.Process().memory_info().peak_wset / 2**20

    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (2**20 if sys.platform == "darwin" else 2**10)


def measure(engine: str, week: Week, repeats: int) -> dict:
    """Замер в текущем процессе: прогрев, затем repeats повторов."""
    load_settings()
    if engine == "postgres":
        connection = postgres_engine().connect()

        def run():
            return fetch_postgres(connection, week)
    else:
        client = clickhouse_client()

        def run():
            return fetch_clickhouse(client, week)

    run()  # прогрев: соединение, TLS, кэши сервера; в замер не идёт

    times_ms = []
    rows = []
    for _ in range(repeats):
        started = time.perf_counter()
        rows = run()  # SQL отправлен, все строки получены в Python
        times_ms.append((time.perf_counter() - started) * 1000)

    days = fill_week(rows, week)
    return {
        "engine": engine,
        "times_ms": [round(t, 1) for t in times_ms],
        "median_ms": round(statistics.median(times_ms), 1),
        "peak_mib": round(peak_mib(), 1),
        "days": [[str(d.day), d.attempts, d.successful, d.revenue_kopecks] for d in days],
    }


def run_benchmark(variant: int, repeats: int) -> str:
    """Запустить замер каждой базы в своём процессе и собрать таблицу Markdown."""
    week = week_for_variant(variant)
    started_at = datetime.now(timezone.utc)
    results = {}
    for engine in ENGINES:
        command = [sys.executable, "-m", "prime.bench", "--engine", engine,
                   "--variant", str(variant), "--repeats", str(repeats)]
        process = subprocess.run(command, capture_output=True, text=True)
        if process.returncode != 0:
            raise RuntimeError(f"{ENGINES[engine]}: замер не удался. {process.stderr.strip()}")
        results[engine] = json.loads(process.stdout.strip().splitlines()[-1])

    same = results["postgres"]["days"] == results["clickhouse"]["days"]
    load_settings()
    lines = [
        f"## PostgreSQL против ClickHouse: вариант {variant}",
        "",
        f"- Период данных: {week.first_day} — {week.last_day} (UTC), запрос дневной выручки из отчёта",
        f"- Повторов: {repeats} после одного прогревочного запроса; время — от отправки SQL "
        "до получения всех строк в Python",
        f"- Где запускали Python: {platform.platform()}, Python {platform.python_version()}",
        f"- Где находились базы: {server_addresses()}",
        f"- Когда: {started_at:%Y-%m-%d %H:%M} UTC",
        "",
        "| Хранилище | Время каждого повтора, мс | Медиана, мс | Пик памяти клиента, МиБ |",
        "|---|---|---:|---:|",
    ]
    for engine, name in ENGINES.items():
        r = results[engine]
        each = ", ".join(f"{t:.1f}" for t in r["times_ms"])
        lines.append(f"| {name} | {each} | {r['median_ms']:.1f} | {r['peak_mib']:.1f} |")
    lines += [
        "",
        f"Ответы двух баз по всем 7 дням {'совпадают' if same else 'НЕ совпадают'}.",
        "Пик памяти — максимальный RSS процесса Python вместе с драйвером; "
        "память сервера базы он не показывает.",
    ]
    return "\n".join(lines) + "\n"


def _child_main() -> None:
    """Точка входа подпроцесса: один движок, результат — JSON в stdout."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=list(ENGINES), required=True)
    parser.add_argument("--variant", type=int, required=True)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    try:
        result = measure(args.engine, week_for_variant(args.variant), args.repeats)
    except Exception as error:  # ошибку — без паролей
        print(hide_secrets(f"{type(error).__name__}: {error}"), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result))


if __name__ == "__main__":
    _child_main()