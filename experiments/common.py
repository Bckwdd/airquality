from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from math import hypot
from pathlib import Path
from typing import Iterable

from app.config import AlgorithmSettings
from app.domain import Channel, Method, Station
from app.services.projection import LocalMetricProjection


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SQL_PATH = ROOT / "experiments" / "sql" / "appendix_a_full_flow.sql"
DEFAULT_RESULTS_DIRECTORY = ROOT / "experiments" / "output"
DEFAULT_PARAMETERS_PATH = DEFAULT_RESULTS_DIRECTORY / "selected_parameters.json"

CHANNELS = (Channel.PM25,)
METHODS = (Method.IDW, Method.ST_IDW, Method.ADAPTIVE)
EXPERIMENT_START = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
EXPERIMENT_END = datetime(2026, 12, 1, 23, 55, tzinfo=UTC)
MEASUREMENT_STEP = timedelta(minutes=5)
RECEIPT_DELAY = timedelta(seconds=10)


def algorithm_settings(parameters_path: Path) -> AlgorithmSettings:
    payload = json.loads(parameters_path.read_text(encoding="utf-8"))
    missing_channels = [
        channel.value for channel in CHANNELS if channel.value not in payload
    ]
    if missing_channels:
        raise ValueError(
            "Selected parameter file is missing channels: "
            + ", ".join(missing_channels)
        )

    selected = {channel.value: payload[channel.value] for channel in CHANNELS}
    shared_names = (
        "history_window_minutes",
        "maximum_intervals",
        "maximum_interval_minutes",
        "minimum_intervals",
    )
    shared: dict[str, float | int] = {}
    for name in shared_names:
        values = {selected[channel.value][name] for channel in CHANNELS}
        if len(values) != 1:
            raise ValueError(f"{name} must be shared by all channels")
        shared[name] = values.pop()

    max_age = {
        Channel.PM25.value: 60.0,
        Channel.TEMPERATURE.value: 60.0,
        Channel.HUMIDITY.value: 60.0,
    }
    lambda_zero = {
        channel.value: float(selected[channel.value]["lambda_zero"])
        for channel in CHANNELS
    }
    lambda_minimum = {
        channel.value: float(selected[channel.value]["lambda_minimum"])
        for channel in CHANNELS
    }
    lambda_maximum = {
        channel.value: float(selected[channel.value]["lambda_maximum"])
        for channel in CHANNELS
    }
    reference_rate = {
        channel.value: float(selected[channel.value]["reference_rate"])
        for channel in CHANNELS
    }
    for channel in CHANNELS:
        name = channel.value
        if not 0 < lambda_minimum[name] <= lambda_zero[name] <= lambda_maximum[name]:
            raise ValueError(f"Invalid lambda limits for {name}")
        if reference_rate[name] <= 0:
            raise ValueError(f"Invalid reference rate for {name}")

    history_window_minutes = float(shared["history_window_minutes"])
    maximum_interval_minutes = float(shared["maximum_interval_minutes"])
    maximum_intervals = int(shared["maximum_intervals"])
    minimum_intervals = int(shared["minimum_intervals"])
    if history_window_minutes <= 0 or maximum_interval_minutes <= 0:
        raise ValueError("Selected history limits must be positive")
    if not 1 <= minimum_intervals <= maximum_intervals:
        raise ValueError("Selected interval counts are inconsistent")

    return AlgorithmSettings(
        power=2.0,
        radius_km=3.0,
        minimum_stations=3,
        history_window_minutes=history_window_minutes,
        maximum_interval_minutes=maximum_interval_minutes,
        maximum_intervals=maximum_intervals,
        minimum_intervals=minimum_intervals,
        max_age_minutes=max_age,
        lambda_zero=lambda_zero,
        lambda_minimum=lambda_minimum,
        lambda_maximum=lambda_maximum,
        reference_rate=reference_rate,
    )


def build_database(database_path: Path, sql_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    script = sql_path.read_text(encoding="utf-8")
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(script)
    finally:
        connection.close()


def connect(database_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def time_points(
    start: datetime,
    end: datetime,
    step: timedelta = MEASUREMENT_STEP,
) -> Iterable[datetime]:
    current = start
    while current <= end:
        yield current
        current += step


def measurement_times() -> Iterable[datetime]:
    return time_points(EXPERIMENT_START, EXPERIMENT_END)


def distance_matrix(
    stations: list[Station],
    projection: LocalMetricProjection,
) -> dict[tuple[str, str], float]:
    projected = {
        station.dev_eui: projection.forward(station.latitude, station.longitude)
        for station in stations
    }
    distances: dict[tuple[str, str], float] = {}
    for left in stations:
        left_x, left_y = projected[left.dev_eui]
        for right in stations:
            right_x, right_y = projected[right.dev_eui]
            distances[(left.dev_eui, right.dev_eui)] = (
                hypot(left_x - right_x, left_y - right_y) / 1000.0
            )
    return distances


def projected_distances(
    stations: list[Station],
) -> dict[tuple[str, str], float]:
    projection = LocalMetricProjection(
        origin_latitude=sum(station.latitude for station in stations) / len(stations),
        origin_longitude=sum(station.longitude for station in stations) / len(stations),
    )
    return distance_matrix(stations, projection)


def validate_synthetic_database(connection: sqlite3.Connection) -> None:
    station_count = connection.execute("SELECT COUNT(*) FROM stations").fetchone()[0]
    measurement_count = connection.execute(
        "SELECT COUNT(*) FROM measurements"
    ).fetchone()[0]
    if station_count != 5 or measurement_count != 1440:
        raise ValueError(
            "Unexpected synthetic data size: "
            f"stations={station_count}, measurements={measurement_count}"
        )
