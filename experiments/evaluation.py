from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import fsum, sqrt
from typing import Iterable

from app.config import AlgorithmSettings
from app.domain import Candidate, Channel, Method, Station
from app.interpolation import StrategyRegistry
from app.repositories.measurements import MeasurementRepository
from app.services.adaptive import AdaptiveLambdaService
from experiments.common import METHODS


@dataclass(frozen=True, slots=True)
class EvaluationRow:
    measured_at: datetime
    evaluated_at: datetime
    control_station: str
    channel: Channel
    method: Method
    actual: float
    estimate: float | None
    status: str
    error: float | None
    absolute_error: float | None
    squared_error: float | None
    candidate_count: int
    station_count: int
    effective_station_count: float | None
    weighted_age_minutes: float | None
    maximum_age_minutes: float | None


def evaluate(
    connection: sqlite3.Connection,
    settings: AlgorithmSettings,
    stations: list[Station],
    distances: dict[tuple[str, str], float],
    measured_times: Iterable[datetime],
    channels: tuple[Channel, ...],
    receipt_delay: timedelta,
    *,
    require_complete_current_flow: bool = False,
) -> list[EvaluationRow]:
    registry = StrategyRegistry(settings)
    adaptive = AdaptiveLambdaService(settings)
    rows: list[EvaluationRow] = []

    for measured_at in measured_times:
        evaluated_at = measured_at + receipt_delay
        for channel in channels:
            latest = MeasurementRepository.latest_by_station_and_channel(
                connection,
                channel,
                evaluated_at,
            )
            if require_complete_current_flow and len(latest) != len(stations):
                raise ValueError(
                    f"Expected current {channel.value} values for all stations at "
                    f"{evaluated_at.isoformat()}, found {len(latest)}"
                )

            adaptive_lambdas = {
                station.dev_eui: adaptive.calculate(
                    connection,
                    channel,
                    latest[station.dev_eui.lower()],
                    evaluated_at,
                )
                for station in stations
                if station.dev_eui.lower() in latest
            }

            for control in stations:
                target = MeasurementRepository.get_by_identity(
                    connection,
                    control.dev_eui,
                    measured_at,
                )
                if target is None:
                    raise ValueError(
                        f"Missing control value for {control.dev_eui} "
                        f"at {measured_at.isoformat()}"
                    )
                actual = target.value_for(channel)
                if actual is None:
                    raise ValueError(
                        f"Missing {channel.value} control value for {control.dev_eui}"
                    )
                if require_complete_current_flow:
                    current = latest[control.dev_eui.lower()]
                    if current.measured_at != measured_at:
                        raise ValueError(
                            f"Control value for {control.dev_eui} is not current at "
                            f"{measured_at.isoformat()}"
                        )

                for method in METHODS:
                    candidates = select_candidates(
                        stations,
                        control,
                        latest,
                        distances,
                        evaluated_at,
                        channel,
                        method,
                        settings,
                        adaptive_lambdas,
                    )
                    estimate = registry.get(channel, method).estimate(candidates)
                    error = (
                        estimate.value - actual
                        if estimate.value is not None
                        else None
                    )
                    rows.append(
                        EvaluationRow(
                            measured_at=measured_at,
                            evaluated_at=evaluated_at,
                            control_station=control.name,
                            channel=channel,
                            method=method,
                            actual=actual,
                            estimate=estimate.value,
                            status=estimate.status.value,
                            error=error,
                            absolute_error=abs(error) if error is not None else None,
                            squared_error=error * error if error is not None else None,
                            candidate_count=estimate.candidate_count,
                            station_count=estimate.station_count,
                            effective_station_count=estimate.effective_station_count,
                            weighted_age_minutes=estimate.weighted_age_minutes,
                            maximum_age_minutes=max(
                                (candidate.age_minutes for candidate in candidates),
                                default=None,
                            ),
                        )
                    )
    return rows


def select_candidates(
    stations: list[Station],
    control: Station,
    latest: dict,
    distances: dict[tuple[str, str], float],
    evaluated_at: datetime,
    channel: Channel,
    method: Method,
    settings: AlgorithmSettings,
    adaptive_lambdas: dict[str, float],
) -> list[Candidate]:
    candidates: list[Candidate] = []
    for station in stations:
        if station.dev_eui == control.dev_eui:
            continue
        measurement = latest.get(station.dev_eui.lower())
        if measurement is None:
            continue
        value = measurement.value_for(channel)
        if value is None:
            continue
        distance_km = distances[(control.dev_eui, station.dev_eui)]
        age_minutes = (
            evaluated_at - measurement.measured_at
        ).total_seconds() / 60.0
        if distance_km > settings.radius_km:
            continue
        if not 0 <= age_minutes <= settings.max_age_minutes[channel.value]:
            continue
        candidates.append(
            Candidate(
                dev_eui=station.dev_eui,
                value=value,
                distance_km=0.0 if distance_km <= 1e-12 else distance_km,
                age_minutes=age_minutes,
                temporal_lambda=(
                    adaptive_lambdas[station.dev_eui]
                    if method is Method.ADAPTIVE
                    else None
                ),
            )
        )
    return candidates


def summarize(
    rows: list[EvaluationRow],
    channels: tuple[Channel, ...],
) -> list[dict[str, object]]:
    grouped: dict[tuple[Channel, Method], list[EvaluationRow]] = defaultdict(list)
    for row in rows:
        grouped[(row.channel, row.method)].append(row)

    summaries: list[dict[str, object]] = []
    for channel in channels:
        for method in METHODS:
            group = grouped[(channel, method)]
            estimated = [row for row in group if row.estimate is not None]
            count = len(estimated)
            summaries.append(
                {
                    "channel": channel.value,
                    "method": method.value,
                    "control_pairs": len(group),
                    "estimated_pairs": count,
                    "coverage": count / len(group),
                    "mae": fsum(row.absolute_error for row in estimated) / count,
                    "rmse": sqrt(
                        fsum(row.squared_error for row in estimated) / count
                    ),
                    "mean_effective_station_count": fsum(
                        row.effective_station_count for row in estimated
                    )
                    / count,
                    "mean_weighted_age_minutes": fsum(
                        row.weighted_age_minutes for row in estimated
                    )
                    / count,
                    "mean_maximum_age_minutes": fsum(
                        row.maximum_age_minutes for row in estimated
                    )
                    / count,
                }
            )
    return summaries
