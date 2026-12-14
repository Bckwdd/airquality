from __future__ import annotations

import sqlite3
from datetime import datetime

from app.domain import Channel, Measurement
from app.time_utils import from_db_timestamp, to_db_timestamp


def _measurement(row: sqlite3.Row) -> Measurement:
    return Measurement(
        id=row["id"],
        dev_eui=row["dev_eui"],
        measured_at=from_db_timestamp(row["measured_at"]),
        received_at=from_db_timestamp(row["received_at"]),
        pm1=row["pm1"],
        pm25=row["pm25"],
        pm10=row["pm10"],
        temperature=row["temperature"],
        humidity=row["humidity"],
    )


class MeasurementRepository:
    COLUMNS = (
        "id, dev_eui, measured_at, received_at, "
        "pm1, pm25, pm10, temperature, humidity"
    )

    @classmethod
    def insert(cls, connection: sqlite3.Connection, value: Measurement) -> bool:
        cursor = connection.execute(
            """
            INSERT INTO measurements (
                dev_eui, measured_at, received_at,
                pm1, pm25, pm10, temperature, humidity
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(dev_eui, measured_at) DO NOTHING
            """,
            (
                value.dev_eui,
                to_db_timestamp(value.measured_at),
                to_db_timestamp(value.received_at),
                value.pm1,
                value.pm25,
                value.pm10,
                value.temperature,
                value.humidity,
            ),
        )
        return cursor.rowcount == 1

    @classmethod
    def get_by_identity(
        cls,
        connection: sqlite3.Connection,
        dev_eui: str,
        measured_at: datetime,
    ) -> Measurement | None:
        row = connection.execute(
            f"SELECT {cls.COLUMNS} FROM measurements WHERE dev_eui = ? AND measured_at = ?",
            (dev_eui, to_db_timestamp(measured_at)),
        ).fetchone()
        return _measurement(row) if row is not None else None

    @classmethod
    def list_history(
        cls,
        connection: sqlite3.Connection,
        dev_eui: str,
        from_time: datetime,
        to_time: datetime,
        available_at: datetime,
        limit: int,
    ) -> list[Measurement]:
        rows = connection.execute(
            f"""
            SELECT {cls.COLUMNS}
            FROM measurements
            WHERE dev_eui = ?
              AND measured_at >= ?
              AND measured_at <= ?
              AND received_at <= ?
            ORDER BY measured_at ASC
            LIMIT ?
            """,
            (
                dev_eui,
                to_db_timestamp(from_time),
                to_db_timestamp(to_time),
                to_db_timestamp(available_at),
                limit,
            ),
        ).fetchall()
        return [_measurement(row) for row in rows]

    @classmethod
    def latest_by_station_and_channel(
        cls,
        connection: sqlite3.Connection,
        channel: Channel,
        at: datetime,
    ) -> dict[str, Measurement]:
        channel_name = channel.value
        rows = connection.execute(
            f"""
            WITH ranked AS (
                SELECT {cls.COLUMNS},
                       ROW_NUMBER() OVER (
                           PARTITION BY dev_eui
                           ORDER BY measured_at DESC, id DESC
                       ) AS position
                FROM measurements
                WHERE measured_at <= ?
                  AND received_at <= ?
                  AND {channel_name} IS NOT NULL
            )
            SELECT {cls.COLUMNS}
            FROM ranked
            WHERE position = 1
            """,
            (to_db_timestamp(at), to_db_timestamp(at)),
        ).fetchall()
        return {row["dev_eui"].lower(): _measurement(row) for row in rows}

    @classmethod
    def adaptive_history(
        cls,
        connection: sqlite3.Connection,
        dev_eui: str,
        channel: Channel,
        start: datetime,
        end: datetime,
        available_at: datetime,
    ) -> list[tuple[datetime, float]]:
        channel_name = channel.value
        rows = connection.execute(
            f"""
            SELECT measured_at, {channel_name} AS value
            FROM measurements
            WHERE dev_eui = ?
              AND measured_at >= ?
              AND measured_at <= ?
              AND received_at <= ?
              AND {channel_name} IS NOT NULL
            ORDER BY measured_at ASC, id ASC
            """,
            (
                dev_eui,
                to_db_timestamp(start),
                to_db_timestamp(end),
                to_db_timestamp(available_at),
            ),
        ).fetchall()
        return [(from_db_timestamp(row["measured_at"]), row["value"]) for row in rows]

