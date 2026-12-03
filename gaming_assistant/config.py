"""Centralized configuration and Secret Manager / .env credential loading.

Designed to work identically on a local Raspberry Pi / homelab (using `.env`
and local SQLite persistence with zero GCP dependencies) and on Google Cloud
(using Secret Manager, Vertex AI / Cloud SQL, Cloud Logging, and Cloud Trace).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent


def load_local_env() -> None:
  """Loads environment variables from standard homelab and repository `.env` paths."""
  candidate_paths = [
      REPO_ROOT / ".env",
      PACKAGE_DIR / ".env",
      Path("/home/raspberrypi4/ADK/.env"),
      Path("/home/raspberrypi4/ADK/rocket_league/.env"),
      Path.cwd() / ".env",
  ]
  for env_path in candidate_paths:
    if env_path.is_file():
      load_dotenv(env_path, override=False)


load_local_env()


def _parse_bool(raw: Optional[str], default: bool = False) -> bool:
  if raw is None:
    return default
  return raw.strip().lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=32)
def get_secret(
    secret_name: str,
    env_var: str,
    project_id: Optional[str] = None,
) -> Optional[str]:
  """Retrieves a secret from Google Cloud Secret Manager or falls back to env vars.

  When `USE_SECRET_MANAGER=true` and `GOOGLE_CLOUD_PROJECT` is configured,
  fetches the latest version via Secret Manager. Otherwise (including all
  Raspberry Pi / homelab runs), reads from the local environment / `.env`.

  Args:
      secret_name: Secret ID in Google Cloud Secret Manager.
      env_var: Environment variable name used locally or as fallback.
      project_id: Optional GCP project ID override.

  Returns:
      The secret string value if configured, otherwise None.
  """
  env_val = os.getenv(env_var)
  use_sm = _parse_bool(os.getenv("USE_SECRET_MANAGER"), default=False)
  gcp_project = project_id or os.getenv("GOOGLE_CLOUD_PROJECT")

  if use_sm and gcp_project:
    try:
      from google.cloud import secretmanager  # type: ignore[import-untyped]

      client = secretmanager.SecretManagerServiceClient()
      resource = (
          f"projects/{gcp_project}/secrets/{secret_name}/versions/latest"
      )
      response = client.access_secret_version(request={"name": resource})
      value = response.payload.data.decode("utf-8").strip()
      if value:
        return value
    except ImportError:
      logger.warning(
          "google-cloud-secret-manager not installed; falling back to env var",
          extra={"event": "secret_manager_fallback", "env_var": env_var},
      )
    except Exception as exc:  # noqa: BLE001
      logger.warning(
          "Secret Manager lookup failed; falling back to env var",
          extra={
              "event": "secret_manager_error",
              "secret_name": secret_name,
              "error_type": type(exc).__name__,
          },
      )

  return env_val.strip() if env_val else None


def _default_sqlite_uri() -> str:
  data_dir = Path(os.getenv("ADK_DATA_DIR", str(REPO_ROOT / ".adk")))
  data_dir.mkdir(parents=True, exist_ok=True)
  return f"sqlite+aiosqlite:///{data_dir / 'sessions.db'}"


def _default_memory_db_path() -> Path:
  data_dir = Path(os.getenv("ADK_DATA_DIR", str(REPO_ROOT / ".adk")))
  data_dir.mkdir(parents=True, exist_ok=True)
  return data_dir / "memory.db"


@dataclass(frozen=True)
class Settings:
  """Runtime settings for the Gaming Assistant ADK application."""

  app_name: str
  fast_model: str
  pro_model: str
  summarizer_model: str
  fast_thinking_level: str
  deep_thinking_level: str
  use_vertex_ai: bool
  gcp_project: Optional[str]
  gcp_location: str
  vertex_agent_engine_id: Optional[str]
  session_service_uri: str
  memory_backend: str
  memory_db_path: Path
  enable_cloud_trace: bool
  enable_cloud_logging: bool
  enable_cloud_dlp: bool
  compaction_interval: int
  compaction_overlap: int
  compaction_token_threshold: int
  ui_host: str
  ui_port: int
  allowed_origins: tuple[str, ...]
  log_level: str


def load_settings() -> Settings:
  """Builds runtime settings from environment variables and `.env`."""
  load_local_env()

  # Ensure GOOGLE_API_KEY is available to google-genai when configured via Secret Manager.
  if not os.getenv("GOOGLE_API_KEY"):
    resolved_gemini_key = get_secret("google-api-key", "GOOGLE_API_KEY")
    if resolved_gemini_key:
      os.environ["GOOGLE_API_KEY"] = resolved_gemini_key

  raw_origins = os.getenv(
      "ALLOWED_ORIGINS",
      "http://localhost:9999,http://127.0.0.1:9999,http://localhost:8000,http://127.0.0.1:8000",
  )
  origins = tuple(o.strip() for o in raw_origins.split(",") if o.strip())

  agent_engine_id = os.getenv("VERTEX_AGENT_ENGINE_ID") or None
  default_memory_backend = "vertex_ai" if agent_engine_id else "sqlite"

  valid_thinking_levels = {"LOW", "MEDIUM", "HIGH"}
  fast_thinking = os.getenv("ADK_FAST_THINKING_LEVEL", "MEDIUM").strip().upper()
  if fast_thinking not in valid_thinking_levels:
    fast_thinking = "MEDIUM"
  deep_thinking = os.getenv("ADK_DEEP_THINKING_LEVEL", "HIGH").strip().upper()
  if deep_thinking not in valid_thinking_levels:
    deep_thinking = "HIGH"

  return Settings(
      app_name="gaming_assistant",
      # Gemini 4 Hydrogen across interactive agents (MEDIUM thinking for fast
      # routing/stats, HIGH thinking for deep coaching) + Flash-Lite for cheap
      # background event compaction summarization.
      fast_model=os.getenv("ADK_FAST_MODEL", "gemini-4-hydrogen"),
      pro_model=os.getenv("ADK_PRO_MODEL", "gemini-4-hydrogen"),
      summarizer_model=os.getenv(
          "ADK_SUMMARIZER_MODEL", "gemini-3.5-flash-lite"
      ),
      fast_thinking_level=fast_thinking,
      deep_thinking_level=deep_thinking,
      use_vertex_ai=_parse_bool(os.getenv("GOOGLE_GENAI_USE_VERTEXAI"), False),
      gcp_project=os.getenv("GOOGLE_CLOUD_PROJECT") or None,
      gcp_location=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1"),
      vertex_agent_engine_id=agent_engine_id,
      session_service_uri=os.getenv(
          "SESSION_SERVICE_URI", _default_sqlite_uri()
      ),
      memory_backend=os.getenv("MEMORY_BACKEND", default_memory_backend),
      memory_db_path=_default_memory_db_path(),
      enable_cloud_trace=_parse_bool(
          os.getenv("ENABLE_CLOUD_TRACE")
          or os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY"),
          False,
      ),
      enable_cloud_logging=_parse_bool(os.getenv("ENABLE_CLOUD_LOGGING"), False),
      enable_cloud_dlp=_parse_bool(os.getenv("ENABLE_CLOUD_DLP"), False),
      compaction_interval=int(os.getenv("COMPACTION_INTERVAL", "12")),
      compaction_overlap=int(os.getenv("COMPACTION_OVERLAP", "2")),
      compaction_token_threshold=int(
          os.getenv("COMPACTION_TOKEN_THRESHOLD", "8000")
      ),
      ui_host=os.getenv("UI_HOST", "0.0.0.0"),
      ui_port=int(os.getenv("UI_PORT", "9999")),
      allowed_origins=origins,
      log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
  )


def get_rlstats_api_key() -> Optional[str]:
  """Returns the RLStats API key from Secret Manager or local `.env`."""
  return get_secret("rlstats-api-key", "RLSTATS_API_KEY")
