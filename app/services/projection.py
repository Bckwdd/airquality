from __future__ import annotations

from dataclasses import dataclass
from math import cos, degrees, radians


EARTH_RADIUS_M = 6_371_008.8


@dataclass(frozen=True, slots=True)
class LocalMetricProjection:
    origin_latitude: float
    origin_longitude: float

    @property
    def _origin_latitude_radians(self) -> float:
        return radians(self.origin_latitude)

    def forward(self, latitude: float, longitude: float) -> tuple[float, float]:
        x = (
            EARTH_RADIUS_M
            * radians(longitude - self.origin_longitude)
            * cos(self._origin_latitude_radians)
        )
        y = EARTH_RADIUS_M * radians(latitude - self.origin_latitude)
        return x, y

    def inverse(self, x: float, y: float) -> tuple[float, float]:
        latitude = self.origin_latitude + degrees(y / EARTH_RADIUS_M)
        longitude = self.origin_longitude + degrees(
            x / (EARTH_RADIUS_M * cos(self._origin_latitude_radians))
        )
        return latitude, longitude

