"""Deterministic attendance dates for tests.

Weekly sheets are Monday–Friday of the week that contains the requested date.
A record dated Saturday or Sunday is a real service date, but it is not a
weekly-grid column. Tests that assert Mon–Fri marks must use a weekday
service date. These helpers do not freeze the process clock.
"""

from datetime import date, timedelta

from django.utils import timezone

from portal.report_sheets import _weekday_monday


# Fixed calendar fixtures so weekend, week, month, and year edges do not
# depend on whenever CI happens to run.
MONDAY = date(2026, 12, 14)
TUESDAY = date(2026, 12, 15)
WEDNESDAY = date(2026, 12, 16)
THURSDAY = date(2026, 12, 17)
FRIDAY = date(2026, 12, 18)
SATURDAY = date(2026, 12, 19)
SUNDAY = date(2026, 12, 20)
NEXT_MONDAY = date(2026, 12, 21)
MONTH_END_THURSDAY = date(2026, 12, 31)
YEAR_START_FRIDAY = date(2027, 1, 1)
YEAR_START_SATURDAY = date(2027, 1, 2)


def weekday_service_date(anchor=None):
    """Mon–Fri date in the same week as `anchor` (clock today if omitted).

    Saturday and Sunday map to that week's Friday so weekly-column tests stay
    on the grid without pinning every run to Monday.
    """
    day = anchor or timezone.localdate()
    if day.weekday() < 5:
        return day
    return _weekday_monday(day) + timedelta(days=4)


def weekdays_of(anchor):
    monday = _weekday_monday(anchor)
    return [monday + timedelta(days=offset) for offset in range(5)]


def weekday_column_index(service_date):
    """0=Monday … 4=Friday. Weekend dates are not weekly columns."""
    if service_date.weekday() > 4:
        raise ValueError(f"{service_date.isoformat()} is not a Monday–Friday weekly column")
    return service_date.weekday()
