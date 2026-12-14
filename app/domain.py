from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Channel(StrEnum):
    PM1 = "pm1"
    PM25 = "pm25"
    PM10 = "pm10"
    TEMPERATURE = "temperature"
    HUMIDITY = "humidity"

    @property
    def is_pm(self) -> bool:
        return self in {self.PM1, self.PM25, self.PM10}

    @property
    def unit(self) -> str:
        return {
            self.PM1: "µg/m³",
            self.PM25: "µg/m³",
            self.PM10: "µg/m³",
            self.TEMPERATURE: "°C",
            self.HUMIDITY: "% RH",
        }[self]


class Method(StrEnum):
    IDW = "idw"
    ST_IDW = "st_idw"
    ADAPTIVE = "adaptive"


class EstimateStatus(StrEnum):
    INTERPOLATED = "interpolated"
    DIRECT = "direct"
    INSUFFICIENT_DATA = "insufficient_data"


@dataclass(frozen=True, slots=True)
class Station:
    dev_eui: str
    name: str
    latitude: float
    longitude: float


@dataclass(frozen=True, slots=True)
class Measurement:
    id: int | None
    dev_eui: str
    measured_at: datetime
    received_at: datetime
    pm1: float | None
    pm25: float | None
    pm10: float | None
    temperature: float | None
    humidity: float | None

    def value_for(self, channel: Channel) -> float | None:
        return getattr(self, channel.value)


@dataclass(frozen=True, slots=True)
class Candidate:
    dev_eui: str
    value: float
    distance_km: float
    age_minutes: float
    temporal_lambda: float | None = None


@dataclass(frozen=True, slots=True)
class Estimate:
    status: EstimateStatus
    value: float | None
    station_count: int
    effective_station_count: float | None
    weighted_age_minutes: float | None
    candidate_count: int

