"""Неделя варианта, дозаполнение пустых дней и сверка двух баз."""

from datetime import date, datetime, timezone

import pytest

from prime.revenue import DayRevenue, RevenueMismatch, compare, fill_week
from prime.week import week_for_variant


def test_variant_3_matches_example_from_assignment():
    week = week_for_variant(3)  # в задании: 9–15 апреля, JPY
    assert (week.first_day, week.last_day, week.currency) == (date(2025, 4, 9), date(2025, 4, 15), "JPY")


def test_variant_55_boundaries_in_utc():
    week = week_for_variant(55)
    assert (week.first_day, week.last_day, week.currency) == (date(2025, 5, 31), date(2025, 6, 6), "USD")
    assert week.start == datetime(2025, 5, 31, tzinfo=timezone.utc)  # включительно
    assert week.end == datetime(2025, 6, 7, tzinfo=timezone.utc)  # исключительно


def test_day_without_payments_gets_zeros():
    week = week_for_variant(55)
    rows = [(date(2025, 5, 31), 10, 9, 179100), (date(2025, 6, 2), 5, 5, 99500)]
    filled = fill_week(rows, week)
    assert [d.day for d in filled] == week.days  # семь строк по порядку
    assert filled[1] == DayRevenue(date(2025, 6, 1), 0, 0, 0)
    assert filled[2].revenue_kopecks == 99500


def test_mismatch_names_the_date_and_stops():
    week = week_for_variant(55)
    pg = [DayRevenue(day, 10, 9, 1000) for day in week.days]
    ch = list(pg)
    ch[2] = DayRevenue(week.days[2], 10, 8, 1000)  # первое расхождение — 2 июня
    ch[4] = DayRevenue(week.days[4], 99, 9, 1000)  # до этого сравнение не дойдёт
    with pytest.raises(RevenueMismatch, match="2025-06-02: successful"):
        compare(pg, ch)


def test_equal_results_pass():
    week = week_for_variant(55)
    rows = [DayRevenue(day, 10, 9, 1000) for day in week.days]
    compare(rows, list(rows))