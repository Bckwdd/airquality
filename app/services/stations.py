from __future__ import annotations

from datetime import datetime

from app.config import AlgorithmSettings
from app.database import Database
from app.domain import Channel
from app.repositories.measurements import MeasurementRepository
from app.repositories.stations import StationRepository
from app.schemas import ChannelReading, StationResponse


class StationNotFoundError(LookupError):
    pass


class StationService:
    def __init__(self, database: Database, algorithm: AlgorithmSettings) -> None:
        self._database = database
        self._algorithm = algorithm

    def list_at(self, at: datetime) -> list[StationResponse]:
        with self._database.read_snapshot() as connection:
            stations = StationRepository.list_all(connection)
            latest_by_channel = {
                channel: MeasurementRepository.latest_by_station_and_channel(
                    connection, channel, at
                )
                for channel in Channel
            }

        responses: list[StationResponse] = []
        for station in stations:
            channels: dict[Channel, ChannelReading | None] = {}
            for channel in Channel:
                measurement = latest_by_channel[channel].get(station.dev_eui.lower())
                value = measurement.value_for(channel) if measurement is not None else None
                if measurement is None or value is None:
                    channels[channel] = None
                    continue
                age = (at - measurement.measured_at).total_seconds() / 60.0
                channels[channel] = ChannelReading(
                    value=value,
                    measured_at=measurement.measured_at,
                    received_at=measurement.received_at,
                    age_minutes=age,
                    is_fresh=age <= self._algorithm.max_age_minutes[channel.value],
                )
            responses.append(
                StationResponse(
                    dev_eui=station.dev_eui,
                    name=station.name,
                    latitude=station.latitude,
                    longitude=station.longitude,
                    channels=channels,
                )
            )
        return responses

    def history(
        self,
        dev_eui: str,
        from_time: datetime,
        to_time: datetime,
        available_at: datetime,
        limit: int,
    ):
        with self._database.read_snapshot() as connection:
            if not StationRepository.exists(connection, dev_eui):
                raise StationNotFoundError(dev_eui)
            return MeasurementRepository.list_history(
                connection,
                dev_eui,
                from_time,
                to_time,
                available_at,
                limit,
            )

