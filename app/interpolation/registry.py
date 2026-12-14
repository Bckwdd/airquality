from __future__ import annotations

from app.config import AlgorithmSettings
from app.domain import Channel, Method
from app.interpolation.base import InterpolationStrategy
from app.interpolation.idw import IdwStrategy
from app.interpolation.st_idw import AdaptiveStIdwStrategy, FixedStIdwStrategy


class StrategyRegistry:
    def __init__(self, settings: AlgorithmSettings) -> None:
        self._settings = settings

    def get(self, channel: Channel, method: Method) -> InterpolationStrategy:
        if not channel.is_pm and method is not Method.IDW:
            raise ValueError("Temperature and humidity support only IDW")
        if method is Method.IDW:
            return IdwStrategy(self._settings.power, self._settings.minimum_stations)
        if method is Method.ST_IDW:
            return FixedStIdwStrategy(
                self._settings.power,
                self._settings.minimum_stations,
                self._settings.lambda_zero[channel.value],
            )
        return AdaptiveStIdwStrategy(
            self._settings.power,
            self._settings.minimum_stations,
        )

