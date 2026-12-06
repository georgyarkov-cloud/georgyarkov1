"""Неделя и валюта варианта ДЗ-4.

У варианта 1 неделя начинается 7 апреля 2025 года, каждый следующий номер
сдвигает начало на день. Валюты USD, CNY и JPY чередуются по кругу.
Это та же формула, что в SQL-запросе из задания, только на Python:
номер варианта передаётся параметром, и при проверке можно взять другую неделю.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

VARIANT_1_FIRST_DAY = date(2025, 4, 7)
CURRENCIES = ("USD", "CNY", "JPY")
DAYS_IN_REPORT = 7


@dataclass(frozen=True)
class Week:
    """Семь дней отчёта и валюта для пересчёта."""

    variant: int
    first_day: date
    currency: str

    @property
    def days(self) -> list[date]:
        """Все семь дней по порядку."""
        return [self.first_day + timedelta(days=i) for i in range(DAYS_IN_REPORT)]

    @property
    def last_day(self) -> date:
        return self.days[-1]

    @property
    def start(self) -> datetime:
        """Начало периода: полночь первого дня по UTC, включительно."""
        return datetime.combine(self.first_day, time(0), tzinfo=timezone.utc)

    @property
    def end(self) -> datetime:
        """Конец периода: полночь дня после последнего по UTC, исключительно."""
        return self.start + timedelta(days=DAYS_IN_REPORT)


def week_for_variant(variant: int) -> Week:
    """Неделя и валюта по номеру варианта."""
    if variant < 1:
        raise ValueError("Номер варианта начинается с 1")
    return Week(
        variant=variant,
        first_day=VARIANT_1_FIRST_DAY + timedelta(days=variant - 1),
        currency=CURRENCIES[(variant - 1) % len(CURRENCIES)],
    )