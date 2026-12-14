from __future__ import annotations

from datetime import timedelta
from statistics import median

from app.config import AlgorithmSettings
from app.domain import Channel, Measurement
from app.repositories.measurements import MeasurementRepository


class AdaptiveLambdaService:
    def __init__(self, settings: AlgorithmSettings) -> None:
        self._settings = settings

    def calculate(
        self,
        connection,
        channel: Channel,
        latest: Measurement,
        available_at,
    ) -> float:
        base = self._settings.lambda_zero[channel.value]
        start = latest.measured_at - timedelta(minutes=self._settings.history_window_minutes)
        history = MeasurementRepository.adaptive_history(
            connection,
            latest.dev_eui,
            channel,
            start,
            latest.measured_at,
            available_at,
        )
        rates: list[float] = []
        for (previous_time, previous_value), (current_time, current_value) in zip(
            history, history[1:]
        ):
            interval_minutes = (current_time - previous_time).total_seconds() / 60.0
            if interval_minutes <= 0 or interval_minutes > self._settings.maximum_interval_minutes:
                continue
            rates.append(abs(current_value - previous_value) / interval_minutes)

        rates = rates[-self._settings.maximum_intervals :]
        if len(rates) < self._settings.minimum_intervals:
            return base

        rate = median(rates)
        minimum = self._settings.lambda_minimum[channel.value]
        maximum = self._settings.lambda_maximum[channel.value]
        reference = self._settings.reference_rate[channel.value]
        return minimum + (maximum - minimum) * rate / (rate + reference)

