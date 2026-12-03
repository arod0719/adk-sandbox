"""Active PII and secret redaction pipeline for logs and persisted memory.

Uses Google Cloud Sensitive Data Protection (Cloud DLP `deidentify_content`)
when explicitly enabled via `ENABLE_CLOUD_DLP=true` on GCP, combined with a
zero-dependency deterministic regex scrubber that always runs locally on the
Raspberry Pi / homelab.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

logger = logging.getLogger(__name__)

_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("[REDACTED_GOOGLE_API_KEY]", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    (
        "[REDACTED_BEARER_TOKEN]",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*"),
    ),
    (
        r"\1=[REDACTED_SECRET]",
        re.compile(
            r"(?i)\b(apikey|api_key|api-key|token|secret|password|passwd)"
            r"\s*[:=]\s*['\"]?([A-Za-z0-9\-._~+/]{6,})['\"]?"
        ),
    ),
    (
        "[REDACTED_EMAIL]",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    ),
    (
        "[REDACTED_PHONE]",
        re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"),
    ),
    (
        "[REDACTED_IPV4]",
        re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    ),
    # 17-digit Steam ID64 identifiers (7656119...) scrubbed from durable logs/memory.
    (
        "[REDACTED_STEAM_ID64]",
        re.compile(r"\b7656119\d{10}\b"),
    ),
)

_SENSITIVE_KEY_NAMES = frozenset({
    "apikey",
    "api_key",
    "authorization",
    "cookie",
    "password",
    "passwd",
    "secret",
    "token",
    "google_api_key",
    "rlstats_api_key",
})


def _dlp_deidentify_text(text: str, project_id: str) -> str:
  """Optionally invokes Cloud DLP (Sensitive Data Protection) `deidentify_content`."""
  try:
    from google.cloud import dlp_v2  # type: ignore[import-untyped]

    dlp_client = dlp_v2.DlpServiceClient()
    parent = f"projects/{project_id}"
    inspect_config = {
        "info_types": [
            {"name": "EMAIL_ADDRESS"},
            {"name": "PHONE_NUMBER"},
            {"name": "IP_ADDRESS"},
            {"name": "GCP_API_KEY"},
        ]
    }
    deidentify_config = {
        "info_type_transformations": {
            "transformations": [
                {
                    "primitive_transformation": {
                        "replace_with_info_type_config": {}
                    }
                }
            ]
        }
    }
    response = dlp_client.deidentify_content(
        request={
            "parent": parent,
            "inspect_config": inspect_config,
            "deidentify_config": deidentify_config,
            "item": {"value": text},
        }
    )
    return str(response.item.value)
  except ImportError:
    return text
  except Exception as exc:  # noqa: BLE001
    logger.debug(
        "Cloud DLP unavailable; using deterministic local redaction",
        extra={"error_type": type(exc).__name__},
    )
    return text


def redact_pii_text(text: str, *, use_cloud_dlp: bool = False) -> str:
  """Scrubs PII, API keys, and sensitive identifiers from a string before storage.

  Args:
      text: Raw text string destined for logs or long-term memory storage.
      use_cloud_dlp: Whether to invoke Cloud DLP `deidentify_content` first.

  Returns:
      Sanitized string with sensitive tokens replaced by redaction placeholders.
  """
  if not text:
    return text

  cleaned = text
  project_id = os.getenv("GOOGLE_CLOUD_PROJECT")
  if use_cloud_dlp and project_id:
    cleaned = _dlp_deidentify_text(cleaned, project_id)

  for replacement, pattern in _PII_PATTERNS:
    cleaned = pattern.sub(replacement, cleaned)
  return cleaned


def redact_pii_payload(payload: Any, *, use_cloud_dlp: bool = False) -> Any:
  """Recursively scrubs PII and secrets from dictionaries, lists, and strings."""
  if isinstance(payload, str):
    return redact_pii_text(payload, use_cloud_dlp=use_cloud_dlp)
  if isinstance(payload, dict):
    redacted: dict[str, Any] = {}
    for key, value in payload.items():
      if str(key).lower() in _SENSITIVE_KEY_NAMES:
        redacted[key] = "[REDACTED_SECRET]"
      else:
        redacted[key] = redact_pii_payload(value, use_cloud_dlp=use_cloud_dlp)
    return redacted
  if isinstance(payload, list):
    return [
        redact_pii_payload(item, use_cloud_dlp=use_cloud_dlp)
        for item in payload
    ]
  if isinstance(payload, tuple):
    return tuple(
        redact_pii_payload(item, use_cloud_dlp=use_cloud_dlp)
        for item in payload
    )
  return payload
