from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from math import fsum, isfinite

from app.domain import Candidate, Estimate, EstimateStatus


class InterpolationStrategy(ABC):
    def __init__(self, power: float, minimum_stations: int) -> None:
        self._power = power
        self._minimum_stations = minimum_stations

    @abstractmethod
    def effective_distance(self, candidate: Candidate) -> float:
        raise NotImplementedError

    @abstractmethod
    def direct_candidates(self, candidates: Sequence[Candidate]) -> list[Candidate]:
        raise NotImplementedError

    def estimate(self, candidates: Sequence[Candidate]) -> Estimate:
        direct = self.direct_candidates(candidates)
        if direct:
            weights = [1.0 / len(direct)] * len(direct)
            return self._result(direct, weights, EstimateStatus.DIRECT, len(candidates))

        if len(candidates) < self._minimum_stations:
            return Estimate(
                status=EstimateStatus.INSUFFICIENT_DATA,
                value=None,
                station_count=0,
                effective_station_count=None,
                weighted_age_minutes=None,
                candidate_count=len(candidates),
            )

        distances = [self.effective_distance(candidate) for candidate in candidates]
        if any(distance <= 0 or not isfinite(distance) for distance in distances):
            raise ValueError("Effective distances must be finite and positive")
        minimum_distance = min(distances)
        unnormalized = [(minimum_distance / distance) ** self._power for distance in distances]
        total = fsum(unnormalized)
        weights = [weight / total for weight in unnormalized]
        return self._result(candidates, weights, EstimateStatus.INTERPOLATED, len(candidates))

    @staticmethod
    def _result(
        candidates: Sequence[Candidate],
        weights: Sequence[float],
        status: EstimateStatus,
        candidate_count: int,
    ) -> Estimate:
        value = fsum(weight * candidate.value for weight, candidate in zip(weights, candidates))
        effective_count = 1.0 / fsum(weight * weight for weight in weights)
        weighted_age = fsum(
            weight * candidate.age_minutes for weight, candidate in zip(weights, candidates)
        )
        return Estimate(
            status=status,
            value=value,
            station_count=len(candidates),
            effective_station_count=effective_count,
            weighted_age_minutes=weighted_age,
            candidate_count=candidate_count,
        )

