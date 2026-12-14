from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parents[1] / ".env")


PM_CHANNELS = ("pm1", "pm25", "pm10")
CHANNELS = (*PM_CHANNELS, "temperature", "humidity")


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default

    normalized = value.strip().lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    raise ValueError(f"{name} must be 'true' or 'false'")


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value is not None else default


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    return float(value) if value is not None else default


def _channel_values(prefix: str, default: float) -> dict[str, float]:
    return {
        channel: _env_float(f"AIR_{prefix}_{channel.upper()}", default)
        for channel in CHANNELS
    }


def _pm_values(prefix: str, default: float) -> dict[str, float]:
    return {
        channel: _env_float(f"AIR_{prefix}_{channel.upper()}", default)
        for channel in PM_CHANNELS
    }


@dataclass(frozen=True, slots=True)
class StationSeed:
    dev_eui: str
    name: str
    latitude: float
    longitude: float


@dataclass(frozen=True, slots=True)
class MqttSettings:
    enabled: bool
    host: str
    port: int
    username: str | None
    password: str | None
    topic: str
    client_id: str
    keepalive: int
    tls: bool


@dataclass(frozen=True, slots=True)
class GridSettings:
    min_latitude: float
    min_longitude: float
    max_latitude: float
    max_longitude: float
    step_m: float
    max_points: int


@dataclass(frozen=True, slots=True)
class AlgorithmSettings:
    power: float
    radius_km: float
    minimum_stations: int
    history_window_minutes: float
    maximum_interval_minutes: float
    maximum_intervals: int
    minimum_intervals: int
    max_age_minutes: dict[str, float] = field(repr=False)
    lambda_zero: dict[str, float] = field(repr=False)
    lambda_minimum: dict[str, float] = field(repr=False)
    lambda_maximum: dict[str, float] = field(repr=False)
    reference_rate: dict[str, float] = field(repr=False)


@dataclass(frozen=True, slots=True)
class Settings:
    database_path: Path
    api_prefix: str
    time_step_minutes: int
    history_max_days: int
    history_max_rows: int
    mqtt: MqttSettings
    grid: GridSettings
    algorithm: AlgorithmSettings
    stations: tuple[StationSeed, ...]


def _station_seeds() -> tuple[StationSeed, ...]:
    raw = os.getenv("AIR_STATIONS_JSON", "[]")
    parsed: Any = json.loads(raw)
    if not isinstance(parsed, list):
        raise ValueError("AIR_STATIONS_JSON must contain a JSON array")

    stations: list[StationSeed] = []
    for item in parsed:
        if not isinstance(item, dict):
            raise ValueError("Each station seed must be a JSON object")
        stations.append(
            StationSeed(
                dev_eui=str(item["dev_eui"]).strip().lower(),
                name=str(item["name"]).strip(),
                latitude=float(item["latitude"]),
                longitude=float(item["longitude"]),
            )
        )
    return tuple(stations)


def _validate(settings: Settings) -> Settings:
    grid = settings.grid
    algorithm = settings.algorithm
    if settings.time_step_minutes <= 0:
        raise ValueError("Time step must be positive")
    if settings.history_max_days <= 0 or settings.history_max_rows <= 0:
        raise ValueError("History limits must be positive")
    if not 1 <= settings.mqtt.port <= 65535 or settings.mqtt.keepalive <= 0:
        raise ValueError("MQTT port or keepalive is invalid")
    if not (-90 <= grid.min_latitude < grid.max_latitude <= 90):
        raise ValueError("Invalid latitude bounds")
    if not (-180 <= grid.min_longitude < grid.max_longitude <= 180):
        raise ValueError("Invalid longitude bounds")
    if grid.step_m <= 0 or grid.max_points <= 0:
        raise ValueError("Grid step and maximum point count must be positive")
    if algorithm.power <= 0 or algorithm.radius_km <= 0:
        raise ValueError("IDW power and search radius must be positive")
    if algorithm.minimum_stations < 1:
        raise ValueError("Minimum station count must be at least one")
    if not 1 <= algorithm.minimum_intervals <= algorithm.maximum_intervals:
        raise ValueError("Adaptive interval limits are inconsistent")
    if algorithm.history_window_minutes <= 0 or algorithm.maximum_interval_minutes <= 0:
        raise ValueError("Adaptive history limits must be positive")
    for channel in CHANNELS:
        if algorithm.max_age_minutes[channel] <= 0:
            raise ValueError(f"Maximum age for {channel} must be positive")
    for channel in PM_CHANNELS:
        minimum = algorithm.lambda_minimum[channel]
        base = algorithm.lambda_zero[channel]
        maximum = algorithm.lambda_maximum[channel]
        if not 0 < minimum <= base <= maximum:
            raise ValueError(f"Lambda limits for {channel} are inconsistent")
        if algorithm.reference_rate[channel] <= 0:
            raise ValueError(f"Reference rate for {channel} must be positive")
    seen_dev_euis: set[str] = set()
    for station in settings.stations:
        if not re.fullmatch(r"[0-9a-f]{16}", station.dev_eui):
            raise ValueError(f"Invalid station DevEUI: {station.dev_eui}")
        if station.dev_eui in seen_dev_euis:
            raise ValueError(f"Duplicate station DevEUI: {station.dev_eui}")
        if not station.name:
            raise ValueError(f"Station {station.dev_eui} must have a name")
        if not -90 <= station.latitude <= 90 or not -180 <= station.longitude <= 180:
            raise ValueError(f"Invalid coordinates for station {station.dev_eui}")
        seen_dev_euis.add(station.dev_eui)
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    database_path = Path(os.getenv("AIR_DATABASE_PATH", "air_quality.sqlite3")).expanduser()
    settings = Settings(
        database_path=database_path,
        api_prefix=os.getenv("AIR_API_PREFIX", "/api").rstrip("/"),
        time_step_minutes=_env_int("AIR_TIME_STEP_MINUTES", 1),
        history_max_days=_env_int("AIR_HISTORY_MAX_DAYS", 31),
        history_max_rows=_env_int("AIR_HISTORY_MAX_ROWS", 10_000),
        mqtt=MqttSettings(
            enabled=_env_bool("AIR_MQTT_ENABLED", True),
            host=os.getenv("AIR_MQTT_HOST", "localhost"),
            port=_env_int("AIR_MQTT_PORT", 1883),
            username=os.getenv("AIR_MQTT_USERNAME"),
            password=os.getenv("AIR_MQTT_PASSWORD"),
            topic=os.getenv("AIR_MQTT_TOPIC", "application/+/device/+/event/up"),
            client_id=os.getenv("AIR_MQTT_CLIENT_ID", "air-quality-backend"),
            keepalive=_env_int("AIR_MQTT_KEEPALIVE", 60),
            tls=_env_bool("AIR_MQTT_TLS", False),
        ),
        grid=GridSettings(
            min_latitude=_env_float("AIR_GRID_MIN_LATITUDE", 50.213611),
            min_longitude=_env_float("AIR_GRID_MIN_LONGITUDE", 30.239444),
            max_latitude=_env_float("AIR_GRID_MAX_LATITUDE", 50.591111),
            max_longitude=_env_float("AIR_GRID_MAX_LONGITUDE", 30.600000),
            step_m=_env_float("AIR_GRID_STEP_M", 250.0),
            max_points=_env_int("AIR_GRID_MAX_POINTS", 20_000),
        ),
        algorithm=AlgorithmSettings(
            power=_env_float("AIR_IDW_POWER", 2.0),
            radius_km=_env_float("AIR_RADIUS_KM", 3.0),
            minimum_stations=_env_int("AIR_MINIMUM_STATIONS", 3),
            history_window_minutes=_env_float("AIR_HISTORY_WINDOW_MINUTES", 40.0),
            maximum_interval_minutes=_env_float("AIR_MAXIMUM_INTERVAL_MINUTES", 20.0),
            maximum_intervals=_env_int("AIR_MAXIMUM_INTERVALS", 10),
            minimum_intervals=_env_int("AIR_MINIMUM_INTERVALS", 2),
            max_age_minutes=_channel_values("MAX_AGE_MINUTES", 60.0),
            lambda_zero=_pm_values("LAMBDA_ZERO", 0.02),
            lambda_minimum=_pm_values("LAMBDA_MINIMUM", 0.005),
            lambda_maximum=_pm_values("LAMBDA_MAXIMUM", 0.08),
            reference_rate=_pm_values("REFERENCE_RATE", 0.5),
        ),
        stations=_station_seeds(),
    )
    return _validate(settings)

