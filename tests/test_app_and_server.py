"""Integration tests for ADK App topology, sessions, async memory, and FastAPI UI."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.adk.events import Event
from google.adk.sessions import Session
from google.genai import types

from gaming_assistant.agent import (
    app as adk_app,
    coaching_diagnostic_scorer,
    coaching_pipeline_agent,
    coaching_plan_writer,
    root_agent,
    stats_tracker_agent,
)
from gaming_assistant.config import load_settings
from gaming_assistant.memory import (
    SqliteMemoryService,
    schedule_async_memory_consolidation,
)
from gaming_assistant.sessions import build_session_service


def test_adk_app_wiring_multi_agent_routing_and_compaction():
  assert adk_app.name == "gaming_assistant"
  assert adk_app.root_agent is root_agent
  assert len(adk_app.plugins) == 3
  assert adk_app.events_compaction_config is not None
  # Gemini 4 Hydrogen uses built-in durable implicit caching (no explicit ContextCacheConfig).
  assert adk_app.context_cache_config is None
  assert (
      adk_app.events_compaction_config.summarizer._llm.model
      == "gemini-3.5-flash-lite"
  )

  sub_names = {a.name for a in root_agent.sub_agents}
  assert sub_names == {"stats_tracker_agent", "coaching_pipeline_agent"}
  assert len(coaching_pipeline_agent.sub_agents) == 3

  # Verify strategic thinking-effort routing on Gemini 4 Hydrogen (MEDIUM vs HIGH)
  # and isolated context windows on downstream coaching nodes.
  assert stats_tracker_agent.model == "gemini-4-hydrogen"
  assert coaching_plan_writer.model == "gemini-4-hydrogen"
  assert stats_tracker_agent.planner.thinking_config.thinking_level == "MEDIUM"
  assert coaching_plan_writer.planner.thinking_config.thinking_level == "HIGH"
  assert coaching_diagnostic_scorer.include_contents == "none"
  assert coaching_diagnostic_scorer.output_schema is not None
  assert coaching_plan_writer.include_contents == "none"


def test_persistent_sqlite_session_service_and_fallback(monkeypatch, tmp_path: Path):
  monkeypatch.setenv("ADK_DATA_DIR", str(tmp_path / ".adk"))
  monkeypatch.delenv("SESSION_SERVICE_URI", raising=False)
  settings = load_settings()

  svc = build_session_service(settings)
  assert svc.__class__.__name__ == "DatabaseSessionService"

  # Also verify Raspberry Pi boots safely if sqlalchemy/aiosqlite isn't installed yet.
  import google.adk.sessions as adk_sessions

  def _missing_db(*args, **kwargs):
    raise ImportError("simulated missing sqlalchemy[asyncio]")

  monkeypatch.setattr(adk_sessions, "DatabaseSessionService", _missing_db)
  fallback_svc = build_session_service(settings)
  assert fallback_svc.__class__.__name__ == "InMemorySessionService"


@pytest.mark.asyncio
async def test_sqlite_memory_service_persists_redacted_turns(tmp_path: Path):
  mem_svc = SqliteMemoryService(tmp_path / "memory.db")
  session = Session(
      id="sess_1",
      app_name="gaming_assistant",
      user_id="local_user",
      events=[
          Event(
              author="user",
              content=types.Content(
                  role="user",
                  parts=[
                      types.Part(
                          text="My favorite Rocket League playlist is 2v2 Doubles (email alex@example.com)"
                      )
                  ],
              ),
          )
      ],
  )
  await mem_svc.add_session_to_memory(session)
  result = await mem_svc.search_memory(
      app_name="gaming_assistant",
      user_id="local_user",
      query="favorite Rocket League playlist",
  )
  assert len(result.memories) == 1
  stored_text = result.memories[0].content.parts[0].text
  assert "2v2 Doubles" in stored_text
  assert "alex@example.com" not in stored_text
  assert "[REDACTED_EMAIL]" in stored_text


@pytest.mark.asyncio
async def test_async_memory_consolidation_schedules_background_task():
  called = asyncio.Event()

  class FakeCallbackContext:
    agent_name = "gaming_assistant"

    async def add_session_to_memory(self):
      await asyncio.sleep(0.01)
      called.set()

  result = await schedule_async_memory_consolidation(FakeCallbackContext())
  assert result is None
  # Callback returns immediately before background consolidation completes.
  assert not called.is_set()
  await asyncio.wait_for(called.wait(), timeout=2.0)
  assert called.is_set()


def test_fastapi_server_health_index_headers_and_mocked_chat(monkeypatch):
  import ui.server as ui_server

  async def fake_run_async(*, user_id: str, session_id: str, new_message):
    yield SimpleNamespace(
        content=types.Content(
            role="model",
            parts=[types.Part(text="Mocked Champ II 2v2 summary")],
        ),
        is_final_response=lambda: True,
    )

  monkeypatch.setattr(ui_server.gaming_runner, "run_async", fake_run_async)

  client = TestClient(ui_server.app)

  health = client.get("/healthz")
  assert health.status_code == 200
  assert health.json()["status"] == "ok"
  assert health.headers["x-content-type-options"] == "nosniff"
  assert health.headers["x-frame-options"] == "SAMEORIGIN"

  index = client.get("/")
  assert index.status_code == 200
  assert "Gaming Assistant" in index.text or "<html" in index.text.lower()

  chat = client.post(
      "/api/chat",
      json={
          "message": "What is my Rocket League rank?",
          "session_id": "test_session_1",
          "agent": "rocket_league",
      },
  )
  assert chat.status_code == 200
  assert chat.json() == {"reply": "Mocked Champ II 2v2 summary"}

  bad_session = client.post(
      "/api/chat",
      json={
          "message": "hello",
          "session_id": "../bad/session",
          "agent": "gaming_assistant",
      },
  )
  assert bad_session.status_code == 422
