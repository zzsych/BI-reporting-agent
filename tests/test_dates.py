"""Tests for as-of date windows (last month / last N months / last quarter)."""

import pytest

from dates import format_windows, last_month, last_n_months, last_quarter


class TestLastMonth:
    def test_mid_year(self) -> None:
        assert last_month("2026-11-30") == {"start": "2026-10-01", "end": "2026-10-31"}

    def test_january_crosses_year(self) -> None:
        assert last_month("2026-01-15") == {"start": "2025-12-01", "end": "2025-12-31"}

    def test_first_of_month(self) -> None:
        # Current month is still March; previous complete month is February.
        assert last_month("2026-03-01") == {"start": "2026-02-01", "end": "2026-02-28"}

    def test_leap_february(self) -> None:
        assert last_month("2024-03-10") == {"start": "2024-02-01", "end": "2024-02-29"}


class TestLastNMonths:
    def test_last_three_mid_year(self) -> None:
        # Current month Nov → Aug, Sep, Oct.
        assert last_n_months("2026-11-30", 3) == {
            "start": "2026-08-01",
            "end": "2026-10-31",
        }

    def test_last_one_equals_last_month(self) -> None:
        assert last_n_months("2026-11-30", 1) == last_month("2026-11-30")

    def test_crosses_year(self) -> None:
        # Current month Jan → previous 3 months are Oct, Nov, Dec of prior year.
        assert last_n_months("2026-01-15", 3) == {
            "start": "2025-10-01",
            "end": "2025-12-31",
        }

    def test_rejects_non_positive_n(self) -> None:
        with pytest.raises(ValueError, match="n must be"):
            last_n_months("2026-11-30", 0)


class TestLastQuarter:
    def test_in_q4_previous_is_q3(self) -> None:
        assert last_quarter("2026-11-30") == {"start": "2026-07-01", "end": "2026-09-30"}

    def test_in_q1_previous_is_q4_prior_year(self) -> None:
        assert last_quarter("2026-02-01") == {"start": "2025-10-01", "end": "2025-12-31"}

    def test_first_day_of_q2(self) -> None:
        assert last_quarter("2026-04-01") == {"start": "2026-01-01", "end": "2026-03-31"}

    def test_last_day_of_q3(self) -> None:
        assert last_quarter("2026-09-30") == {"start": "2026-04-01", "end": "2026-06-30"}


class TestFormatWindows:
    def test_includes_as_of_and_common_windows(self) -> None:
        text = format_windows("2026-11-30")
        assert "as-of 2026-11-30" in text
        assert "last month: 2026-10-01 to 2026-10-31" in text
        assert "last quarter: 2026-07-01 to 2026-09-30" in text
        assert "last 3 months: 2026-08-01 to 2026-10-31" in text
        assert "last 6 months:" in text
        assert "last 12 months:" in text

    def test_invalid_as_of_raises(self) -> None:
        with pytest.raises(ValueError):
            format_windows("not-a-date")
