from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.database import Database
from app.dependencies import ServiceContainer
from app.routers import api_router, frontend_router
from app.services.ingestion import MeasurementIngestionService
from app.services.map import MapService
from app.services.mqtt import MqttService
from app.services.stations import StationService


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings = get_settings()
    database = Database(settings.database_path)
    database.initialize(settings.stations)

    station_service = StationService(database, settings.algorithm)
    map_service = MapService(database, settings)
    mqtt_service = MqttService(
        settings.mqtt,
        MeasurementIngestionService(database),
    )
    application.state.services = ServiceContainer(
        settings=settings,
        stations=station_service,
        maps=map_service,
    )
    mqtt_service.start()
    try:
        yield
    finally:
        mqtt_service.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title="Air Quality Monitoring API",
        version="0.1.0",
        lifespan=lifespan,
    )
    static_directory = Path(__file__).resolve().parent / "static"
    application.mount("/static", StaticFiles(directory=static_directory), name="static")
    application.include_router(frontend_router)
    application.include_router(api_router, prefix=settings.api_prefix)
    return application


app = create_app()

