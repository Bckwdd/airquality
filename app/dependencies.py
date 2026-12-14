from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from app.config import Settings
from app.services.map import MapService
from app.services.stations import StationService


@dataclass(frozen=True, slots=True)
class ServiceContainer:
    settings: Settings
    stations: StationService
    maps: MapService


def get_services(request: Request) -> ServiceContainer:
    return request.app.state.services

