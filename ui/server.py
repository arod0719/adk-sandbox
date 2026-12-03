"""Homelab & Cloud-ready FastAPI UI server for the ADK Gaming Assistant.

Preserves 100% compatibility with `ui/templates/index.html` (`/api/chat` and
`/dev-ui` inline charts on port 9999) while adding persistent SQLite/GCP
sessions, async memory consolidation, structured JSON logging, OpenTelemetry
spans, and security headers.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
  sys.path.insert(0, str(repo_root))

from google.adk.runners import Runner
from google.genai import types

from gaming_assistant.agent import app as gaming_adk_app
from gaming_assistant.agent import settings
from gaming_assistant.memory import build_memory_service
from gaming_assistant.observability import traced_span
from gaming_assistant.sessions import build_session_service

logger = logging.getLogger("gaming_assistant.ui")

app = FastAPI(title="Gaming Assistant ADK Server", version="2.0.0")

# Local homelab UI is served same-origin from this FastAPI app; restrict CORS
# explicitly to configured origins without wildcard+credentials.
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.allowed_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
  """Attaches baseline HTTP security headers to every response."""
  response = await call_next(request)
  response.headers["X-Content-Type-Options"] = "nosniff"
  response.headers["X-Frame-Options"] = "SAMEORIGIN"
  response.headers["Referrer-Policy"] = "no-referrer"
  response.headers["Permissions-Policy"] = (
      "camera=(), microphone=(), geolocation=()"
  )
  return response


# Resolve chart serving directory for inline Matplotlib image viewing.
static_chart_dir = repo_root / "ui" / "static"
static_chart_dir.mkdir(parents=True, exist_ok=True)
app.mount(
    "/dev-ui", StaticFiles(directory=str(static_chart_dir)), name="static"
)

session_service = build_session_service(settings)
memory_service = build_memory_service(settings)

gaming_runner = Runner(
    app=gaming_adk_app,
    session_service=session_service,
    memory_service=memory_service,
)


class MessageRequest(BaseModel):
  """Validated incoming chat request from the web UI."""

  message: str = Field(
      min_length=1,
      max_length=4000,
      description="User chat prompt.",
  )
  session_id: str = Field(
      default="default",
      min_length=1,
      max_length=128,
      pattern=r"^[a-zA-Z0-9_\-]+$",
      description="Client session identifier.",
  )
  agent: Literal["rocket_league", "bf6", "gaming_assistant"] = Field(
      default="gaming_assistant",
      description="Active workspace tab in the UI.",
  )


# TODO(security): For multi-user or internet-exposed deployments beyond a local
# private homelab LAN, enable IAP / OAuth2 authentication and per-client rate
# limiting on `/api/chat`.
@app.post("/api/chat")
async def chat_endpoint(req: MessageRequest):
  """Executes a user message through the persistent ADK Runner."""
  session_key = f"{req.agent}_{req.session_id}"
  user_id = os.getenv("ADK_LOCAL_USER_ID", "local_user")

  with traced_span(
      "http.api.chat",
      {"workspace": req.agent, "session_id": session_key},
  ):
    try:
      session = await session_service.get_session(
          app_name=settings.app_name,
          user_id=user_id,
          session_id=session_key,
      )
      if session is None:
        session = await session_service.create_session(
            app_name=settings.app_name,
            user_id=user_id,
            session_id=session_key,
            state={"active_workspace": req.agent},
        )

      user_content = types.Content(
          role="user", parts=[types.Part(text=req.message)]
      )
      events = gaming_runner.run_async(
          user_id=user_id,
          session_id=session_key,
          new_message=user_content,
      )

      final_text = ""
      confirmation_prompt = ""
      async for event in events:
        if event.content and event.content.parts:
          for part in event.content.parts:
            fn_call = getattr(part, "function_call", None)
            if fn_call and getattr(fn_call, "name", "") == "adk_request_confirmation":
              confirmation_prompt = (
                  "This action requires your explicit confirmation before "
                  "proceeding. Please reply to confirm or cancel."
              )
        if event.is_final_response():
          if event.content and event.content.parts:
            text_parts = [
                p.text for p in event.content.parts if getattr(p, "text", None)
            ]
            if text_parts:
              final_text = "\n".join(text_parts)

      if not final_text and confirmation_prompt:
        final_text = confirmation_prompt

      return {"reply": final_text}
    except Exception as exc:  # noqa: BLE001
      logger.error(
          "Unhandled error during /api/chat invocation",
          extra={
              "event": "chat_endpoint_error",
              "session_id": session_key,
              "error_type": type(exc).__name__,
          },
      )
      return JSONResponse(
          status_code=500,
          content={
              "reply": (
                  "Something went wrong processing your request. Please check "
                  "the server logs and try again."
              )
          },
      )


@app.get("/healthz")
async def health_check():
  """Lightweight liveness endpoint for Raspberry Pi systemd or Cloud Run."""
  return {
      "status": "ok",
      "app": settings.app_name,
      "fast_model": settings.fast_model,
      "pro_model": settings.pro_model,
      "summarizer_model": settings.summarizer_model,
      "fast_thinking_level": settings.fast_thinking_level,
      "deep_thinking_level": settings.deep_thinking_level,
  }


@app.get("/")
async def get_index():
  """Serves the homelab Gaming Assistant web UI."""
  index_path = Path(__file__).resolve().parent / "templates" / "index.html"
  return FileResponse(str(index_path))


if __name__ == "__main__":
  uvicorn.run(app, host=settings.ui_host, port=settings.ui_port)
