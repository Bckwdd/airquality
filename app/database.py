from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app.config import StationSeed


SCHEMA = """
CREATE TABLE IF NOT EXISTS stations (
    dev_eui TEXT PRIMARY KEY COLLATE NOCASE,
    name TEXT NOT NULL,
    latitude REAL NOT NULL CHECK (latitude BETWEEN -90.0 AND 90.0),
    longitude REAL NOT NULL CHECK (longitude BETWEEN -180.0 AND 180.0)
);

CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dev_eui TEXT NOT NULL COLLATE NOCASE,
    measured_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    pm1 REAL CHECK (pm1 IS NULL OR pm1 >= 0.0),
    pm25 REAL CHECK (pm25 IS NULL OR pm25 >= 0.0),
    pm10 REAL CHECK (pm10 IS NULL OR pm10 >= 0.0),
    temperature REAL,
    humidity REAL CHECK (humidity IS NULL OR humidity BETWEEN 0.0 AND 100.0),
    FOREIGN KEY (dev_eui) REFERENCES stations(dev_eui) ON UPDATE CASCADE ON DELETE RESTRICT,
    UNIQUE (dev_eui, measured_at)
);

CREATE INDEX IF NOT EXISTS idx_measurements_station_measured
    ON measurements (dev_eui, measured_at DESC);
CREATE INDEX IF NOT EXISTS idx_measurements_received
    ON measurements (received_at);
CREATE INDEX IF NOT EXISTS idx_measurements_measured_received
    ON measurements (measured_at, received_at);
"""


class Database:
    def __init__(self, path: Path) -> None:
        self._path = path.resolve()

    @property
    def path(self) -> Path:
        return self._path

    def initialize(self, stations: tuple[StationSeed, ...]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.executescript(SCHEMA)
            for station in stations:
                connection.execute(
                    """
                    INSERT INTO stations (dev_eui, name, latitude, longitude)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(dev_eui) DO NOTHING
                    """,
                    (station.dev_eui, station.name, station.latitude, station.longitude),
                )
            connection.commit()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    @contextmanager
    def read_snapshot(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            connection.execute("BEGIN")
            yield connection
            connection.rollback()
        finally:
            connection.close()

    @contextmanager
    def write_connection(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

