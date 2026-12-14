from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime
from typing import Any

from app.database import Database
from app.domain import Measurement
from app.repositories.measurements import MeasurementRepository
from app.repositories.stations import StationRepository
from app.time_utils import ensure_utc, unix_timestamp_to_utc


logger = logging.getLogger(__name__)
DEV_EUI_PATTERN = re.compile(r"^[0-9a-f]{16}$")
MEASUREMENT_FIELDS = ("pm1", "pm25", "pm10", "temperature", "humidity")


class PayloadValidationError(ValueError):
    pass


def _optional_number(payload: dict[str, Any], field: str) -> float | None:
    value = payload.get(field)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PayloadValidationError(f"{field} must be numeric or null")
    number = float(value)
    if not math.isfinite(number):
        raise PayloadValidationError(f"{field} must be finite")
    return number


class MeasurementIngestionService:
    def __init__(self, database: Database) -> None:
        self._database = database

    def ingest_json(self, raw_payload: bytes, received_at: datetime) -> bool:
        try:
            decoded = json.loads(raw_payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PayloadValidationError("MQTT payload is not valid UTF-8 JSON") from exc
        return self.ingest(decoded, received_at)

    def ingest(self, envelope: object, received_at: datetime) -> bool:
        try:
            received_at = ensure_utc(received_at)
        except ValueError as exc:
            raise PayloadValidationError("Backend receipt time must contain a UTC offset") from exc
        measurement = self._parse(envelope, received_at)
        with self._database.write_connection() as connection:
            if not StationRepository.exists(connection, measurement.dev_eui):
                raise PayloadValidationError(
                    f"Station {measurement.dev_eui} is not registered"
                )
            inserted = MeasurementRepository.insert(connection, measurement)
            if inserted:
                return True

            existing = MeasurementRepository.get_by_identity(
                connection, measurement.dev_eui, measurement.measured_at
            )
            if existing is None:
                raise RuntimeError("Measurement uniqueness conflict could not be resolved")
            if self._values(existing) != self._values(measurement):
                logger.error(
                    "Conflicting duplicate measurement rejected",
                    extra={
                        "dev_eui": measurement.dev_eui,
                        "measured_at": measurement.measured_at.isoformat(),
                    },
                )
            else:
                logger.info(
                    "Duplicate measurement ignored",
                    extra={
                        "dev_eui": measurement.dev_eui,
                        "measured_at": measurement.measured_at.isoformat(),
                    },
                )
            return False

    @staticmethod
    def _parse(
        envelope: object,
        received_at: datetime,
    ) -> Measurement:
        if not isinstance(envelope, dict):
            raise PayloadValidationError("ChirpStack envelope must be an object")
        device_info = envelope.get("deviceInfo")
        payload = envelope.get("object")
        if not isinstance(device_info, dict) or not isinstance(payload, dict):
            raise PayloadValidationError("deviceInfo and object are required")

        dev_eui = str(device_info.get("devEui", "")).strip().lower()
        if not DEV_EUI_PATTERN.fullmatch(dev_eui):
            raise PayloadValidationError("deviceInfo.devEui must contain 16 hex digits")

        try:
            measured_at = unix_timestamp_to_utc(payload.get("timestamp"))
        except (ValueError, TypeError, OverflowError, OSError) as exc:
            raise PayloadValidationError("object.timestamp is invalid") from exc
        if measured_at > received_at:
            raise PayloadValidationError("Measurement time is later than backend receipt time")

        values = {field: _optional_number(payload, field) for field in MEASUREMENT_FIELDS}
        if all(value is None for value in values.values()):
            raise PayloadValidationError("At least one measurement channel is required")

        for field in ("pm1", "pm25", "pm10"):
            value = values[field]
            if value is not None and value < 0:
                raise PayloadValidationError(f"{field} cannot be negative")
        humidity = values["humidity"]
        if humidity is not None and not 0 <= humidity <= 100:
            raise PayloadValidationError("humidity must be between 0 and 100")

        ordered_pm = [values[field] for field in ("pm1", "pm25", "pm10")]
        present_pm = [value for value in ordered_pm if value is not None]
        if any(left > right for left, right in zip(present_pm, present_pm[1:])):
            raise PayloadValidationError("Expected pm1 <= pm25 <= pm10")

        return Measurement(
            id=None,
            dev_eui=dev_eui,
            measured_at=measured_at,
            received_at=received_at,
            pm1=values["pm1"],
            pm25=values["pm25"],
            pm10=values["pm10"],
            temperature=values["temperature"],
            humidity=values["humidity"],
        )

    @staticmethod
    def _values(measurement: Measurement) -> tuple[float | None, ...]:
        return tuple(getattr(measurement, field) for field in MEASUREMENT_FIELDS)

