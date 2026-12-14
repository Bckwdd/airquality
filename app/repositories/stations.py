from __future__ import annotations

import sqlite3

from app.domain import Station


class StationRepository:
    @staticmethod
    def list_all(connection: sqlite3.Connection) -> list[Station]:
        rows = connection.execute(
            "SELECT dev_eui, name, latitude, longitude FROM stations ORDER BY name, dev_eui"
        ).fetchall()
        return [
            Station(
                dev_eui=row["dev_eui"],
                name=row["name"],
                latitude=row["latitude"],
                longitude=row["longitude"],
            )
            for row in rows
        ]

    @staticmethod
    def exists(connection: sqlite3.Connection, dev_eui: str) -> bool:
        row = connection.execute(
            "SELECT 1 FROM stations WHERE dev_eui = ?",
            (dev_eui,),
        ).fetchone()
        return row is not None

