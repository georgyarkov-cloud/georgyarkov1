"""Журнал: подробно в файл logs/prime.log, коротко на экран.

В каждой строке файла есть время, поэтому по журналу видно, когда
сломался сервер и какие дни не загрузились. Пароли сюда не попадают:
тексты ошибок баз проходят через db.hide_secrets().
"""

import logging
from pathlib import Path


def setup_logging(path: str = "logs/prime.log") -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)

    to_file = logging.FileHandler(path, encoding="utf-8")
    to_file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))

    to_screen = logging.StreamHandler()
    to_screen.setFormatter(logging.Formatter("%(levelname)s %(message)s"))

    logging.basicConfig(level=logging.INFO, handlers=[to_file, to_screen], force=True)

    # Библиотеки под капотом requests и clickhouse-connect на подробных
    # уровнях пишут адреса запросов. Оставляем от них только предупреждения.
    for noisy in ("urllib3", "clickhouse_connect"):
        logging.getLogger(noisy).setLevel(logging.WARNING)