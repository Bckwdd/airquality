from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


os.environ.setdefault(
    "MPLCONFIGDIR",
    str(Path(tempfile.gettempdir()) / "air_quality_matplotlib"),
)

import matplotlib


matplotlib.use("Agg")

from matplotlib import pyplot as plt
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter


METHOD_ORDER = ("idw", "st_idw", "adaptive")
METHOD_LABELS = {
    "idw": "IDW",
    "st_idw": "Фіксований ST-IDW",
    "adaptive": "Адаптивний ST-IDW",
}
METHOD_STYLES = {
    "idw": {"color": "#4C78A8", "marker": "o", "linestyle": "-"},
    "st_idw": {"color": "#F58518", "marker": "s", "linestyle": "--"},
    "adaptive": {"color": "#2A9D8F", "marker": "^", "linestyle": "-."},
}

UKRAINIAN_DECIMAL_FORMATTER = FuncFormatter(
    lambda value, _: f"{value:g}".replace(".", ",")
)


def plot_random_omission_improvement(
    rows: Sequence[Mapping[str, Any]],
    output_base: Path,
) -> Path:
    expected_loss_rates = (0.10, 0.20, 0.40)
    compared_methods = ("st_idw", "adaptive")
    indexed = _index_rows(rows, "loss_rate")
    x_positions = list(range(len(expected_loss_rates)))
    bar_width = 0.34

    with plt.rc_context(_publication_style()):
        figure, axes = plt.subplots(figsize=(7.2, 4.4), constrained_layout=True)
        maximum_improvement = 0.0

        for method_index, method in enumerate(compared_methods):
            values: list[float] = []
            for loss_rate in expected_loss_rates:
                idw_mae = float(indexed[("idw", loss_rate)]["mean_mae"])
                method_mae = float(indexed[(method, loss_rate)]["mean_mae"])
                values.append((idw_mae - method_mae) / idw_mae * 100)

            maximum_improvement = max(maximum_improvement, *values)
            offset = (method_index - 0.5) * bar_width
            bars = axes.bar(
                [position + offset for position in x_positions],
                values,
                width=bar_width,
                label=METHOD_LABELS[method],
                color=METHOD_STYLES[method]["color"],
            )
            axes.bar_label(
                bars,
                labels=[f"{value:.2f}%".replace(".", ",") for value in values],
                padding=3,
                fontsize=8,
            )

        _configure_axes(
            axes,
            x_label="Частка пропущених повідомлень, %",
            y_label="Зменшення MAE відносно IDW, %",
            x_ticks=x_positions,
            x_tick_labels=["10", "20", "40"],
        )
        axes.set_ylim(0, maximum_improvement * 1.22)
        return _save_figure(figure, output_base)


def plot_fast_phase_delivery_mae(
    rows: Sequence[Mapping[str, Any]],
    output_base: Path,
) -> Path:
    expected_delays = (5, 20, 40)
    fast_rows = [row for row in rows if row["phase"] == "fast"]
    indexed = _index_rows(fast_rows, "delay_minutes")

    with plt.rc_context(_publication_style()):
        figure, axes = plt.subplots(figsize=(7.2, 4.4), constrained_layout=True)
        for method in METHOD_ORDER:
            method_rows = _ordered_rows(indexed, method, expected_delays)
            axes.plot(
                [int(row["delay_minutes"]) for row in method_rows],
                [float(row["mean_mae"]) for row in method_rows],
                label=METHOD_LABELS[method],
                linewidth=1.8,
                markersize=6,
                **METHOD_STYLES[method],
            )

        _configure_axes(
            axes,
            x_label="Затримка доставки, хв",
            y_label="MAE, мкг/м³",
            x_ticks=list(expected_delays),
        )
        return _save_figure(figure, output_base)


def _index_rows(
    rows: Sequence[Mapping[str, Any]],
    x_field: str,
) -> dict[tuple[str, float], Mapping[str, Any]]:
    indexed: dict[tuple[str, float], Mapping[str, Any]] = {}
    for row in rows:
        key = (str(row["method"]), float(row[x_field]))
        if key in indexed:
            raise ValueError(f"Duplicate plot row for method={key[0]}, {x_field}={key[1]}")
        indexed[key] = row
    return indexed


def _ordered_rows(
    indexed: Mapping[tuple[str, float], Mapping[str, Any]],
    method: str,
    x_values: Sequence[float],
) -> list[Mapping[str, Any]]:
    missing = [value for value in x_values if (method, float(value)) not in indexed]
    if missing:
        raise ValueError(f"Missing plot rows for method={method}: {missing}")
    return [indexed[(method, float(value))] for value in x_values]


def _configure_axes(
    axes: Axes,
    *,
    x_label: str,
    y_label: str,
    x_ticks: list[float],
    x_tick_labels: list[str] | None = None,
) -> None:
    axes.set_xlabel(x_label)
    axes.set_ylabel(y_label)
    axes.set_xticks(x_ticks, labels=x_tick_labels)
    axes.set_ylim(bottom=0)
    axes.yaxis.set_major_formatter(UKRAINIAN_DECIMAL_FORMATTER)
    axes.grid(axis="y", color="#D7DCE2", linewidth=0.8, alpha=0.8)
    axes.set_axisbelow(True)
    axes.legend(loc="upper left", frameon=True)
    axes.spines["top"].set_visible(False)
    axes.spines["right"].set_visible(False)


def _publication_style() -> dict[str, object]:
    return {
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "axes.labelsize": 10,
        "legend.fontsize": 9,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "savefig.facecolor": "white",
    }


def _save_figure(figure: Figure, output_base: Path) -> Path:
    output_base.parent.mkdir(parents=True, exist_ok=True)
    png_path = output_base.with_suffix(".png")
    figure.savefig(png_path, dpi=300, bbox_inches="tight")
    plt.close(figure)
    return png_path
