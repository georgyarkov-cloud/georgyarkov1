"""Проверки загрузки курсов ЦБ из задания (раздел 3) и разбора ответа.

Сайт ЦБ подменён: фикстура requests_mock из библиотеки requests-mock
перехватывает все запросы, сделанные через requests, и настоящий ЦБ тесты
не трогают. Паузы между повторами тоже подменены, чтобы тесты шли быстро,
а мы видели, какие паузы были бы.

Выручка в тестах выдуманная: проверяется логика курсов, базы не нужны.
"""

from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import requests

from prime import cbr
from prime.rates_store import RateStore
from prime.report import prepare_report, to_currency
from prime.revenue import DayRevenue
from prime.week import week_for_variant

WEEK = week_for_variant(55)  # 31.05–06.06.2025, USD
CHOSEN_DAY = date(2025, 6, 3)  # день, на котором «ломаем» ЦБ
USD_RATE = Decimal("80.1234")  # выдуманный курс

REVENUE = [
    DayRevenue(day, attempts=50 + i, successful=45 + i, revenue_kopecks=1_000_000 + i * 10_000)
    for i, day in enumerate(WEEK.days)
]


def cbr_answer(rate_date: date) -> bytes:
    """Ответ в формате ЦБ: кодировка windows-1251, запятая в числах."""
    usd = str(USD_RATE).replace(".", ",")
    xml = (
        '<?xml version="1.0" encoding="windows-1251"?>'
        f'<ValCurs Date="{rate_date:%d.%m.%Y}" name="Foreign Currency Market">'
        '<Valute ID="R01235"><NumCode>840</NumCode><CharCode>USD</CharCode><Nominal>1</Nominal>'
        f"<Name>Доллар США</Name><Value>{usd}</Value><VunitRate>{usd}</VunitRate></Valute>"
        "</ValCurs>"
    )
    return xml.encode("windows-1251")


def rate_date_for(day: date) -> date:
    """В воскресенье подменный ЦБ, как настоящий, отдаёт курс с датой субботы."""
    return day - timedelta(days=1) if day.weekday() == 6 else day


class FakeCbr:
    """Подменный сайт ЦБ: считает запросы по дням и умеет «сломать» один день."""

    def __init__(self, requests_mock, fail_day: date | None = None, fail_status: int | None = None):
        self.calls: Counter[date] = Counter()
        self.fail_day = fail_day
        self.fail_status = fail_status
        # Новая регистрация того же адреса заменяет прежнюю: так «чиним» ЦБ.
        requests_mock.get(cbr.URL, content=self._answer)

    def _answer(self, request, context) -> bytes:
        day = datetime.strptime(request.qs["date_req"][0], "%d/%m/%Y").date()
        self.calls[day] += 1
        if day == self.fail_day:
            context.status_code = self.fail_status
            return b"Service Unavailable" if self.fail_status == 503 else b"Forbidden"
        return cbr_answer(rate_date_for(day))

    @property
    def total(self) -> int:
        return sum(self.calls.values())


@pytest.fixture
def pauses(monkeypatch) -> list[int]:
    """Вместо настоящего sleep() записываем, сколько секунд ждали бы."""
    recorded: list[int] = []
    monkeypatch.setattr(cbr, "sleep", recorded.append)
    return recorded


def by_day(rows):
    return {row.day: row for row in rows}


def assert_rubles_for_all_days(rows) -> None:
    """Рублёвые показатели есть за все 7 дней, что бы ни случилось с курсами."""
    assert [row.day for row in rows] == WEEK.days
    assert [row.revenue_kopecks for row in rows] == [day.revenue_kopecks for day in REVENUE]


# --- Четыре ситуации из задания ---------------------------------------------


def test_1_503_leaves_one_gap_and_all_rubles(requests_mock, pauses, tmp_path):
    store = RateStore(tmp_path / "rates.sqlite3")  # пустая база курсов
    fake = FakeCbr(requests_mock, fail_day=CHOSEN_DAY, fail_status=503)

    rows, _ = prepare_report(REVENUE, WEEK, store)

    assert fake.calls[CHOSEN_DAY] == 3  # три попытки, включая первую
    assert all(fake.calls[day] == 1 for day in WEEK.days if day != CHOSEN_DAY)
    assert pauses == [1, 2]  # пауза перед второй и третьей попыткой
    assert_rubles_for_all_days(rows)
    gaps = [row for row in rows if row.revenue_currency is None]
    assert [row.day for row in gaps] == [CHOSEN_DAY]  # один пропуск курса
    assert "503" in gaps[0].note
    assert store.count() == 6


def test_2_after_recovery_only_missing_day_is_requested(requests_mock, pauses, tmp_path):
    store = RateStore(tmp_path / "rates.sqlite3")
    FakeCbr(requests_mock, fail_day=CHOSEN_DAY, fail_status=503)
    prepare_report(REVENUE, WEEK, store)  # ситуация 1

    fake = FakeCbr(requests_mock)  # ЦБ снова отвечает, база та же
    rows, _ = prepare_report(REVENUE, WEEK, store)

    assert dict(fake.calls) == {CHOSEN_DAY: 1}  # только пропущенный день
    row = by_day(rows)[CHOSEN_DAY]
    assert row.revenue_currency == to_currency(row.revenue_kopecks, USD_RATE)
    assert row.note == ""
    assert store.count() == 7


def test_3_rerun_makes_no_requests(requests_mock, pauses, tmp_path):
    store = RateStore(tmp_path / "rates.sqlite3")
    FakeCbr(requests_mock, fail_day=CHOSEN_DAY, fail_status=503)
    prepare_report(REVENUE, WEEK, store)  # ситуация 1
    FakeCbr(requests_mock)
    first, _ = prepare_report(REVENUE, WEEK, store)  # ситуация 2

    fake = FakeCbr(requests_mock)
    second, results = prepare_report(REVENUE, WEEK, store)  # ещё раз

    assert fake.total == 0  # к ЦБ не обращались
    assert results == []
    assert second == first  # отчёт прежний
    assert store.count() == 7  # записей прежнее число, дублей нет


def test_4_403_one_request_and_rubles_stay(requests_mock, pauses, tmp_path):
    store = RateStore(tmp_path / "new-rates.sqlite3")  # новая тестовая база
    fake = FakeCbr(requests_mock, fail_day=CHOSEN_DAY, fail_status=403)

    rows, _ = prepare_report(REVENUE, WEEK, store)

    assert fake.calls[CHOSEN_DAY] == 1  # отказ в доступе не повторяем
    assert pauses == []
    assert_rubles_for_all_days(rows)
    row = by_day(rows)[CHOSEN_DAY]
    assert row.revenue_currency is None
    assert "403" in row.note
    assert store.count() == 6


# --- Остальное поведение загрузчика -------------------------------------------


def test_sunday_keeps_saturday_rate_date(requests_mock, pauses, tmp_path):
    FakeCbr(requests_mock)
    rows, _ = prepare_report(REVENUE, WEEK, RateStore(tmp_path / "rates.sqlite3"))
    sunday = by_day(rows)[date(2025, 6, 1)]
    assert sunday.rate_date == date(2025, 5, 31)  # день запроса и дата курса разные


def test_timeout_is_retried(requests_mock, pauses):
    requests_mock.get(cbr.URL, [
        {"exc": requests.exceptions.ConnectTimeout},  # первая попытка: тайм-аут
        {"content": cbr_answer(CHOSEN_DAY)},  # вторая: нормальный ответ
    ])
    result = cbr.fetch_rate(CHOSEN_DAY, "USD")
    assert result.rate is not None
    assert result.requests_made == 2
    assert pauses == [1]


def test_429_is_retried_404_is_not(requests_mock, pauses):
    requests_mock.get(cbr.URL, [{"status_code": 429}, {"content": cbr_answer(CHOSEN_DAY)}])
    assert cbr.fetch_rate(CHOSEN_DAY, "USD").requests_made == 2

    requests_mock.get(cbr.URL, status_code=404)
    result = cbr.fetch_rate(CHOSEN_DAY, "USD")
    assert (result.rate, result.requests_made) == (None, 1)


def test_real_cbr_answer_is_parsed():
    """Настоящий ответ ЦБ за 03.06.2025, сохранённый в tests/fixtures."""
    content = (Path(__file__).parent / "fixtures" / "cbr_03-06-2025.xml").read_bytes()
    usd = cbr.parse_rate(content, date(2025, 6, 3), "USD")
    jpy = cbr.parse_rate(content, date(2025, 6, 3), "JPY")
    assert usd.rate_date == date(2025, 6, 3)
    assert usd.rub_per_unit == Decimal("79.1285")  # то же значение, что в отчёте
    assert 0 < jpy.rub_per_unit < 1  # иены у ЦБ за 100 штук, VunitRate — за одну


def test_value_divided_by_nominal_when_no_vunitrate():
    xml = (
        '<?xml version="1.0" encoding="windows-1251"?><ValCurs Date="21.08.2026">'
        "<Valute><CharCode>JPY</CharCode><Nominal>100</Nominal><Value>52,6165</Value></Valute>"
        "</ValCurs>"
    ).encode("windows-1251")
    assert cbr.parse_rate(xml, date(2026, 8, 21), "JPY").rub_per_unit == Decimal("0.526165")


def test_missing_currency_is_not_saved(requests_mock, pauses, tmp_path):
    requests_mock.get(cbr.URL, content=cbr_answer(CHOSEN_DAY))  # в ответе только USD
    result = cbr.fetch_rate(CHOSEN_DAY, "CNY")
    assert result.rate is None
    assert "CNY" in result.error
    assert result.requests_made == 1


def test_currency_amount_rounded_to_cents():
    # 10 000,00 ₽ / 80,1234 = 124,8074...
    assert to_currency(1_000_000, Decimal("80.1234")) == Decimal("124.81")