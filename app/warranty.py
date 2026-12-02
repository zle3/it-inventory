"""Warranty urgency: one place that owns the color thresholds for Device.warranty_end.

Thresholds count whole days left (warranty_end - today), not calendar months:
  red     expired, or 0..30 days left        ("1 month" = 30 days)
  yellow  31..365 days left                  ("1 year" = 365 days)
  green   more than 365 days left
  none    no warranty_end: neutral, no color
Templates use the warranty_pill macro (_macros.html), which calls warranty_info() via a Jinja global.
"""
from datetime import date
from typing import NamedTuple

MONTH_DAYS = 30
YEAR_DAYS = 365


class WarrantyInfo(NamedTuple):
    level: str   # "red" | "yellow" | "green" | "none"
    days: int | None  # days left; negative once expired; None without a date
    short: str   # visible label next to the date
    title: str   # longer description (tooltip)


def today() -> date:
    """Today's date. Tests monkeypatch this (or pass today= explicitly)."""
    return date.today()


def _days(n: int) -> str:
    return f"{n} day{'' if n == 1 else 's'}"


def warranty_info(end: date | None, today_: date | None = None) -> WarrantyInfo:
    if end is None:
        return WarrantyInfo("none", None, "", "No warranty end date")
    left = (end - (today_ or today())).days
    if left < 0:
        return WarrantyInfo("red", left, "Expired", f"Warranty expired {_days(-left)} ago")
    if left == 0:
        return WarrantyInfo("red", 0, "Ends today", "Warranty ends today")
    if left <= MONTH_DAYS:
        return WarrantyInfo("red", left, f"{_days(left)} left", f"Less than 1 month: {_days(left)} left")
    if left <= YEAR_DAYS:
        return WarrantyInfo("yellow", left, "< 1 year", f"Less than 1 year: {_days(left)} left")
    return WarrantyInfo("green", left, "> 1 year", f"More than 1 year: {_days(left)} left")
