from __future__ import annotations

import csv
from dataclasses import fields
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any


def serialized(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return value


def write_dataclass_rows(path: Path, rows: list[Any]) -> None:
    if not rows:
        raise ValueError("At least one row is required")
    names = [field.name for field in fields(rows[0])]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=names)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {name: serialized(getattr(row, name)) for name in names}
            )


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ValueError("At least one row is required")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
