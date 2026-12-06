"""Calendar windows derived only from --as-of (never the system clock).

Reporting conventions (brief §5.2 / catalogue):
- Time windows apply to visit_date.
- "Last month" = previous complete calendar month.
- "Last N months" = the N complete calendar months before the month that contains as-of
  (the current month is excluded).
- "Last quarter" = previous complete calendar quarter.
"""

from __future__ import annotations

import datetime as dt
from calendar import monthrange
from typing import TypedDict


class DateWindow(TypedDict):
    """Inclusive start/end dates for a reporting window, as YYYY-MM-DD strings."""

    start: str
    end: str


def _parse_as_of(as_of: str) -> dt.date:
    """Parse YYYY-MM-DD; raise ValueError if invalid."""
    return dt.date.fromisoformat(as_of)


def _month_start(year: int, month: int) -> dt.date:
    return dt.date(year, month, 1)


def _month_end(year: int, month: int) -> dt.date:
    return dt.date(year, month, monthrange(year, month)[1])


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """Shift a (year, month) by ``delta`` months (negative = earlier)."""
    idx = year * 12 + (month - 1) + delta
    return idx // 12, idx % 12 + 1


def last_month(as_of: str) -> DateWindow:
    """Previous complete calendar month relative to ``as_of``.

    Args:
        as_of: Reference date YYYY-MM-DD ("today").

    Returns:
        Inclusive start/end of that month.
    """
    d = _parse_as_of(as_of)
    y, m = _shift_month(d.year, d.month, -1)
    return {"start": _month_start(y, m).isoformat(), "end": _month_end(y, m).isoformat()}


def last_n_months(as_of: str, n: int) -> DateWindow:
    """The N complete calendar months before the month that contains ``as_of``.

    Args:
        as_of: Reference date YYYY-MM-DD ("today").
        n: Number of full months (must be >= 1).

    Returns:
        Inclusive start of the earliest of those months through end of the latest.

    Raises:
        ValueError: If ``n`` < 1.
    """
    if n < 1:
        raise ValueError(f"n must be >= 1, got {n}")
    d = _parse_as_of(as_of)
    end_y, end_m = _shift_month(d.year, d.month, -1)
    start_y, start_m = _shift_month(d.year, d.month, -n)
    return {
        "start": _month_start(start_y, start_m).isoformat(),
        "end": _month_end(end_y, end_m).isoformat(),
    }


def last_quarter(as_of: str) -> DateWindow:
    """Previous complete calendar quarter relative to ``as_of``.

    Quarters: Q1=Jan–Mar, Q2=Apr–Jun, Q3=Jul–Sep, Q4=Oct–Dec.

    Args:
        as_of: Reference date YYYY-MM-DD ("today").

    Returns:
        Inclusive start/end of that quarter.
    """
    d = _parse_as_of(as_of)
    current_q = (d.month - 1) // 3  # 0..3
    if current_q == 0:
        # Previous quarter is Q4 of the prior year.
        start = dt.date(d.year - 1, 10, 1)
        end = dt.date(d.year - 1, 12, 31)
    else:
        start_month = (current_q - 1) * 3 + 1
        start = dt.date(d.year, start_month, 1)
        end_month = start_month + 2
        end = _month_end(d.year, end_month)
    return {"start": start.isoformat(), "end": end.isoformat()}


def format_windows(as_of: str, n_values: tuple[int, ...] = (3, 6, 12)) -> str:
    """Render precomputed windows for the system prompt.

    Args:
        as_of: Reference date YYYY-MM-DD.
        n_values: "Last N months" sizes to include (defaults cover common asks).

    Returns:
        Multi-line text the LLM can copy dates from without calendar arithmetic.
    """
    lm = last_month(as_of)
    lq = last_quarter(as_of)
    lines = [
        f"Precomputed visit_date windows (inclusive) for as-of {as_of}:",
        f"- last month: {lm['start']} to {lm['end']}",
        f"- last quarter: {lq['start']} to {lq['end']}",
    ]
    for n in n_values:
        w = last_n_months(as_of, n)
        lines.append(f"- last {n} months: {w['start']} to {w['end']}")
    return "\n".join(lines)
