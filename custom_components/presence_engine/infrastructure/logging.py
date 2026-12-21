"""Structured JSON logger with bilingual I18n message keys."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from typing import Any


class StructuredJsonLogger:
    """Emits machine-parsable JSON logs compliant with Better Stack standards."""

    def __init__(self, logger_name: str = "custom_components.presence_engine") -> None:
        self._logger = logging.getLogger(logger_name)
        self._service = "presence_engine"

    def debug(
        self, i18n_key: str, request_id: str, metadata: dict[str, Any] | None = None
    ) -> None:
        if self._logger.isEnabledFor(logging.DEBUG):
            self._logger.debug(self._format("DEBUG", i18n_key, request_id, metadata))

    def info(
        self, i18n_key: str, request_id: str, metadata: dict[str, Any] | None = None
    ) -> None:
        if self._logger.isEnabledFor(logging.INFO):
            self._logger.info(self._format("INFO", i18n_key, request_id, metadata))

    def warn(
        self, i18n_key: str, request_id: str, metadata: dict[str, Any] | None = None
    ) -> None:
        if self._logger.isEnabledFor(logging.WARNING):
            self._logger.warning(self._format("WARN", i18n_key, request_id, metadata))

    def error(
        self,
        i18n_key: str,
        request_id: str,
        exc: Exception,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        payload = self._format("ERROR", i18n_key, request_id, metadata, exc=exc)
        self._logger.error(payload, exc_info=exc)

    def _format(
        self,
        level: str,
        i18n_key: str,
        request_id: str,
        metadata: dict[str, Any] | None,
        exc: Exception | None = None,
    ) -> str:
        record: dict[str, Any] = {
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "level": level,
            "service": self._service,
            "requestId": request_id,
            "messageKey": i18n_key,
        }
        if metadata:
            record["context"] = metadata
        if exc is not None:
            record["errorType"] = type(exc).__name__
            record["errorMessage"] = str(exc)
        return json.dumps(record, sort_keys=True, default=str)
