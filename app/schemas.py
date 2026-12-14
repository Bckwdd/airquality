from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.domain import Channel, EstimateStatus, Method


class ChannelReading(BaseModel):
    value: float
    measured_at: datetime
    received_at: datetime
    age_minutes: float
    is_fresh: bool


class StationResponse(BaseModel):
    dev_eui: str
    name: str
    latitude: float
    longitude: float
    channels: dict[Channel, ChannelReading | None]


class MeasurementResponse(BaseModel):
    measured_at: datetime
    received_at: datetime
    pm1: float | None
    pm25: float | None
    pm10: float | None
    temperature: float | None
    humidity: float | None


class StationMeasurementsResponse(BaseModel):
    dev_eui: str
    available_at: datetime
    from_time: datetime
    to_time: datetime
    measurements: list[MeasurementResponse]


class BoundsResponse(BaseModel):
    min_latitude: float
    min_longitude: float
    max_latitude: float
    max_longitude: float


class GridGeometryResponse(BaseModel):
    rows: int
    columns: int
    step_m: float
    origin_latitude: float
    origin_longitude: float


class GridCellResponse(BaseModel):
    latitude: float
    longitude: float
    value: float | None
    status: EstimateStatus
    station_count: int
    effective_station_count: float | None
    weighted_age_minutes: float | None
    candidate_count: int


class MapResponse(BaseModel):
    evaluated_at: datetime
    channel: Channel
    unit: str
    method: Method
    bounds: BoundsResponse
    geometry: GridGeometryResponse
    max_age_minutes: float
    values: list[GridCellResponse]


class ConfigResponse(BaseModel):
    time_step_minutes: int
    bounds: BoundsResponse

