from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import floor, hypot

from app.config import Settings
from app.database import Database
from app.domain import Candidate, Channel, Measurement, Method, Station
from app.interpolation import StrategyRegistry
from app.repositories.measurements import MeasurementRepository
from app.repositories.stations import StationRepository
from app.schemas import (
    BoundsResponse,
    GridCellResponse,
    GridGeometryResponse,
    MapResponse,
)
from app.services.adaptive import AdaptiveLambdaService
from app.services.projection import LocalMetricProjection


class GridTooLargeError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PreparedStation:
    station: Station
    measurement: Measurement
    value: float
    x_m: float
    y_m: float
    age_minutes: float
    temporal_lambda: float | None


class MapService:
    def __init__(self, database: Database, settings: Settings) -> None:
        self._database = database
        self._settings = settings
        self._strategies = StrategyRegistry(settings.algorithm)
        self._adaptive = AdaptiveLambdaService(settings.algorithm)

    def calculate(self, channel: Channel, method: Method, at: datetime) -> MapResponse:
        strategy = self._strategies.get(channel, method)
        grid = self._settings.grid
        projection = LocalMetricProjection(
            origin_latitude=(grid.min_latitude + grid.max_latitude) / 2.0,
            origin_longitude=(grid.min_longitude + grid.max_longitude) / 2.0,
        )
        x_min, y_min = projection.forward(grid.min_latitude, grid.min_longitude)
        x_max, y_max = projection.forward(grid.max_latitude, grid.max_longitude)
        columns = floor((x_max - x_min) / grid.step_m) + 1
        rows = floor((y_max - y_min) / grid.step_m) + 1
        if rows * columns > grid.max_points:
            raise GridTooLargeError(
                f"Configured grid contains {rows * columns} points; maximum is {grid.max_points}"
            )

        with self._database.read_snapshot() as connection:
            stations = StationRepository.list_all(connection)
            latest = MeasurementRepository.latest_by_station_and_channel(
                connection, channel, at
            )
            prepared = self._prepare_stations(
                connection,
                stations,
                latest,
                projection,
                channel,
                method,
                at,
            )
            values = self._calculate_cells(
                prepared,
                projection,
                strategy,
                x_min,
                y_min,
                rows,
                columns,
            )

        return MapResponse(
            evaluated_at=at,
            channel=channel,
            unit=channel.unit,
            method=method,
            bounds=BoundsResponse(
                min_latitude=grid.min_latitude,
                min_longitude=grid.min_longitude,
                max_latitude=grid.max_latitude,
                max_longitude=grid.max_longitude,
            ),
            geometry=GridGeometryResponse(
                rows=rows,
                columns=columns,
                step_m=grid.step_m,
                origin_latitude=grid.min_latitude,
                origin_longitude=grid.min_longitude,
            ),
            max_age_minutes=self._settings.algorithm.max_age_minutes[channel.value],
            values=values,
        )

    def _prepare_stations(
        self,
        connection,
        stations: list[Station],
        latest: dict[str, Measurement],
        projection: LocalMetricProjection,
        channel: Channel,
        method: Method,
        at: datetime,
    ) -> list[PreparedStation]:
        prepared: list[PreparedStation] = []
        maximum_age = self._settings.algorithm.max_age_minutes[channel.value]
        for station in stations:
            measurement = latest.get(station.dev_eui.lower())
            if measurement is None:
                continue
            value = measurement.value_for(channel)
            if value is None:
                continue
            age = (at - measurement.measured_at).total_seconds() / 60.0
            if age < 0 or age > maximum_age:
                continue
            temporal_lambda = None
            if method is Method.ADAPTIVE:
                temporal_lambda = self._adaptive.calculate(
                    connection, channel, measurement, at
                )
            x_m, y_m = projection.forward(station.latitude, station.longitude)
            prepared.append(
                PreparedStation(
                    station=station,
                    measurement=measurement,
                    value=value,
                    x_m=x_m,
                    y_m=y_m,
                    age_minutes=age,
                    temporal_lambda=temporal_lambda,
                )
            )
        return prepared

    def _calculate_cells(
        self,
        stations: list[PreparedStation],
        projection: LocalMetricProjection,
        strategy,
        x_min: float,
        y_min: float,
        rows: int,
        columns: int,
    ) -> list[GridCellResponse]:
        radius_km = self._settings.algorithm.radius_km
        step = self._settings.grid.step_m
        cells: list[GridCellResponse] = []
        for row in range(rows):
            y_m = y_min + row * step
            for column in range(columns):
                x_m = x_min + column * step
                latitude, longitude = projection.inverse(x_m, y_m)
                candidates: list[Candidate] = []
                for station in stations:
                    distance_km = hypot(x_m - station.x_m, y_m - station.y_m) / 1000.0
                    if distance_km > radius_km:
                        continue
                    if distance_km <= 1e-12:
                        distance_km = 0.0
                    candidates.append(
                        Candidate(
                            dev_eui=station.station.dev_eui,
                            value=station.value,
                            distance_km=distance_km,
                            age_minutes=station.age_minutes,
                            temporal_lambda=station.temporal_lambda,
                        )
                    )
                estimate = strategy.estimate(candidates)
                cells.append(
                    GridCellResponse(
                        latitude=latitude,
                        longitude=longitude,
                        value=estimate.value,
                        status=estimate.status,
                        station_count=estimate.station_count,
                        effective_station_count=estimate.effective_station_count,
                        weighted_age_minutes=estimate.weighted_age_minutes,
                        candidate_count=estimate.candidate_count,
                    )
                )
        return cells

