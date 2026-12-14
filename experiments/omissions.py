from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from math import fsum, sqrt
from pathlib import Path
from statistics import stdev
from typing import Any

from app.config import AlgorithmSettings
from app.domain import Channel, Method, Station
from app.time_utils import from_db_timestamp, to_db_timestamp
from experiments.common import (
    EXPERIMENT_END,
    EXPERIMENT_START,
    RECEIPT_DELAY,
    measurement_times,
)
from experiments.evaluation import EvaluationRow, evaluate


LOSS_RATES = (0.10, 0.20, 0.40)
REPETITIONS = 10
BASE_SEED = 20_261_201
UNAVAILABLE_AT = datetime(2026, 12, 2, 23, 59, 59, tzinfo=UTC)
CHANNEL = Channel.PM25


@dataclass(frozen=True, slots=True)
class MeasurementRecord:
    id: int
    dev_eui: str
    measured_at: datetime
    received_at: datetime


@dataclass(frozen=True, slots=True)
class OmissionRow:
    loss_rate: float
    repetition: int
    seed: int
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


def experiment_records(connection: sqlite3.Connection) -> list[MeasurementRecord]:
    rows = connection.execute(
        """
        SELECT id, dev_eui, measured_at, received_at
        FROM measurements
        WHERE measured_at >= ? AND measured_at <= ?
        ORDER BY measured_at, dev_eui
        """,
        (to_db_timestamp(EXPERIMENT_START), to_db_timestamp(EXPERIMENT_END)),
    ).fetchall()
    return [
        MeasurementRecord(
            id=row["id"],
            dev_eui=row["dev_eui"],
            measured_at=from_db_timestamp(row["measured_at"]),
            received_at=from_db_timestamp(row["received_at"]),
        )
        for row in rows
    ]


def restore_receipt_times(
    connection: sqlite3.Connection,
    records: list[MeasurementRecord],
) -> None:
    connection.executemany(
        "UPDATE measurements SET received_at = ? WHERE id = ?",
        [(to_db_timestamp(record.received_at), record.id) for record in records],
    )
    connection.commit()


def apply_mask(
    connection: sqlite3.Connection,
    omitted: tuple[MeasurementRecord, ...],
) -> None:
    connection.executemany(
        "UPDATE measurements SET received_at = ? WHERE id = ?",
        [(to_db_timestamp(UNAVAILABLE_AT), record.id) for record in omitted],
    )
    connection.commit()


def evaluate_mask(
    connection: sqlite3.Connection,
    stations: list[Station],
    distances: dict[tuple[str, str], float],
    settings: AlgorithmSettings,
    loss_rate: float,
    repetition: int,
    seed: int,
) -> list[OmissionRow]:
    evaluated = evaluate(
        connection,
        settings,
        stations,
        distances,
        measurement_times(),
        (CHANNEL,),
        RECEIPT_DELAY,
    )
    return [to_omission_row(row, loss_rate, repetition, seed) for row in evaluated]


def to_omission_row(
    row: EvaluationRow,
    loss_rate: float,
    repetition: int,
    seed: int,
) -> OmissionRow:
    return OmissionRow(
        loss_rate=loss_rate,
        repetition=repetition,
        seed=seed,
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


def summarize_repeat(rows: list[OmissionRow]) -> list[dict[str, Any]]:
    grouped: dict[tuple[float, int, int, Method], list[OmissionRow]] = defaultdict(list)
    for row in rows:
        grouped[(row.loss_rate, row.repetition, row.seed, row.method)].append(row)

    result: list[dict[str, Any]] = []
    for key in sorted(grouped, key=lambda value: (value[0], value[1], value[3].value)):
        loss_rate, repetition, seed, method = key
        group = grouped[key]
        estimated = [row for row in group if row.estimate is not None]
        result.append(
            {
                "loss_rate": loss_rate,
                "repetition": repetition,
                "seed": seed,
                "method": method.value,
                "control_pairs": len(group),
                "estimated_pairs": len(estimated),
                "coverage": len(estimated) / len(group),
                "mae": mean(row.absolute_error for row in estimated),
                "rmse": sqrt(mean(row.squared_error for row in estimated)),
                "mean_candidate_count": mean(row.candidate_count for row in group),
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


def summarize_across_repetitions(
    repeat_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[tuple[float, str], list[dict[str, Any]]] = defaultdict(list)
    for row in repeat_rows:
        grouped[(row["loss_rate"], row["method"])].append(row)

    result: list[dict[str, Any]] = []
    for key in sorted(grouped, key=lambda value: (value[0], value[1])):
        loss_rate, method = key
        group = grouped[key]
        result.append(
            {
                "loss_rate": loss_rate,
                "method": method,
                "repetitions": len(group),
                "mean_coverage": mean(row["coverage"] for row in group),
                "std_coverage": sample_deviation(row["coverage"] for row in group),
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


def print_summary(rows: list[dict[str, Any]]) -> None:
    print(
        f"{'loss':>6} {'method':<10} {'MAE':>10} {'SD':>10} "
        f"{'RMSE':>10} {'coverage':>10} {'age':>10}"
    )
    for row in rows:
        print(
            f"{row['loss_rate']:>6.0%} {row['method']:<10} "
            f"{row['mean_mae']:>10.6f} {row['std_mae']:>10.6f} "
            f"{row['mean_rmse']:>10.6f} {row['mean_coverage']:>10.4f} "
            f"{row['mean_weighted_age_minutes']:>10.4f}"
        )
