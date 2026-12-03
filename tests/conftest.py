"""Shared pytest fixtures for hermetic Gaming Assistant tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
  sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
  """Ensures tests never rely on live GCP credentials or local `.env` secrets."""
  monkeypatch.setenv("ADK_DATA_DIR", str(tmp_path / ".adk"))
  monkeypatch.setenv("USE_SECRET_MANAGER", "false")
  monkeypatch.setenv("ENABLE_CLOUD_TRACE", "false")
  monkeypatch.setenv("ENABLE_CLOUD_LOGGING", "false")
  monkeypatch.setenv("ENABLE_CLOUD_DLP", "false")
  monkeypatch.delenv("VERTEX_AGENT_ENGINE_ID", raising=False)
  monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)

  from gaming_assistant.config import get_secret

  get_secret.cache_clear()
  yield
  get_secret.cache_clear()
