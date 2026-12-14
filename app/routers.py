from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.dependencies import ServiceContainer, get_services
from app.domain import Channel, Method
from app.schemas import (
    BoundsResponse,
    ConfigResponse,
    MapResponse,
    MeasurementResponse,
    StationMeasurementsResponse,
    StationResponse,
)
from app.services.map import GridTooLargeError
from app.services.stations import StationNotFoundError
from app.time_utils import evaluation_time, utc_parameter


TEMPLATES_DIRECTORY = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=TEMPLATES_DIRECTORY)

CHANNEL_LABELS = {
    Channel.PM1: "PM1.0",
    Channel.PM25: "PM2.5",
    Channel.PM10: "PM10",
    Channel.TEMPERATURE: "Температура",
    Channel.HUMIDITY: "Вологість",
}

frontend_router = APIRouter(include_in_schema=False)
api_router = APIRouter()


@frontend_router.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    services: ServiceContainer = Depends(get_services),
) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"api_prefix": services.settings.api_prefix},
    )


@frontend_router.get("/ui/stations/{dev_eui}", response_class=HTMLResponse)
def station_details(
    request: Request,
    dev_eui: str,
    at: datetime,
    channel: Channel,
    services: ServiceContainer = Depends(get_services),
) -> HTMLResponse:
    evaluated_at = evaluation_time(at)
    normalized_dev_eui = dev_eui.strip().lower()
    station = next(
        (
            item
            for item in services.stations.list_at(evaluated_at)
            if item.dev_eui.lower() == normalized_dev_eui
        ),
        None,
    )
    if station is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Station not found",
        )
    return templates.TemplateResponse(
        request=request,
        name="station_details.html",
        context={
            "station": station,
            "evaluated_at": evaluated_at,
            "selected_channel": channel,
            "channel_labels": CHANNEL_LABELS,
        },
    )


@api_router.get("/config", response_model=ConfigResponse, tags=["config"])
def configuration(
    services: ServiceContainer = Depends(get_services),
) -> ConfigResponse:
    settings = services.settings
    grid = settings.grid
    return ConfigResponse(
        time_step_minutes=settings.time_step_minutes,
        bounds=BoundsResponse(
            min_latitude=grid.min_latitude,
            min_longitude=grid.min_longitude,
            max_latitude=grid.max_latitude,
            max_longitude=grid.max_longitude,
        ),
    )


@api_router.get("/map", response_model=MapResponse, tags=["map"])
def calculate_map(
    channel: Channel,
    at: datetime | None = None,
    method: Method | None = None,
    services: ServiceContainer = Depends(get_services),
) -> MapResponse:
    evaluated_at = evaluation_time(at)
    selected_method = method or (Method.ADAPTIVE if channel.is_pm else Method.IDW)
    try:
        return services.maps.calculate(channel, selected_method, evaluated_at)
    except (ValueError, GridTooLargeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@api_router.get("/stations", response_model=list[StationResponse], tags=["stations"])
def list_stations(
    at: datetime | None = None,
    services: ServiceContainer = Depends(get_services),
) -> list[StationResponse]:
    evaluated_at = evaluation_time(at)
    return services.stations.list_at(evaluated_at)


@api_router.get(
    "/stations/{dev_eui}/measurements",
    response_model=StationMeasurementsResponse,
    tags=["stations"],
)
def station_measurements(
    dev_eui: str,
    from_time: Annotated[datetime, Query(alias="from")],
    to_time: Annotated[datetime, Query(alias="to")],
    at: datetime | None = None,
    services: ServiceContainer = Depends(get_services),
) -> StationMeasurementsResponse:
    available_at = evaluation_time(at)
    start = utc_parameter(from_time, "from")
    requested_end = utc_parameter(to_time, "to")
    end = min(requested_end, available_at)
    if start > end:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The requested history range is empty or reversed",
        )
    if end - start > timedelta(days=services.settings.history_max_days):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"History range cannot exceed {services.settings.history_max_days} days",
        )

    normalized_dev_eui = dev_eui.strip().lower()
    try:
        measurements = services.stations.history(
            normalized_dev_eui,
            start,
            end,
            available_at,
            services.settings.history_max_rows,
        )
    except StationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Station not found",
        ) from exc

    return StationMeasurementsResponse(
        dev_eui=normalized_dev_eui,
        available_at=available_at,
        from_time=start,
        to_time=end,
        measurements=[
            MeasurementResponse(
                measured_at=item.measured_at,
                received_at=item.received_at,
                pm1=item.pm1,
                pm25=item.pm25,
                pm10=item.pm10,
                temperature=item.temperature,
                humidity=item.humidity,
            )
            for item in measurements
        ],
    )
