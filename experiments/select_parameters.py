from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import product
from math import fsum, sqrt
from pathlib import Path
from statistics import median

from app.config import AlgorithmSettings
from app.domain import Candidate, Channel, Method, Station
from app.interpolation import StrategyRegistry
from app.repositories.measurements import MeasurementRepository
from app.repositories.stations import StationRepository
from app.services.adaptive import AdaptiveLambdaService
from app.time_utils import from_db_timestamp, to_db_timestamp
from experiments.common import (
    DEFAULT_RESULTS_DIRECTORY,
    DEFAULT_SQL_PATH,
    build_database,
    connect,
    projected_distances,
    time_points as times,
    validate_synthetic_database,
)
from experiments.export import write_csv


DEFAULT_DATABASE_PATH = DEFAULT_RESULTS_DIRECTORY / "parameter_selection.sqlite3"

CHANNELS = (Channel.PM25,)
PARAMETER_START = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
PARAMETER_END = datetime(2026, 12, 1, 7, 55, tzinfo=UTC)
SELECTION_START = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
SELECTION_END = datetime(2026, 12, 1, 11, 55, tzinfo=UTC)
MEASUREMENT_STEP = timedelta(minutes=5)
RECEIPT_OFFSET = timedelta(seconds=10)

FIXED_LAMBDAS = (0.01, 0.02, 0.04)
MINIMUM_LAMBDAS = (0.0025, 0.005, 0.01)
MAXIMUM_LAMBDAS = (0.04, 0.08, 0.12)
REFERENCE_RATES = (0.25, 0.5, 1.0)
HISTORY_OPTIONS = ((20.0, 4), (40.0, 8), (60.0, 10))
MAXIMUM_INTERVALS = (10.0, 20.0)
MINIMUM_RATE_INTERVALS = 2
VALIDATION_DELAYS_MINUTES = (0, 5, 10, 20, 40)
UNAVAILABLE_AT = SELECTION_END + timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Score:
    control_pairs: int
    estimated_pairs: int
    mae: float
    rmse: float

    @property
    def coverage(self) -> float:
        return self.estimated_pairs / self.control_pairs


def base_settings() -> AlgorithmSettings:
    max_age = {
        Channel.PM1.value: 60.0,
        Channel.PM25.value: 60.0,
        Channel.PM10.value: 60.0,
        Channel.TEMPERATURE.value: 60.0,
        Channel.HUMIDITY.value: 60.0,
    }
    pm_values = {channel.value: 0.02 for channel in CHANNELS}
    return AlgorithmSettings(
        power=2.0,
        radius_km=3.0,
        minimum_stations=3,
        history_window_minutes=40.0,
        maximum_interval_minutes=20.0,
        maximum_intervals=8,
        minimum_intervals=MINIMUM_RATE_INTERVALS,
        max_age_minutes=max_age,
        lambda_zero=pm_values,
        lambda_minimum={channel.value: 0.005 for channel in CHANNELS},
        lambda_maximum={channel.value: 0.08 for channel in CHANNELS},
        reference_rate={channel.value: 0.5 for channel in CHANNELS},
    )


def apply_validation_conditions(connection: sqlite3.Connection) -> None:
    stations = StationRepository.list_all(connection)
    station_index = {station.dev_eui.lower(): index for index, station in enumerate(stations)}
    rows = connection.execute(
        """
        SELECT id, dev_eui, measured_at
        FROM measurements
        WHERE measured_at >= ? AND measured_at <= ?
        ORDER BY measured_at, dev_eui
        """,
        (to_db_timestamp(SELECTION_START), to_db_timestamp(SELECTION_END)),
    ).fetchall()
    updates: list[tuple[str, int]] = []
    for row in rows:
        measured_at = from_db_timestamp(row["measured_at"])
        measurement_index = int(
            (measured_at - SELECTION_START).total_seconds()
            // MEASUREMENT_STEP.total_seconds()
        )
        current_station_index = station_index[row["dev_eui"].lower()]
        unavailable = (measurement_index + 2 * current_station_index) % 10 in {4, 5}
        if unavailable:
            updates.append((to_db_timestamp(UNAVAILABLE_AT), row["id"]))
            continue
        hour_block = int((measured_at - SELECTION_START).total_seconds() // 3600)
        delay_index = (current_station_index + hour_block) % len(
            VALIDATION_DELAYS_MINUTES
        )
        received_at = (
            measured_at
            + timedelta(minutes=VALIDATION_DELAYS_MINUTES[delay_index])
            + RECEIPT_OFFSET
        )
        updates.append((to_db_timestamp(received_at), row["id"]))
    connection.executemany(
        "UPDATE measurements SET received_at = ? WHERE id = ?",
        updates,
    )
    connection.commit()


def rate_statistics(connection: sqlite3.Connection) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    stations = StationRepository.list_all(connection)
    for channel in CHANNELS:
        rates: list[float] = []
        for station in stations:
            history = MeasurementRepository.adaptive_history(
                connection,
                station.dev_eui,
                channel,
                PARAMETER_START,
                PARAMETER_END,
                PARAMETER_END + RECEIPT_OFFSET,
            )
            for (previous_time, previous_value), (current_time, current_value) in zip(
                history, history[1:]
            ):
                minutes = (current_time - previous_time).total_seconds() / 60.0
                if minutes > 0:
                    rates.append(abs(current_value - previous_value) / minutes)
        ordered = sorted(rates)
        result.append(
            {
                "channel": channel.value,
                "interval_count": len(ordered),
                "median_rate": median(ordered),
                "percentile_90_rate": percentile(ordered, 0.9),
                "maximum_rate": ordered[-1],
            }
        )
    return result


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        raise ValueError("At least one value is required")
    position = (len(values) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    part = position - lower
    return values[lower] * (1.0 - part) + values[upper] * part


def settings_for_channel(
    settings: AlgorithmSettings,
    channel: Channel,
    *,
    lambda_zero: float,
    lambda_minimum: float | None = None,
    lambda_maximum: float | None = None,
    reference_rate: float | None = None,
    history_window_minutes: float | None = None,
    maximum_intervals: int | None = None,
    maximum_interval_minutes: float | None = None,
) -> AlgorithmSettings:
    zero_values = dict(settings.lambda_zero)
    minimum_values = dict(settings.lambda_minimum)
    maximum_values = dict(settings.lambda_maximum)
    reference_values = dict(settings.reference_rate)
    zero_values[channel.value] = lambda_zero
    if lambda_minimum is not None:
        minimum_values[channel.value] = lambda_minimum
    if lambda_maximum is not None:
        maximum_values[channel.value] = lambda_maximum
    if reference_rate is not None:
        reference_values[channel.value] = reference_rate
    return replace(
        settings,
        history_window_minutes=(
            history_window_minutes
            if history_window_minutes is not None
            else settings.history_window_minutes
        ),
        maximum_intervals=(
            maximum_intervals
            if maximum_intervals is not None
            else settings.maximum_intervals
        ),
        maximum_interval_minutes=(
            maximum_interval_minutes
            if maximum_interval_minutes is not None
            else settings.maximum_interval_minutes
        ),
        lambda_zero=zero_values,
        lambda_minimum=minimum_values,
        lambda_maximum=maximum_values,
        reference_rate=reference_values,
    )


def score_configuration(
    connection: sqlite3.Connection,
    stations: list[Station],
    distances: dict[tuple[str, str], float],
    channel: Channel,
    method: Method,
    settings: AlgorithmSettings,
) -> Score:
    registry = StrategyRegistry(settings)
    adaptive = AdaptiveLambdaService(settings)
    absolute_errors: list[float] = []
    squared_errors: list[float] = []
    control_pairs = 0

    for measured_at in times(SELECTION_START, SELECTION_END):
        evaluated_at = measured_at + RECEIPT_OFFSET
        latest = MeasurementRepository.latest_by_station_and_channel(
            connection,
            channel,
            evaluated_at,
        )
        lambdas: dict[str, float] = {}
        if method is Method.ADAPTIVE:
            lambdas = {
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
                    f"Missing control value for {control.dev_eui} at {measured_at.isoformat()}"
                )
            actual = target.value_for(channel)
            if actual is None:
                raise ValueError(f"Missing {channel.value} control value")

            candidates: list[Candidate] = []
            for station in stations:
                if station.dev_eui == control.dev_eui:
                    continue
                measurement = latest.get(station.dev_eui.lower())
                if measurement is None:
                    continue
                distance_km = distances[(control.dev_eui, station.dev_eui)]
                age_minutes = (evaluated_at - measurement.measured_at).total_seconds() / 60.0
                if distance_km > settings.radius_km:
                    continue
                if not 0 <= age_minutes <= settings.max_age_minutes[channel.value]:
                    continue
                value = measurement.value_for(channel)
                if value is None:
                    continue
                candidates.append(
                    Candidate(
                        dev_eui=station.dev_eui,
                        value=value,
                        distance_km=distance_km,
                        age_minutes=age_minutes,
                        temporal_lambda=(
                            lambdas[station.dev_eui]
                            if method is Method.ADAPTIVE
                            else None
                        ),
                    )
                )

            control_pairs += 1
            estimate = registry.get(channel, method).estimate(candidates)
            if estimate.value is None:
                continue
            error = estimate.value - actual
            absolute_errors.append(abs(error))
            squared_errors.append(error * error)

    if not absolute_errors:
        raise ValueError("The configuration did not produce any estimates")
    return Score(
        control_pairs=control_pairs,
        estimated_pairs=len(absolute_errors),
        mae=fsum(absolute_errors) / len(absolute_errors),
        rmse=sqrt(fsum(squared_errors) / len(squared_errors)),
    )


def select_fixed_parameters(
    connection: sqlite3.Connection,
    stations: list[Station],
    distances: dict[tuple[str, str], float],
    settings: AlgorithmSettings,
) -> tuple[list[dict[str, object]], dict[Channel, float]]:
    rows: list[dict[str, object]] = []
    selected: dict[Channel, float] = {}
    for channel in CHANNELS:
        channel_rows: list[dict[str, object]] = []
        for lambda_zero in FIXED_LAMBDAS:
            candidate_settings = settings_for_channel(
                settings,
                channel,
                lambda_zero=lambda_zero,
            )
            score = score_configuration(
                connection,
                stations,
                distances,
                channel,
                Method.ST_IDW,
                candidate_settings,
            )
            channel_rows.append(
                {
                    "channel": channel.value,
                    "lambda_zero": lambda_zero,
                    "control_pairs": score.control_pairs,
                    "estimated_pairs": score.estimated_pairs,
                    "coverage": score.coverage,
                    "mae": score.mae,
                    "rmse": score.rmse,
                }
            )
        best = min(channel_rows, key=lambda row: (row["mae"], row["rmse"], row["lambda_zero"]))
        selected[channel] = float(best["lambda_zero"])
        rows.extend(channel_rows)
    return rows, selected


def select_adaptive_parameters(
    connection: sqlite3.Connection,
    stations: list[Station],
    distances: dict[tuple[str, str], float],
    settings: AlgorithmSettings,
    fixed_lambdas: dict[Channel, float],
) -> tuple[list[dict[str, object]], dict[Channel, dict[str, object]]]:
    rows: list[dict[str, object]] = []
    selected: dict[Channel, dict[str, object]] = {}
    for channel in CHANNELS:
        channel_rows: list[dict[str, object]] = []
        lambda_zero = fixed_lambdas[channel]
        combinations = product(
            MINIMUM_LAMBDAS,
            MAXIMUM_LAMBDAS,
            REFERENCE_RATES,
            HISTORY_OPTIONS,
            MAXIMUM_INTERVALS,
        )
        for lambda_minimum, lambda_maximum, reference_rate, history, maximum_interval in combinations:
            if not lambda_minimum <= lambda_zero <= lambda_maximum:
                continue
            history_window, maximum_intervals = history
            candidate_settings = settings_for_channel(
                settings,
                channel,
                lambda_zero=lambda_zero,
                lambda_minimum=lambda_minimum,
                lambda_maximum=lambda_maximum,
                reference_rate=reference_rate,
                history_window_minutes=history_window,
                maximum_intervals=maximum_intervals,
                maximum_interval_minutes=maximum_interval,
            )
            score = score_configuration(
                connection,
                stations,
                distances,
                channel,
                Method.ADAPTIVE,
                candidate_settings,
            )
            channel_rows.append(
                {
                    "channel": channel.value,
                    "lambda_zero": lambda_zero,
                    "lambda_minimum": lambda_minimum,
                    "lambda_maximum": lambda_maximum,
                    "reference_rate": reference_rate,
                    "history_window_minutes": history_window,
                    "maximum_intervals": maximum_intervals,
                    "maximum_interval_minutes": maximum_interval,
                    "minimum_intervals": MINIMUM_RATE_INTERVALS,
                    "control_pairs": score.control_pairs,
                    "estimated_pairs": score.estimated_pairs,
                    "coverage": score.coverage,
                    "mae": score.mae,
                    "rmse": score.rmse,
                }
            )
        best = min(
            channel_rows,
            key=lambda row: (
                row["mae"],
                row["rmse"],
                row["lambda_minimum"],
                row["lambda_maximum"],
                row["reference_rate"],
                row["history_window_minutes"],
                row["maximum_interval_minutes"],
            ),
        )
        selected[channel] = best
        rows.extend(channel_rows)
    return rows, selected


def write_selected_parameters(
    path: Path,
    selected: dict[Channel, dict[str, object]],
) -> None:
    payload = {
        channel.value: {
            "lambda_zero": values["lambda_zero"],
            "lambda_minimum": values["lambda_minimum"],
            "lambda_maximum": values["lambda_maximum"],
            "reference_rate": values["reference_rate"],
            "history_window_minutes": values["history_window_minutes"],
            "maximum_intervals": values["maximum_intervals"],
            "maximum_interval_minutes": values["maximum_interval_minutes"],
            "minimum_intervals": values["minimum_intervals"],
        }
        for channel, values in selected.items()
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def print_selected(selected: dict[Channel, dict[str, object]]) -> None:
    print(
        "channel lambda0 lambdamin lambdamax rref H M G mmin "
        "validation_MAE validation_RMSE"
    )
    for channel in CHANNELS:
        row = selected[channel]
        print(
            f"{channel.value:<7} "
            f"{row['lambda_zero']:<7} {row['lambda_minimum']:<9} "
            f"{row['lambda_maximum']:<9} {row['reference_rate']:<4} "
            f"{row['history_window_minutes']:<4} {row['maximum_intervals']:<2} "
            f"{row['maximum_interval_minutes']:<4} {row['minimum_intervals']:<4} "
            f"{row['mae']:.6f} {row['rmse']:.6f}"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Select temporal interpolation parameters")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE_PATH)
    parser.add_argument("--sql", type=Path, default=DEFAULT_SQL_PATH)
    parser.add_argument("--results-directory", type=Path, default=DEFAULT_RESULTS_DIRECTORY)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    build_database(args.database, args.sql)
    connection = connect(args.database)
    try:
        validate_synthetic_database(connection)
        statistics = rate_statistics(connection)
        apply_validation_conditions(connection)
        stations = StationRepository.list_all(connection)
        distances = projected_distances(stations)
        settings = base_settings()
        fixed_rows, fixed_lambdas = select_fixed_parameters(
            connection,
            stations,
            distances,
            settings,
        )
        adaptive_rows, selected = select_adaptive_parameters(
            connection,
            stations,
            distances,
            settings,
            fixed_lambdas,
        )
    finally:
        connection.close()

    write_csv(args.results_directory / "parameter_rate_statistics.csv", statistics)
    write_csv(args.results_directory / "fixed_parameter_selection.csv", fixed_rows)
    write_csv(args.results_directory / "adaptive_parameter_selection.csv", adaptive_rows)
    write_selected_parameters(args.results_directory / "selected_parameters.json", selected)
    print_selected(selected)


if __name__ == "__main__":
    main()
