"""Time helpers.

Timestamps are always `YYYY-MM-DDTHH:MM:SS+06:00` (whole seconds, Dhaka time).
`ts` is strictly increasing with `seq`, so it defines both event order and the
windows that features measure over. `received_at` is never used for anything.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

#: Dhaka standard time offset.
DHAKA = timezone = __import__("datetime").timezone(timedelta(hours=6))

_TIMESTAMP_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\+06:00$"
)

_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def parse_timestamp(value: object) -> datetime | None:
    """Parse a `YYYY-MM-DDTHH:MM:SS+06:00` timestamp.

    Returns None when the value is not a well-formed timestamp, which the
    validator reports as INVALID_FIELD.
    """
    if not isinstance(value, str):
        return None
    m = _TIMESTAMP_RE.match(value)
    if not m:
        return None
    y, mo, d, h, mi, s = (int(g) for g in m.groups())
    try:
        return datetime(y, mo, d, h, mi, s, tzinfo=DHAKA)
    except ValueError:
        return None


def parse_date(value: object) -> date | None:
    """Parse a `YYYY-MM-DD` date (e.g. `counterparty.first_seen`)."""
    if not isinstance(value, str):
        return None
    m = _DATE_RE.match(value)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def dhaka_hour(ts: datetime) -> int:
    """The hour a clock in Dhaka showed (0-23) when the event happened."""
    return ts.hour


def whole_minutes_between(earlier: datetime, later: datetime) -> int:
    """Whole minutes from `earlier` to `later`, rounded down.

    Both ends are in Dhaka time. Timestamps carry whole seconds, so a 15-minute
    gap from 23:05:00 to 23:20:00 is exactly 15.
    """
    return int((later - earlier).total_seconds() // 60)


def calendar_days_between(earlier: date, later: datetime) -> int:
    """How many days ago, counted on a Dhaka calendar.

    "How many days ago, counted on a calendar in Dhaka, the customer first paid
    this payee." - the day boundary is the Dhaka calendar day, not 24 hours.
    """
    later_day = later.astimezone(DHAKA).date()
    return (later_day - earlier).days


def in_window(event_ts: datetime, now_ts: datetime, window_minutes: int) -> bool:
    """Is `event_ts` inside [now_ts - window, now_ts]? Both ends included."""
    if event_ts > now_ts:
        return False
    return event_ts >= now_ts - timedelta(minutes=window_minutes)
