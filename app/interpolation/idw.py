from __future__ import annotations

from collections.abc import Sequence

from app.domain import Candidate
from app.interpolation.base import InterpolationStrategy


class IdwStrategy(InterpolationStrategy):
    def effective_distance(self, candidate: Candidate) -> float:
        return candidate.distance_km

    def direct_candidates(self, candidates: Sequence[Candidate]) -> list[Candidate]:
        return [candidate for candidate in candidates if candidate.distance_km == 0.0]

