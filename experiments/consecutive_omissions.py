from __future__ import annotations

import argparse
import random
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from app.repositories.stations import StationRepository
from app.time_utils import to_db_timestamp
from experiments.common import (
    DEFAULT_PARAMETERS_PATH,
    DEFAULT_RESULTS_DIRECTORY,
    DEFAULT_SQL_PATH,
    algorithm_settings,
    build_database,
    connect,
    projected_distances,
    validate_synthetic_database,
)
from experiments.export import write_csv, write_dataclass_rows
from experiments.omissions import (
    BASE_SEED,
    LOSS_RATES,
    REPETITIONS,
    MeasurementRecord,
    OmissionRow,
    apply_mask,
    evaluate_mask,
    experiment_records,
    print_summary,
    restore_receipt_times,
    summarize_across_repetitions,
    summarize_repeat,
)


DEFAULT_DATABASE_PATH = DEFAULT_RESULTS_DIRECTORY / "consecutive_omissions.sqlite3"
STATION_COUNT = 5
RECORDS_PER_STATION = 144


def records_by_station(
    records: list[MeasurementRecord],
) -> dict[str, list[MeasurementRecord]]:
    grouped: dict[str, list[MeasurementRecord]] = defaultdict(list)
    for record in records:
        grouped[record.dev_eui].append(record)
    for station_records in grouped.values():
        station_records.sort(key=lambda record: record.measured_at)
    return dict(sorted(grouped.items()))


def centered_block(
    station_records: list[MeasurementRecord],
    center: int,
    length: int,
) -> tuple[MeasurementRecord, ...]:
    start = center - length // 2
    stop = start + length
    if start < 0 or stop > len(station_records):
        raise ValueError("Consecutive omission block exceeds the station time series")
    return tuple(station_records[start:stop])


def consecutive_omission_masks(
    records: list[MeasurementRecord],
) -> dict[tuple[int, float], tuple[MeasurementRecord, ...]]:
    grouped = records_by_station(records)
    stations = list(grouped)
    records_per_station = {len(station_records) for station_records in grouped.values()}
    if len(stations) != STATION_COUNT or records_per_station != {RECORDS_PER_STATION}:
        raise ValueError(
            "The consecutive-omission experiment requires five series of 144 records"
        )

    masks: dict[tuple[int, float], tuple[MeasurementRecord, ...]] = {}
    for repetition in range(1, REPETITIONS + 1):
        rng = random.Random(BASE_SEED + repetition - 1)
        affected_station = stations[(repetition - 1) % len(stations)]
        station_records = grouped[affected_station]
        maximum_length = round(RECORDS_PER_STATION * max(LOSS_RATES))
        center = rng.randint(
            maximum_length // 2,
            RECORDS_PER_STATION - (maximum_length - maximum_length // 2),
        )

        for loss_rate in LOSS_RATES:
            length = round(RECORDS_PER_STATION * loss_rate)
            masks[(repetition, loss_rate)] = centered_block(
                station_records,
                center,
                length,
            )
    return masks


def mask_schedule(
    masks: dict[tuple[int, float], tuple[MeasurementRecord, ...]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for repetition, loss_rate in sorted(masks, key=lambda key: (key[1], key[0])):
        grouped = records_by_station(list(masks[(repetition, loss_rate)]))
        for dev_eui, records in grouped.items():
            rows.append(
                {
                    "loss_rate": loss_rate,
                    "repetition": repetition,
                    "seed": BASE_SEED + repetition - 1,
                    "dev_eui": dev_eui,
                    "block_start": records[0].measured_at.isoformat(),
                    "block_end": records[-1].measured_at.isoformat(),
                    "omitted_count": len(records),
                }
            )
    return rows


def write_schedule_sql(path: Path, schedule: list[dict[str, Any]]) -> None:
    values = []
    for row in schedule:
        values.append(
            "(" + ", ".join(
                (
                    str(round(row["loss_rate"] * 100)),
                    str(row["repetition"]),
                    str(row["seed"]),
                    f"'{row['dev_eui']}'",
                    f"'{to_db_timestamp(datetime.fromisoformat(row['block_start']))}'",
                    f"'{to_db_timestamp(datetime.fromisoformat(row['block_end']))}'",
                    str(row["omitted_count"]),
                )
            ) + ")"
        )

    script = "\n".join(
        (
            "DROP TABLE IF EXISTS experiment_consecutive_omission_blocks;",
            "",
            "CREATE TABLE experiment_consecutive_omission_blocks (",
            "    loss_percent INTEGER NOT NULL,",
            "    repetition INTEGER NOT NULL,",
            "    seed INTEGER NOT NULL,",
            "    dev_eui TEXT NOT NULL COLLATE NOCASE,",
            "    block_start TEXT NOT NULL,",
            "    block_end TEXT NOT NULL,",
            "    omitted_count INTEGER NOT NULL,",
            "    PRIMARY KEY (loss_percent, repetition, dev_eui)",
            ");",
            "",
            "INSERT INTO experiment_consecutive_omission_blocks (",
            "    loss_percent, repetition, seed, dev_eui,",
            "    block_start, block_end, omitted_count",
            ") VALUES",
            ",\n".join(values) + ";",
            "",
            "-- Example for applying the first 10 percent scenario:",
            "UPDATE measurements",
            "SET received_at = '2026-12-02T23:59:59.000000Z'",
            "WHERE EXISTS (",
            "    SELECT 1",
            "    FROM experiment_consecutive_omission_blocks AS block",
            "    WHERE block.loss_percent = 10",
            "      AND block.repetition = 1",
            "      AND block.dev_eui = measurements.dev_eui",
            "      AND measurements.measured_at BETWEEN block.block_start AND block.block_end",
            ");",
            "",
        )
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script, encoding="utf-8")


def validate_masks(
    masks: dict[tuple[int, float], tuple[MeasurementRecord, ...]],
) -> None:
    for repetition in range(1, REPETITIONS + 1):
        previous: set[int] = set()
        affected_station: str | None = None
        for loss_rate in LOSS_RATES:
            omitted = masks[(repetition, loss_rate)]
            current = {record.id for record in omitted}
            expected = round(RECORDS_PER_STATION * loss_rate)
            if len(current) != expected:
                raise ValueError(
                    f"Expected {expected} omitted records, found {len(current)}"
                )
            stations = {record.dev_eui for record in omitted}
            if len(stations) != 1:
                raise ValueError("Each repetition must affect exactly one station")
            current_station = stations.pop()
            if affected_station is None:
                affected_station = current_station
            elif current_station != affected_station:
                raise ValueError("Nested masks must affect the same station")
            if not previous.issubset(current):
                raise ValueError("Consecutive masks must be nested within a repetition")
            previous = current


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the consecutive-omission experiment"
    )
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE_PATH)
    parser.add_argument("--sql", type=Path, default=DEFAULT_SQL_PATH)
    parser.add_argument("--parameters", type=Path, default=DEFAULT_PARAMETERS_PATH)
    parser.add_argument("--results-directory", type=Path, default=DEFAULT_RESULTS_DIRECTORY)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    build_database(args.database, args.sql)
    connection: sqlite3.Connection = connect(args.database)
    all_rows: list[OmissionRow] = []
    try:
        validate_synthetic_database(connection)
        records = experiment_records(connection)
        if len(records) != 720:
            raise ValueError(f"Expected 720 experiment records, found {len(records)}")
        masks = consecutive_omission_masks(records)
        validate_masks(masks)
        stations = StationRepository.list_all(connection)
        distances = projected_distances(stations)
        settings = algorithm_settings(args.parameters)
        for repetition in range(1, REPETITIONS + 1):
            seed = BASE_SEED + repetition - 1
            for loss_rate in LOSS_RATES:
                restore_receipt_times(connection, records)
                apply_mask(connection, masks[(repetition, loss_rate)])
                all_rows.extend(
                    evaluate_mask(
                        connection,
                        stations,
                        distances,
                        settings,
                        loss_rate,
                        repetition,
                        seed,
                    )
                )
        restore_receipt_times(connection, records)
    finally:
        connection.close()

    repeat_summary = summarize_repeat(all_rows)
    summary = summarize_across_repetitions(repeat_summary)
    schedule = mask_schedule(masks)
    write_csv(args.results_directory / "consecutive_omission_blocks.csv", schedule)
    write_schedule_sql(
        args.results_directory / "appendix_c_consecutive_omission_blocks.sql",
        schedule,
    )
    write_dataclass_rows(
        args.results_directory / "consecutive_omissions_predictions.csv", all_rows
    )
    write_csv(
        args.results_directory / "consecutive_omissions_repeat_summary.csv",
        repeat_summary,
    )
    write_csv(args.results_directory / "consecutive_omissions_summary.csv", summary)
    print_summary(summary)


if __name__ == "__main__":
    main()
