"""Persistent cross-session memory service and async background consolidation.

Uses a lightweight stdlib SQLite store (`.adk/memory.db`) on Raspberry Pi /
homelab so long-term user preferences and gaming history survive restarts with
zero external dependencies, and supports `VertexAiMemoryBankService` on GCP.

All persisted memory text passes through `redact_pii_text` prior to storage,
and memory ingestion runs off the request path via `asyncio.create_task` in
`after_agent_callback`.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from google.adk.agents.callback_context import CallbackContext
from google.adk.memory import BaseMemoryService
from google.adk.memory.base_memory_service import SearchMemoryResponse
from google.adk.memory.memory_entry import MemoryEntry
from google.adk.sessions import Session
from google.genai import types

from .config import Settings
from .pii import redact_pii_text

logger = logging.getLogger("gaming_assistant.memory")

# Keep strong references to background memory tasks so Python GC never drops them.
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


class SqliteMemoryService(BaseMemoryService):
  """Zero-dependency SQLite-backed persistent ADK memory service with PII redaction."""

  def __init__(
      self, db_path: Path, *, use_cloud_dlp: bool = False
  ) -> None:
    self._db_path = Path(db_path)
    self._db_path.parent.mkdir(parents=True, exist_ok=True)
    self._use_cloud_dlp = use_cloud_dlp
    self._init_schema()

  def _connect(self) -> sqlite3.Connection:
    return sqlite3.connect(str(self._db_path), timeout=10.0)

  def _init_schema(self) -> None:
    with self._connect() as conn:
      conn.execute(
          """
          CREATE TABLE IF NOT EXISTS memories (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              app_name TEXT NOT NULL,
              user_id TEXT NOT NULL,
              session_id TEXT NOT NULL,
              author TEXT NOT NULL,
              content TEXT NOT NULL,
              created_at TEXT NOT NULL,
              UNIQUE(app_name, user_id, session_id, author, content)
          )
          """
      )
      conn.execute(
          """
          CREATE INDEX IF NOT EXISTS idx_memories_user
          ON memories (app_name, user_id, id DESC)
          """
      )

  def _insert_entries_sync(
      self,
      app_name: str,
      user_id: str,
      session_id: str,
      entries: list[tuple[str, str, str]],
  ) -> int:
    if not entries:
      return 0
    with self._connect() as conn:
      conn.executemany(
          """
          INSERT OR IGNORE INTO memories
              (app_name, user_id, session_id, author, content, created_at)
          VALUES (?, ?, ?, ?, ?, ?)
          """,
          [
              (app_name, user_id, session_id, author, text, ts)
              for author, text, ts in entries
          ],
      )
      return conn.total_changes

  def _search_sync(
      self, app_name: str, user_id: str, query: str, limit: int = 8
  ) -> list[tuple[str, str, str]]:
    tokens = [
        tok.lower()
        for tok in query.replace(",", " ").split()
        if len(tok) >= 3
    ][:6]

    with self._connect() as conn:
      if tokens:
        where_clauses = " OR ".join("LOWER(content) LIKE ?" for _ in tokens)
        params: list[Any] = [app_name, user_id] + [
            f"%{tok}%" for tok in tokens
        ] + [limit]
        cursor = conn.execute(
            f"""
            SELECT author, content, created_at
            FROM memories
            WHERE app_name = ? AND user_id = ? AND ({where_clauses})
            ORDER BY id DESC
            LIMIT ?
            """,
            params,
        )
        rows = cursor.fetchall()
        if rows:
          return rows

      cursor = conn.execute(
          """
          SELECT author, content, created_at
          FROM memories
          WHERE app_name = ? AND user_id = ?
          ORDER BY id DESC
          LIMIT ?
          """,
          (app_name, user_id, limit),
      )
      return cursor.fetchall()

  async def add_session_to_memory(self, session: Session) -> None:
    """Extracts and persists PII-scrubbed session turns in a worker thread."""
    entries: list[tuple[str, str, str]] = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for event in session.events or []:
      if not event.content or not event.content.parts:
        continue
      raw_text = " ".join(
          p.text.strip()
          for p in event.content.parts
          if getattr(p, "text", None) and p.text.strip()
      )
      if not raw_text:
        continue
      scrubbed = redact_pii_text(
          raw_text[:800], use_cloud_dlp=self._use_cloud_dlp
      )
      entries.append((event.author or "unknown", scrubbed, now_iso))

    if not entries:
      return

    await asyncio.to_thread(
        self._insert_entries_sync,
        session.app_name,
        session.user_id,
        session.id,
        entries,
    )
    logger.info(
        "Persisted redacted session turns to SQLite memory",
        extra={
            "event": "memory_persisted",
            "session_id": session.id,
            "entry_count": len(entries),
        },
    )

  async def search_memory(
      self, *, app_name: str, user_id: str, query: str
  ) -> SearchMemoryResponse:
    """Searches persisted cross-session memories asynchronously."""
    rows = await asyncio.to_thread(self._search_sync, app_name, user_id, query)
    memories = [
        MemoryEntry(
            content=types.Content(
                role="user" if author == "user" else "model",
                parts=[types.Part(text=content)],
            ),
            author=author,
            timestamp=created_at,
        )
        for author, content, created_at in rows
    ]
    return SearchMemoryResponse(memories=memories)


def build_memory_service(settings: Settings) -> BaseMemoryService:
  """Creates `VertexAiMemoryBankService` on GCP or `SqliteMemoryService` locally."""
  if (
      settings.memory_backend == "vertex_ai"
      and settings.vertex_agent_engine_id
      and settings.gcp_project
  ):
    from google.adk.memory import VertexAiMemoryBankService

    logger.info(
        "Using VertexAiMemoryBankService for managed cross-session memory",
        extra={
            "event": "memory_service_init",
            "backend": "vertex_ai_memory_bank",
        },
    )
    return VertexAiMemoryBankService(
        project=settings.gcp_project,
        location=settings.gcp_location,
        agent_engine_id=settings.vertex_agent_engine_id,
    )

  logger.info(
      "Using SqliteMemoryService for persistent local memory",
      extra={"event": "memory_service_init", "backend": "sqlite"},
  )
  return SqliteMemoryService(
      db_path=settings.memory_db_path,
      use_cloud_dlp=settings.enable_cloud_dlp,
  )


async def _consolidate_memory_background(
    callback_context: CallbackContext,
) -> None:
  """Background coroutine persisting session context into the memory service."""
  try:
    await callback_context.add_session_to_memory()
    logger.info(
        "Async memory consolidation completed",
        extra={
            "event": "async_memory_consolidated",
            "agent_name": callback_context.agent_name,
        },
    )
  except ValueError:
    # No memory service attached (e.g. adk web default invocation) — harmless no-op.
    return
  except Exception as exc:  # noqa: BLE001
    logger.warning(
        "Async memory consolidation failed",
        extra={
            "event": "async_memory_error",
            "error_type": type(exc).__name__,
        },
    )


async def schedule_async_memory_consolidation(
    callback_context: CallbackContext,
) -> Optional[types.Content]:
  """`after_agent_callback` that offloads memory consolidation via `asyncio.create_task`.

  Never blocks the user-facing response path.
  """
  task = asyncio.create_task(_consolidate_memory_background(callback_context))
  _BACKGROUND_TASKS.add(task)
  task.add_done_callback(_BACKGROUND_TASKS.discard)
  return None
