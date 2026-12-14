from __future__ import annotations

import argparse
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import fsum, sqrt
from pathlib import Path
from statistics import stdev
from typing import Any

from app.domain import Method
from app.repositories.stations import StationRepository
from app.time_utils import from_db_timestamp, to_db_timestamp
from experiments.common import (
    CHANNELS,
    DEFAULT_PARAMETERS_PATH,
    DEFAULT_RESULTS_DIRECTORY,
    DEFAULT_SQL_PATH,
    RECEIPT_DELAY,
    algorithm_settings,
    build_database,
    connect,
    measurement_times,
    projected_distances,
    validate_synthetic_database,
)
from experiments.evaluation import EvaluationRow, evaluate
from experiments.export import write_csv, write_dataclass_rows
from experiments.plots import plot_fast_phase_delivery_mae


DEFAULT_DATABASE_PATH = DEFAULT_RESULTS_DIRECTORY / "delivery_delays.sqlite3"
DELAYS_MINUTES = (5, 20, 40)


@dataclass(frozen=True, slots=True)
class ReceiptRecord:
    id: int
    dev_eui: str
    received_at: datetime


@dataclass(frozen=True, slots=True)
class DeliveryDelayRow:
    delay_minutes: int
    delayed_station: str
    phase: str
    delayed_station_is_control: bool
    measured_at: datetime
    evaluated_at: datetime
    control_station: str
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


def receipt_records(connection: sqlite3.Connection) -> list[ReceiptRecord]:
    rows = connection.execute(
        """
        SELECT id, dev_eui, received_at
        FROM measurements
        ORDER BY id
        """
    ).fetchall()
    return [
        ReceiptRecord(
            id=row["id"],
            dev_eui=row["dev_eui"],
            received_at=from_db_timestamp(row["received_at"]),
        )
        for row in rows
    ]


def restore_receipt_times(
    connection: sqlite3.Connection,
    records: list[ReceiptRecord],
) -> None:
    connection.executemany(
        "UPDATE measurements SET received_at = ? WHERE id = ?",
        [(to_db_timestamp(record.received_at), record.id) for record in records],
    )
    connection.commit()


def apply_delay(
    connection: sqlite3.Connection,
    records: list[ReceiptRecord],
    dev_eui: str,
    delay_minutes: int,
) -> None:
    delay = timedelta(minutes=delay_minutes)
    connection.executemany(
        "UPDATE measurements SET received_at = ? WHERE id = ?",
        [
            (to_db_timestamp(record.received_at + delay), record.id)
            for record in records
            if record.dev_eui == dev_eui
        ],
    )
    connection.commit()


def concentration_phase(measured_at: datetime) -> str:
    block_minute = (measured_at.hour * 60 + measured_at.minute) % 240
    if block_minute == 0:
        return "boundary"
    if block_minute <= 60:
        return "stable"
    if block_minute <= 120:
        return "slow"
    return "fast"


def delivery_rows(
    evaluated: list[EvaluationRow],
    delay_minutes: int,
    delayed_station: str,
) -> list[DeliveryDelayRow]:
    return [
        DeliveryDelayRow(
            delay_minutes=delay_minutes,
            delayed_station=delayed_station,
            phase=concentration_phase(row.measured_at),
            delayed_station_is_control=row.control_station == delayed_station,
            measured_at=row.measured_at,
            evaluated_at=row.evaluated_at,
            control_station=row.control_station,
            method=row.method,
            actual=row.actual,
            estimate=row.estimate,
            status=row.status,
            error=row.error,
            absolute_error=row.absolute_error,
            squared_error=row.squared_error,
            candidate_count=row.candidate_count,
            station_count=row.station_count,
            effective_station_count=row.effective_station_count,
            weighted_age_minutes=row.weighted_age_minutes,
            maximum_age_minutes=row.maximum_age_minutes,
        )
        for row in evaluated
    ]


def affected_rows(rows: list[DeliveryDelayRow]) -> list[DeliveryDelayRow]:
    return [row for row in rows if not row.delayed_station_is_control]


def phase_groups(
    rows: list[DeliveryDelayRow],
) -> dict[tuple[int, str, str, Method], list[DeliveryDelayRow]]:
    grouped: dict[
        tuple[int, str, str, Method], list[DeliveryDelayRow]
    ] = defaultdict(list)
    for row in affected_rows(rows):
        key = (row.delay_minutes, row.delayed_station, row.phase, row.method)
        grouped[key].append(row)
        all_key = (row.delay_minutes, row.delayed_station, "all", row.method)
        grouped[all_key].append(row)
    return grouped


def summarize_station_runs(
    rows: list[DeliveryDelayRow],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    grouped = phase_groups(rows)
    for key in sorted(
        grouped,
        key=lambda value: (value[0], value[1], value[2], value[3].value),
    ):
        delay_minutes, delayed_station, phase, method = key
        group = grouped[key]
        estimated = [row for row in group if row.estimate is not None]
        result.append(
            {
                "delay_minutes": delay_minutes,
                "delayed_station": delayed_station,
                "phase": phase,
                "method": method.value,
                "control_pairs": len(group),
                "estimated_pairs": len(estimated),
                "coverage": len(estimated) / len(group),
                "mae": mean(row.absolute_error for row in estimated),
                "rmse": sqrt(mean(row.squared_error for row in estimated)),
                "mean_candidate_count": mean(
                    row.candidate_count for row in group
                ),
                "mean_effective_station_count": mean(
                    row.effective_station_count for row in estimated
                ),
                "mean_weighted_age_minutes": mean(
                    row.weighted_age_minutes for row in estimated
                ),
                "mean_maximum_age_minutes": mean(
                    row.maximum_age_minutes for row in estimated
                ),
            }
        )
    return result


def summarize_across_stations(
    station_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[tuple[int, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in station_rows:
        grouped[(row["delay_minutes"], row["phase"], row["method"])].append(row)

    result: list[dict[str, Any]] = []
    for key in sorted(grouped, key=lambda value: (value[0], value[1], value[2])):
        delay_minutes, phase, method = key
        group = grouped[key]
        result.append(
            {
                "delay_minutes": delay_minutes,
                "phase": phase,
                "method": method,
                "station_runs": len(group),
                "control_pairs": sum(row["control_pairs"] for row in group),
                "estimated_pairs": sum(row["estimated_pairs"] for row in group),
                "mean_coverage": mean(row["coverage"] for row in group),
                "mean_mae": mean(row["mae"] for row in group),
                "std_mae": sample_deviation(row["mae"] for row in group),
                "mean_rmse": mean(row["rmse"] for row in group),
                "std_rmse": sample_deviation(row["rmse"] for row in group),
                "mean_candidate_count": mean(
                    row["mean_candidate_count"] for row in group
                ),
                "mean_effective_station_count": mean(
                    row["mean_effective_station_count"] for row in group
                ),
                "mean_weighted_age_minutes": mean(
                    row["mean_weighted_age_minutes"] for row in group
                ),
                "mean_maximum_age_minutes": mean(
                    row["mean_maximum_age_minutes"] for row in group
                ),
            }
        )
    return result


def mean(values) -> float:
    collected = list(values)
    if not collected:
        raise ValueError("At least one value is required")
    if any(value is None for value in collected):
        raise ValueError("Summary values must not be null")
    return fsum(collected) / len(collected)


def sample_deviation(values) -> float:
    collected = list(values)
    return stdev(collected) if len(collected) > 1 else 0.0


def delay_schedule(stations) -> list[dict[str, Any]]:
    return [
        {
            "delay_minutes": delay_minutes,
            "delayed_station": station.name,
            "dev_eui": station.dev_eui,
        }
        for delay_minutes in DELAYS_MINUTES
        for station in stations
    ]


def write_schedule_sql(path: Path, schedule: list[dict[str, Any]]) -> None:
    values = [
        "(" + ", ".join(
            (
                str(row["delay_minutes"]),
                f"'{row['delayed_station']}'",
                f"'{row['dev_eui']}'",
            )
        ) + ")"
        for row in schedule
    ]
    script = "\n".join(
        (
            "DROP TABLE IF EXISTS experiment_delivery_delays;",
            "",
            "CREATE TABLE experiment_delivery_delays (",
            "    delay_minutes INTEGER NOT NULL,",
            "    delayed_station TEXT NOT NULL,",
            "    dev_eui TEXT NOT NULL COLLATE NOCASE,",
            "    PRIMARY KEY (delay_minutes, dev_eui)",
            ");",
            "",
            "INSERT INTO experiment_delivery_delays (",
            "    delay_minutes, delayed_station, dev_eui",
            ") VALUES",
            ",\n".join(values) + ";",
            "",
            "-- Example for applying a 5 minute delay to station S0:",
            "UPDATE measurements",
            "SET received_at = strftime(",
            "    '%Y-%m-%dT%H:%M:%S.000000Z',",
            "    measured_at,",
            "    '+5 minutes',",
            "    '+10 seconds'",
            ")",
            "WHERE dev_eui = '1000000000000000';",
            "",
        )
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script, encoding="utf-8")


def print_fast_summary(rows: list[dict[str, Any]]) -> None:
    print(
        f"{'delay':>6} {'method':<10} {'MAE':>10} {'RMSE':>10} "
        f"{'coverage':>10}"
    )
    for row in rows:
        if row["phase"] != "fast":
            continue
        print(
            f"{row['delay_minutes']:>6} {row['method']:<10} "
            f"{row['mean_mae']:>10.6f} {row['mean_rmse']:>10.6f} "
            f"{row['mean_coverage']:>10.4f}"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the delivery-delay experiment")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE_PATH)
    parser.add_argument("--sql", type=Path, default=DEFAULT_SQL_PATH)
    parser.add_argument("--parameters", type=Path, default=DEFAULT_PARAMETERS_PATH)
    parser.add_argument("--results-directory", type=Path, default=DEFAULT_RESULTS_DIRECTORY)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    build_database(args.database, args.sql)
    connection = connect(args.database)
    all_rows: list[DeliveryDelayRow] = []
    records: list[ReceiptRecord] = []
    try:
        validate_synthetic_database(connection)
        records = receipt_records(connection)
        stations = StationRepository.list_all(connection)
        settings = algorithm_settings(args.parameters)
        distances = projected_distances(stations)
        for delay_minutes in DELAYS_MINUTES:
            for delayed_station in stations:
                restore_receipt_times(connection, records)
                apply_delay(
                    connection,
                    records,
                    delayed_station.dev_eui,
                    delay_minutes,
                )
                evaluated = evaluate(
                    connection,
                    settings,
                    stations,
                    distances,
                    measurement_times(),
                    CHANNELS,
                    RECEIPT_DELAY,
                )
                all_rows.extend(
                    delivery_rows(
                        evaluated,
                        delay_minutes,
                        delayed_station.name,
                    )
                )
    finally:
        if records:
            restore_receipt_times(connection, records)
        connection.close()

    station_summary = summarize_station_runs(all_rows)
    summary = summarize_across_stations(station_summary)
    schedule = delay_schedule(stations)
    write_dataclass_rows(
        args.results_directory / "delivery_delays_predictions.csv",
        all_rows,
    )
    write_csv(
        args.results_directory / "delivery_delays_station_summary.csv",
        station_summary,
    )
    write_csv(args.results_directory / "delivery_delays_summary.csv", summary)
    write_csv(args.results_directory / "delivery_delay_schedule.csv", schedule)
    write_schedule_sql(
        args.results_directory / "appendix_d_delivery_delays.sql",
        schedule,
    )
    plot_fast_phase_delivery_mae(
        summary,
        args.results_directory / "figure_4_2_delivery_delay_fast_mae",
    )
    print_fast_summary(summary)


if __name__ == "__main__":
    main()
