from __future__ import annotations

import logging
import sqlite3
from typing import Any

from app.config import MqttSettings
from app.services.ingestion import MeasurementIngestionService, PayloadValidationError
from app.time_utils import utc_now


logger = logging.getLogger(__name__)


class MqttService:
    def __init__(
        self,
        settings: MqttSettings,
        ingestion: MeasurementIngestionService,
    ) -> None:
        self._settings = settings
        self._ingestion = ingestion
        self._client: Any | None = None

    def start(self) -> None:
        if not self._settings.enabled:
            logger.info("MQTT ingestion is disabled")
            return

        try:
            import paho.mqtt.client as mqtt
        except ImportError as exc:
            raise RuntimeError("paho-mqtt is required when MQTT is enabled") from exc

        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=self._settings.client_id,
            protocol=mqtt.MQTTv311,
        )
        if self._settings.username is not None:
            client.username_pw_set(self._settings.username, self._settings.password)
        if self._settings.tls:
            client.tls_set()
        client.enable_logger(logger)
        client.reconnect_delay_set(min_delay=1, max_delay=120)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.connect_async(
            self._settings.host,
            self._settings.port,
            keepalive=self._settings.keepalive,
        )
        client.loop_start()
        self._client = client
        logger.info(
            "MQTT client started for %s:%s",
            self._settings.host,
            self._settings.port,
        )

    def stop(self) -> None:
        if self._client is None:
            return
        self._client.disconnect()
        self._client.loop_stop()
        self._client = None
        logger.info("MQTT client stopped")

    def _on_connect(
        self,
        client: Any,
        userdata: Any,
        flags: Any,
        reason_code: Any,
        properties: Any,
    ) -> None:
        if reason_code.is_failure:
            logger.error("MQTT connection failed: %s", reason_code)
            return
        client.subscribe(self._settings.topic, qos=1)
        logger.info("Subscribed to MQTT topic %s", self._settings.topic)

    @staticmethod
    def _on_disconnect(
        client: Any,
        userdata: Any,
        disconnect_flags: Any,
        reason_code: Any,
        properties: Any,
    ) -> None:
        if reason_code.is_failure:
            logger.warning("Unexpected MQTT disconnect: %s", reason_code)

    def _on_message(self, client: Any, userdata: Any, message: Any) -> None:
        received_at = utc_now()
        try:
            inserted = self._ingestion.ingest_json(message.payload, received_at)
            if inserted:
                logger.info("Measurement accepted from topic %s", message.topic)
        except PayloadValidationError as exc:
            logger.warning("MQTT message rejected from %s: %s", message.topic, exc)
        except sqlite3.Error:
            logger.exception("Database error while processing MQTT message")
        except Exception:
            logger.exception("Unexpected error while processing MQTT message")

