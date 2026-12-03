"""Structured JSON logging and OpenTelemetry distributed tracing setup.

Runs zero-dependency structured JSON logging + local OpenTelemetry spans on the
Raspberry Pi, and optionally attaches Google Cloud Logging and Cloud Trace
exporters (`CloudTraceSpanExporter`) when running on GCP.
"""

from __future__ import annotations

import json
import logging
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

from .config import Settings
from .pii import redact_pii_payload, redact_pii_text

_RESERVED_LOG_ATTRS = frozenset({
    "args",
    "asctime",
    "created",
    "exc_info",
    "exc_text",
    "filename",
    "funcName",
    "levelname",
    "levelno",
    "lineno",
    "module",
    "msecs",
    "message",
    "msg",
    "name",
    "pathname",
    "process",
    "processName",
    "relativeCreated",
    "stack_info",
    "thread",
    "threadName",
    "taskName",
})

_TRACING_CONFIGURED = False
_LOGGING_CONFIGURED = False


class JsonFormatter(logging.Formatter):
  """Structured JSON log formatter with automatic PII redaction and trace IDs."""

  def __init__(self, *, use_cloud_dlp: bool = False) -> None:
    super().__init__()
    self._use_cloud_dlp = use_cloud_dlp

  def format(self, record: logging.LogRecord) -> str:
    payload: dict[str, Any] = {
        "timestamp": datetime.fromtimestamp(
            record.created, tz=timezone.utc
        ).isoformat(),
        "severity": record.levelname,
        "logger": record.name,
        "message": redact_pii_text(
            record.getMessage(), use_cloud_dlp=self._use_cloud_dlp
        ),
    }

    # Correlate every structured log line with the active OpenTelemetry span.
    span = trace.get_current_span()
    span_ctx = span.get_span_context() if span else None
    if span_ctx and span_ctx.is_valid:
      payload["trace_id"] = format(span_ctx.trace_id, "032x")
      payload["span_id"] = format(span_ctx.span_id, "016x")

    extra_fields = {
        key: value
        for key, value in record.__dict__.items()
        if key not in _RESERVED_LOG_ATTRS and not key.startswith("_")
    }
    if extra_fields:
      payload.update(
          redact_pii_payload(
              extra_fields, use_cloud_dlp=self._use_cloud_dlp
          )
      )

    if record.exc_info:
      payload["exception"] = redact_pii_text(
          self.formatException(record.exc_info),
          use_cloud_dlp=self._use_cloud_dlp,
      )

    return json.dumps(payload, default=str)


def configure_logging(settings: Settings) -> logging.Logger:
  """Configures structured JSON logging and optional Google Cloud Logging."""
  global _LOGGING_CONFIGURED
  root_logger = logging.getLogger("gaming_assistant")
  level = getattr(logging, settings.log_level, logging.INFO)
  root_logger.setLevel(level)

  if not _LOGGING_CONFIGURED:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter(use_cloud_dlp=settings.enable_cloud_dlp))
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.propagate = False

    if settings.enable_cloud_logging and settings.gcp_project:
      try:
        import google.cloud.logging as cloud_logging  # type: ignore[import-untyped]
        from google.cloud.logging.handlers import StructuredLogHandler  # type: ignore[import-untyped]

        client = cloud_logging.Client(project=settings.gcp_project)
        client.setup_logging(log_level=level)
        root_logger.addHandler(StructuredLogHandler())
      except ImportError:
        root_logger.info(
            "google-cloud-logging not installed; using local JSON logging",
            extra={"event": "cloud_logging_skipped"},
        )
      except Exception as exc:  # noqa: BLE001
        root_logger.warning(
            "Cloud Logging init failed; keeping local JSON handler",
            extra={
                "event": "cloud_logging_error",
                "error_type": type(exc).__name__,
            },
        )
    _LOGGING_CONFIGURED = True

  return root_logger


def configure_tracing(settings: Settings) -> trace.Tracer:
  """Initializes OpenTelemetry tracing with optional Cloud Trace export."""
  global _TRACING_CONFIGURED
  if not _TRACING_CONFIGURED:
    resource = Resource.create({
        "service.name": settings.app_name,
        "service.version": "2.0.0",
    })
    provider = TracerProvider(resource=resource)

    if settings.enable_cloud_trace and settings.gcp_project:
      try:
        from opentelemetry.exporter.cloud_trace import (  # type: ignore[import-untyped]
            CloudTraceSpanExporter,
        )

        exporter = CloudTraceSpanExporter(project_id=settings.gcp_project)
        provider.add_span_processor(BatchSpanProcessor(exporter))
      except ImportError:
        logging.getLogger("gaming_assistant").info(
            "CloudTraceSpanExporter not installed; tracing locally via OTel",
            extra={"event": "cloud_trace_fallback"},
        )
      except Exception as exc:  # noqa: BLE001
        logging.getLogger("gaming_assistant").warning(
            "Cloud Trace exporter init failed; continuing with local OTel",
            extra={
                "event": "cloud_trace_error",
                "error_type": type(exc).__name__,
            },
        )
    else:
      # Lightweight in-process span processor for local dev/tests when Cloud Trace is off.
      try:
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
            InMemorySpanExporter,
        )

        provider.add_span_processor(SimpleSpanProcessor(InMemorySpanExporter()))
      except Exception:  # noqa: BLE001
        pass

    trace.set_tracer_provider(provider)
    _TRACING_CONFIGURED = True

  return trace.get_tracer("gaming_assistant")


def get_tracer() -> trace.Tracer:
  """Returns the OpenTelemetry tracer for the Gaming Assistant."""
  return trace.get_tracer("gaming_assistant")


@contextmanager
def traced_span(
    name: str, attributes: Optional[dict[str, Any]] = None
) -> Iterator[trace.Span]:
  """Creates an OpenTelemetry span with PII-redacted attributes."""
  tracer = get_tracer()
  with tracer.start_as_current_span(name) as span:
    if attributes:
      safe_attrs = redact_pii_payload(attributes)
      for key, value in safe_attrs.items():
        if value is not None:
          span.set_attribute(key, str(value))
    yield span
