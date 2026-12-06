"""Курс Банка России на дату: запрос с тайм-аутом и повторами, разбор XML.

Какие сбои повторяем, а какие нет:
  * нет ответа за TIMEOUT_SECONDS, оборвалась связь, код 429 или 5xx —
    сервер может ожить, поэтому пауза и повтор; всего до MAX_ATTEMPTS
    попыток на дату, включая первую;
  * 403 и другие 4xx — сервер отказал, повтор даст тот же ответ,
    поэтому хватает одного запроса;
  * пришёл код 200, но в ответе нет нужной валюты или это не XML —
    повтор тоже не поможет, курс не сохраняем.
"""

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from time import sleep

import requests

URL = "https://www.cbr.ru/scripts/XML_daily.asp"
TIMEOUT_SECONDS = 10
MAX_ATTEMPTS = 3  # включая первую попытку
PAUSES_SECONDS = (1, 2)  # пауза перед второй и третьей попыткой
HEADERS = {"User-Agent": "prime-monitor (HSE course project)"}

# Сетевые сбои, после которых есть смысл повторить запрос.
NETWORK_ERRORS = (
    requests.ConnectionError,  # не удалось соединиться или связь оборвалась
    requests.Timeout,  # сервер не успел ответить
    requests.exceptions.ChunkedEncodingError,  # ответ оборвался на середине
)

log = logging.getLogger("prime.cbr")


@dataclass(frozen=True)
class Rate:
    """Курс одной валюты на один день запроса."""

    request_date: date  # день, за который спрашивали
    currency: str  # USD, CNY, JPY
    rate_date: date  # дата курса из атрибута Date ответа ЦБ
    rub_per_unit: Decimal  # сколько рублей стоит ОДНА единица валюты


@dataclass(frozen=True)
class FetchResult:
    """Итог загрузки курса за один день."""

    day: date
    rate: Rate | None  # None — курс получить не удалось
    requests_made: int  # сколько раз обратились к ЦБ
    error: str = ""  # причина, если курса нет


def _retry_helps(status_code: int) -> bool:
    """Повторяем только 429 (просят подождать) и 5xx (сбой на сервере)."""
    return status_code == 429 or status_code >= 500


def _number(text: str | None) -> Decimal:
    """Число из XML ЦБ: дробная часть отделена запятой."""
    if not text:
        raise ValueError("пустое число")
    return Decimal(text.strip().replace(",", "."))


def parse_rate(content: bytes, day: date, currency: str) -> Rate:
    """Найти курс валюты в ответе ЦБ.

    Парсеру отдаём байты, а не текст: кодировку windows-1251 он прочитает
    сам из первой строки ответа.
    """
    try:
        root = ET.fromstring(content)
    except ET.ParseError as error:
        raise ValueError(f"ответ не похож на XML ({error})") from None

    date_text = root.get("Date")
    if not date_text:
        raise ValueError("в ответе нет даты курса")
    rate_date = datetime.strptime(date_text, "%d.%m.%Y").date()

    for valute in root.iter("Valute"):
        if valute.findtext("CharCode") != currency:
            continue
        unit_rate = valute.findtext("VunitRate")
        if unit_rate:
            rub_per_unit = _number(unit_rate)
        else:  # в старых ответах VunitRate нет: считаем Value / Nominal
            rub_per_unit = _number(valute.findtext("Value")) / _number(valute.findtext("Nominal"))
        return Rate(day, currency, rate_date, rub_per_unit)

    raise ValueError(f"в ответе нет валюты {currency}")


def fetch_rate(day: date, currency: str) -> FetchResult:
    """Запросить курс за один день, повторяя только там, где это может помочь."""
    params = {"date_req": day.strftime("%d/%m/%Y")}
    error = ""

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = requests.get(URL, params=params, headers=HEADERS, timeout=TIMEOUT_SECONDS)
        except NETWORK_ERRORS as exc:
            error = f"нет ответа ({type(exc).__name__})"
        else:
            if response.status_code == 200:
                try:
                    return FetchResult(day, parse_rate(response.content, day, currency), attempt)
                except ValueError as exc:
                    return FetchResult(day, None, attempt, f"некорректный ответ: {exc}")

            error = f"код {response.status_code}"
            if not _retry_helps(response.status_code):
                return FetchResult(day, None, attempt, f"{error}, сервер отказал, повтор не поможет")

        if attempt < MAX_ATTEMPTS:
            pause = PAUSES_SECONDS[attempt - 1]
            log.warning("ЦБ, %s: попытка %d — %s, повтор через %d с", day, attempt, error, pause)
            sleep(pause)

    return FetchResult(day, None, MAX_ATTEMPTS, f"{error} после {MAX_ATTEMPTS} попыток")