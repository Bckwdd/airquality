from __future__ import annotations

import argparse
import random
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
    UNAVAILABLE_AT,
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
from experiments.plots import plot_random_omission_improvement


DEFAULT_DATABASE_PATH = DEFAULT_RESULTS_DIRECTORY / "random_omissions.sqlite3"


def omission_masks(
    records: list[MeasurementRecord],
) -> dict[tuple[int, float], tuple[MeasurementRecord, ...]]:
    masks: dict[tuple[int, float], tuple[MeasurementRecord, ...]] = {}
    for repetition in range(1, REPETITIONS + 1):
        shuffled = list(records)
        random.Random(BASE_SEED + repetition - 1).shuffle(shuffled)
        for loss_rate in LOSS_RATES:
            omitted_count = round(len(records) * loss_rate)
            masks[(repetition, loss_rate)] = tuple(shuffled[:omitted_count])
    return masks


def write_masks(
    path: Path,
    masks: dict[tuple[int, float], tuple[MeasurementRecord, ...]],
) -> None:
    rows: list[dict[str, Any]] = []
    for repetition, loss_rate in sorted(masks, key=lambda value: (value[1], value[0])):
        seed = BASE_SEED + repetition - 1
        rows.extend(
            {
                "loss_rate": loss_rate,
                "repetition": repetition,
                "seed": seed,
                "dev_eui": record.dev_eui,
                "measured_at": record.measured_at.isoformat(),
            }
            for record in masks[(repetition, loss_rate)]
        )
    write_csv(path, rows)


def write_mask_sql(
    path: Path,
    masks: dict[tuple[int, float], tuple[MeasurementRecord, ...]],
) -> None:
    values: list[str] = []
    for repetition, loss_rate in sorted(masks, key=lambda value: (value[1], value[0])):
        seed = BASE_SEED + repetition - 1
        loss_percent = round(loss_rate * 100)
        values.extend(
            "(" + ", ".join(
                (
                    str(loss_percent),
                    str(repetition),
                    str(seed),
                    f"'{record.dev_eui}'",
                    f"'{to_db_timestamp(record.measured_at)}'",
                )
            ) + ")"
            for record in masks[(repetition, loss_rate)]
        )

    script = "\n".join(
        (
            "DROP TABLE IF EXISTS experiment_random_omission_masks;",
            "",
            "CREATE TABLE experiment_random_omission_masks (",
            "    loss_percent INTEGER NOT NULL,",
            "    repetition INTEGER NOT NULL,",
            "    seed INTEGER NOT NULL,",
            "    dev_eui TEXT NOT NULL COLLATE NOCASE,",
            "    measured_at TEXT NOT NULL,",
            "    PRIMARY KEY (loss_percent, repetition, dev_eui, measured_at)",
            ");",
            "",
            "INSERT INTO experiment_random_omission_masks (",
            "    loss_percent, repetition, seed, dev_eui, measured_at",
            ") VALUES",
            ",\n".join(values) + ";",
            "",
            "-- Example for applying the first 10 percent mask:",
            "UPDATE measurements",
            f"SET received_at = '{to_db_timestamp(UNAVAILABLE_AT)}'",
            "WHERE EXISTS (",
            "    SELECT 1",
            "    FROM experiment_random_omission_masks AS mask",
            "    WHERE mask.loss_percent = 10",
            "      AND mask.repetition = 1",
            "      AND mask.dev_eui = measurements.dev_eui",
            "      AND mask.measured_at = measurements.measured_at",
            ");",
            "",
        )
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script, encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the random-omission experiment")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE_PATH)
    parser.add_argument("--sql", type=Path, default=DEFAULT_SQL_PATH)
    parser.add_argument("--parameters", type=Path, default=DEFAULT_PARAMETERS_PATH)
    parser.add_argument("--results-directory", type=Path, default=DEFAULT_RESULTS_DIRECTORY)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    build_database(args.database, args.sql)
    connection = connect(args.database)
    all_rows: list[OmissionRow] = []
    try:
        validate_synthetic_database(connection)
        records = experiment_records(connection)
        if len(records) != 720:
            raise ValueError(f"Expected 720 experiment records, found {len(records)}")
        masks = omission_masks(records)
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
    write_masks(args.results_directory / "random_omission_masks.csv", masks)
    write_mask_sql(
        args.results_directory / "appendix_b_random_omission_masks.sql",
        masks,
    )
    write_dataclass_rows(
        args.results_directory / "random_omissions_predictions.csv",
        all_rows,
    )
    write_csv(
        args.results_directory / "random_omissions_repeat_summary.csv",
        repeat_summary,
    )
    write_csv(args.results_directory / "random_omissions_summary.csv", summary)
    plot_random_omission_improvement(
        summary,
        args.results_directory / "figure_4_1_random_omissions_improvement",
    )
    print_summary(summary)


if __name__ == "__main__":
    main()
