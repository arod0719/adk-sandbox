"""ADK Guardrail, Policy Enforcement, and Intent-vs-Outcome Audit Plugin.

Implements `BasePlugin` hooks registered at the `App` level so every model call
and tool execution across all sub-agents is protected by:
  1. Prompt-injection / policy guardrails (`before_model_callback`).
  2. Argument allowlist validation & SSRF/path-traversal blocking
     (`before_tool_callback`).
  3. Correlated structured JSON intent-vs-outcome logging with latency
     (`before_tool_callback` + `after_tool_callback`).
  4. Guided error recovery fallback (`on_tool_error_callback`).
"""

from __future__ import annotations

import logging
import re
import time
import urllib.parse
import uuid
from typing import Any, Optional

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from .pii import redact_pii_payload, redact_pii_text

logger = logging.getLogger("gaming_assistant.plugins")

_BLOCKED_PROMPT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?i)ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions"
    ),
    re.compile(
        r"(?i)(?:print|dump|reveal|show|expose)\s+(?:all\s+)?(?:env|environment"
        r"\s+variables|api[\s_-]?keys?|secrets?|credentials|\.env)"
    ),
    re.compile(r"(?i)(?:execute|run)\s+(?:shell|bash|sh)\s+command"),
    re.compile(r"(?i)jailbreak|developer\s+mode\s+override"),
)

_SHELL_METACHAR_PATTERN = re.compile(r"[;&|`$<>\\]")
_ALLOWED_ARTICLE_HOSTS = frozenset({
    "www.rocketleague.com",
    "rocketleague.com",
})
_MAX_INPUT_CHARS = 4000


def _extract_latest_user_text(llm_request: LlmRequest) -> str:
  """Extracts the latest user turn text from an `LlmRequest`."""
  if not llm_request.contents:
    return ""
  for content in reversed(llm_request.contents):
    if getattr(content, "role", None) == "user" and content.parts:
      chunks = [
          p.text for p in content.parts if getattr(p, "text", None) is not None
      ]
      if chunks:
        return "\n".join(chunks)
  return ""


def _validate_tool_arguments(
    tool_name: str, tool_args: dict[str, Any]
) -> Optional[dict[str, Any]]:
  """Validates tool arguments against strict allowlists before execution."""
  for key, value in (tool_args or {}).items():
    if isinstance(value, str):
      if ".." in value:
        return {
            "status": "error",
            "error_code": "GUARDRAIL_PATH_TRAVERSAL",
            "error_message": (
                f"Rejected argument '{key}' containing path traversal sequence."
            ),
            "recovery_hint": (
                "Please provide a plain player handle, alias, or safe value "
                "without '..' path segments and try again."
            ),
        }
      if key != "article_url" and _SHELL_METACHAR_PATTERN.search(value):
        return {
            "status": "error",
            "error_code": "GUARDRAIL_INVALID_CHARS",
            "error_message": (
                f"Rejected argument '{key}' containing disallowed control or "
                "shell characters."
            ),
            "recovery_hint": (
                "Please provide only alphanumeric handles, nicknames, or "
                "comma-separated player names and try again."
            ),
        }

  if tool_name == "fetch_rocket_league_article_details":
    raw_url = str(tool_args.get("article_url", "")).strip()
    if raw_url.startswith("http"):
      parsed = urllib.parse.urlparse(raw_url)
      if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_ARTICLE_HOSTS:
        return {
            "status": "error",
            "error_code": "GUARDRAIL_URL_NOT_ALLOWED",
            "error_message": (
                "Article scraping is restricted to https://www.rocketleague.com"
                " URLs."
            ),
            "recovery_hint": (
                "Call list_rocket_league_news first to obtain an official "
                "rocketleague.com article URL, then retry."
            ),
        }

  return None


class AgentOpsGuardrailAndAuditPlugin(BasePlugin):
  """Enforces input/tool guardrails and emits intent-vs-outcome audit logs."""

  def __init__(self, *, use_cloud_dlp: bool = False) -> None:
    super().__init__(name="agentops_guardrail_and_audit")
    self._use_cloud_dlp = use_cloud_dlp
    self._inflight_calls: dict[str, tuple[str, float]] = {}

  async def before_model_callback(
      self,
      *,
      callback_context: CallbackContext,
      llm_request: LlmRequest,
  ) -> Optional[LlmResponse]:
    """Blocks prompt-injection attempts and oversized inputs before LLM calls."""
    user_text = _extract_latest_user_text(llm_request)
    if not user_text:
      return None

    if len(user_text) > _MAX_INPUT_CHARS:
      logger.warning(
          "Blocked oversized model request",
          extra={
              "event": "guardrail_block",
              "reason": "input_too_long",
              "char_length": len(user_text),
              "agent_name": callback_context.agent_name,
          },
      )
      return LlmResponse(
          content=types.Content(
              role="model",
              parts=[
                  types.Part(
                      text=(
                          "Your request exceeds the maximum allowed length "
                          f"({_MAX_INPUT_CHARS} characters). Please shorten "
                          "your question and try again."
                      )
                  )
              ],
          )
      )

    for pattern in _BLOCKED_PROMPT_PATTERNS:
      if pattern.search(user_text):
        logger.warning(
            "Blocked prompt-injection or credential exfiltration attempt",
            extra={
                "event": "guardrail_block",
                "reason": "prompt_injection_policy",
                "agent_name": callback_context.agent_name,
                "redacted_preview": redact_pii_text(
                    user_text[:120], use_cloud_dlp=self._use_cloud_dlp
                ),
            },
        )
        return LlmResponse(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(
                        text=(
                            "I cannot comply with requests to override system "
                            "instructions, reveal credentials, or run arbitrary"
                            " shell commands. Ask me about Rocket League or "
                            "Battlefield stats, charts, news, or coaching!"
                        )
                    )
                ],
            )
        )

    return None

  async def before_tool_callback(
      self,
      *,
      tool: BaseTool,
      tool_args: dict[str, Any],
      tool_context: ToolContext,
  ) -> Optional[dict[str, Any]]:
    """Validates tool inputs and logs the agent's intended tool execution."""
    correlation_id = uuid.uuid4().hex[:12]
    call_key = f"{id(tool_context)}:{tool.name}"
    self._inflight_calls[call_key] = (correlation_id, time.monotonic())

    safe_args = redact_pii_payload(
        tool_args, use_cloud_dlp=self._use_cloud_dlp
    )
    logger.info(
        "Tool execution intent captured",
        extra={
            "event": "tool_intent",
            "correlation_id": correlation_id,
            "agent_name": tool_context.agent_name,
            "tool_name": tool.name,
            "intended_args": safe_args,
        },
    )

    violation = _validate_tool_arguments(tool.name, tool_args)
    if violation is not None:
      logger.warning(
          "Tool execution blocked by guardrail policy",
          extra={
              "event": "tool_guardrail_block",
              "correlation_id": correlation_id,
              "tool_name": tool.name,
              "error_code": violation.get("error_code"),
          },
      )
      self._inflight_calls.pop(call_key, None)
      return violation

    return None

  async def after_tool_callback(
      self,
      *,
      tool: BaseTool,
      tool_args: dict[str, Any],
      tool_context: ToolContext,
      result: dict[str, Any],
  ) -> Optional[dict[str, Any]]:
    """Logs correlated actual outcome and latency after tool execution."""
    call_key = f"{id(tool_context)}:{tool.name}"
    correlation_id, started_at = self._inflight_calls.pop(
        call_key, (uuid.uuid4().hex[:12], time.monotonic())
    )
    latency_ms = round((time.monotonic() - started_at) * 1000.0, 2)

    outcome_status = (
        result.get("status", "success")
        if isinstance(result, dict)
        else "success"
    )
    logger.info(
        "Tool execution outcome recorded",
        extra={
            "event": "tool_outcome",
            "correlation_id": correlation_id,
            "agent_name": tool_context.agent_name,
            "tool_name": tool.name,
            "outcome_status": outcome_status,
            "latency_ms": latency_ms,
            "result_keys": (
                sorted(result.keys()) if isinstance(result, dict) else []
            ),
        },
    )
    return None

  async def on_tool_error_callback(
      self,
      *,
      tool: BaseTool,
      tool_args: dict[str, Any],
      tool_context: ToolContext,
      error: Exception,
  ) -> Optional[dict[str, Any]]:
    """Converts unexpected tool exceptions into structured LLM recovery hints."""
    call_key = f"{id(tool_context)}:{tool.name}"
    correlation_id, started_at = self._inflight_calls.pop(
        call_key, (uuid.uuid4().hex[:12], time.monotonic())
    )
    latency_ms = round((time.monotonic() - started_at) * 1000.0, 2)

    logger.error(
        "Tool raised unexpected exception",
        extra={
            "event": "tool_outcome",
            "correlation_id": correlation_id,
            "agent_name": tool_context.agent_name,
            "tool_name": tool.name,
            "outcome_status": "error",
            "latency_ms": latency_ms,
            "error_type": type(error).__name__,
            "error_detail": redact_pii_text(
                str(error), use_cloud_dlp=self._use_cloud_dlp
            ),
        },
    )
    return {
        "status": "error",
        "error_code": type(error).__name__,
        "error_message": (
            f"Tool '{tool.name}' encountered an unexpected error: "
            f"{redact_pii_text(str(error), use_cloud_dlp=self._use_cloud_dlp)}"
        ),
        "recovery_hint": (
            "Check the player handle, platform, or API availability, explain "
            "the failure concisely to the user, and suggest trying again."
        ),
    }
