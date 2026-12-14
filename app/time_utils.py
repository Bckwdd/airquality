from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException, status


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A UTC offset is required")
    return value.astimezone(UTC)


def evaluation_time(value: datetime | None) -> datetime:
    now = utc_now()
    if value is None:
        return now
    try:
        at = ensure_utc(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Datetime values must contain a UTC offset",
        ) from exc
    if at > now:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Future evaluation times are not allowed",
        )
    return at


def utc_parameter(value: datetime, name: str) -> datetime:
    try:
        return ensure_utc(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{name} must contain a UTC offset",
        ) from exc


def to_db_timestamp(value: datetime) -> str:
    return ensure_utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def from_db_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def unix_timestamp_to_utc(value: object) -> datetime:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("timestamp must be a Unix timestamp")
    return datetime.fromtimestamp(float(value), tz=UTC)

