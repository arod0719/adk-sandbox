"""Persistent session service factory with Raspberry Pi SQLite & GCP Vertex AI support."""

from __future__ import annotations

import logging

from google.adk.sessions import BaseSessionService

from .config import Settings

logger = logging.getLogger("gaming_assistant.sessions")


def build_session_service(settings: Settings) -> BaseSessionService:
  """Creates the configured persistent ADK SessionService.

  Selection priority:
    1. `VertexAiSessionService` when `VERTEX_AGENT_ENGINE_ID` (or an
       `agentengine://` URI) is configured for Google Cloud deployments.
    2. `DatabaseSessionService` backed by SQLite (`sqlite+aiosqlite:///...`) on
       Raspberry Pi / homelab or PostgreSQL (`postgresql+asyncpg://...`) on
       Cloud SQL.
    3. Graceful runtime fallback only if optional DB drivers (`sqlalchemy` /
       `aiosqlite`) have not yet been installed after a `git pull` on the Pi.

  Args:
      settings: Loaded application runtime settings.

  Returns:
      Configured `BaseSessionService` instance.
  """
  uri = settings.session_service_uri.strip()

  if settings.vertex_agent_engine_id or uri.startswith("agentengine://"):
    from google.adk.sessions import VertexAiSessionService

    engine_id = settings.vertex_agent_engine_id or uri.removeprefix(
        "agentengine://"
    )
    logger.info(
        "Using VertexAiSessionService for managed persistent sessions",
        extra={
            "event": "session_service_init",
            "backend": "vertex_ai",
            "location": settings.gcp_location,
        },
    )
    return VertexAiSessionService(
        project=settings.gcp_project,
        location=settings.gcp_location,
        agent_engine_id=engine_id,
    )

  try:
    from google.adk.sessions import DatabaseSessionService

    service = DatabaseSessionService(db_url=uri)
    backend = "postgresql" if uri.startswith("postgresql") else "sqlite"
    logger.info(
        "Using DatabaseSessionService for persistent sessions",
        extra={"event": "session_service_init", "backend": backend},
    )
    return service
  except (ImportError, ModuleNotFoundError) as exc:
    # Keep Raspberry Pi homelab booting cleanly even if user pulled code before
    # running `pip install -r requirements.txt`.
    from google.adk.sessions import InMemorySessionService

    logger.warning(
        "DatabaseSessionService driver unavailable; falling back until "
        "`pip install -r requirements.txt` is run",
        extra={
            "event": "session_service_fallback",
            "error_type": type(exc).__name__,
        },
    )
    return InMemorySessionService()
