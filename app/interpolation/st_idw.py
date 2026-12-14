from __future__ import annotations

from collections.abc import Sequence
from math import hypot

from app.domain import Candidate
from app.interpolation.base import InterpolationStrategy


class FixedStIdwStrategy(InterpolationStrategy):
    def __init__(self, power: float, minimum_stations: int, temporal_lambda: float) -> None:
        super().__init__(power, minimum_stations)
        self._temporal_lambda = temporal_lambda

    def effective_distance(self, candidate: Candidate) -> float:
        return hypot(candidate.distance_km, self._temporal_lambda * candidate.age_minutes)

    def direct_candidates(self, candidates: Sequence[Candidate]) -> list[Candidate]:
        return [
            candidate
            for candidate in candidates
            if candidate.distance_km == 0.0 and candidate.age_minutes == 0.0
        ]


class AdaptiveStIdwStrategy(InterpolationStrategy):
    def effective_distance(self, candidate: Candidate) -> float:
        if candidate.temporal_lambda is None:
            raise ValueError("Adaptive ST-IDW requires a temporal lambda")
        return hypot(candidate.distance_km, candidate.temporal_lambda * candidate.age_minutes)

    def direct_candidates(self, candidates: Sequence[Candidate]) -> list[Candidate]:
        return [
            candidate
            for candidate in candidates
            if candidate.distance_km == 0.0 and candidate.age_minutes == 0.0
        ]

