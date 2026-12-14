from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from app.repositories.stations import StationRepository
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
from experiments.evaluation import EvaluationRow, evaluate, summarize
from experiments.export import write_csv, write_dataclass_rows


DEFAULT_DATABASE_PATH = DEFAULT_RESULTS_DIRECTORY / "full_flow.sqlite3"


def run_experiment(
    connection: sqlite3.Connection,
    parameters_path: Path,
) -> list[EvaluationRow]:
    stations = StationRepository.list_all(connection)
    if len(stations) != 5:
        raise ValueError(
            f"The full-flow experiment requires 5 stations, found {len(stations)}"
        )
    return evaluate(
        connection,
        algorithm_settings(parameters_path),
        stations,
        projected_distances(stations),
        measurement_times(),
        CHANNELS,
        RECEIPT_DELAY,
        require_complete_current_flow=True,
    )


def print_summary(summaries: list[dict[str, object]]) -> None:
    print(
        f"{'channel':<8} {'method':<10} {'MAE':>10} "
        f"{'RMSE':>10} {'coverage':>10}"
    )
    for item in summaries:
        print(
            f"{item['channel']:<8} {item['method']:<10} "
            f"{item['mae']:>10.6f} {item['rmse']:>10.6f} "
            f"{item['coverage']:>10.4f}"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the complete-flow interpolation experiment"
    )
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE_PATH)
    parser.add_argument("--sql", type=Path, default=DEFAULT_SQL_PATH)
    parser.add_argument("--results-directory", type=Path, default=DEFAULT_RESULTS_DIRECTORY)
    parser.add_argument("--parameters", type=Path, default=DEFAULT_PARAMETERS_PATH)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    build_database(args.database, args.sql)
    connection = connect(args.database)
    try:
        validate_synthetic_database(connection)
        rows = run_experiment(connection, args.parameters)
    finally:
        connection.close()

    summaries = summarize(rows, CHANNELS)
    write_dataclass_rows(args.results_directory / "full_flow_predictions.csv", rows)
    write_csv(args.results_directory / "full_flow_summary.csv", summaries)
    print_summary(summaries)


if __name__ == "__main__":
    main()
