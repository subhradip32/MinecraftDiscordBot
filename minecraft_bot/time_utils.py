from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone


IST = timezone(timedelta(hours=5, minutes=30), name="IST")


def format_ist(value: datetime) -> str:
    """Format an aware datetime as a human-readable Indian Standard Time value."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(IST).strftime("%d %b %Y, %I:%M:%S %p IST")
