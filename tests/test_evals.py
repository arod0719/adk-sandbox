"""ADK Golden EvalSet schema validation and optional live AgentEvaluator run."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from google.adk.evaluation.agent_evaluator import AgentEvaluator
from google.adk.evaluation.eval_config import EvalConfig
from google.adk.evaluation.eval_set import EvalSet

REPO_ROOT = Path(__file__).resolve().parents[1]
EVALSET_PATH = REPO_ROOT / "evals" / "gaming_assistant.evalset.json"
EVAL_CONFIG_PATH = REPO_ROOT / "evals" / "test_config.json"


def test_golden_evalset_and_thresholds_validate_against_adk_schemas():
  """Verifies evalset and threshold config match official ADK evaluation schemas."""
  eval_set = EvalSet.model_validate_json(
      EVALSET_PATH.read_text(encoding="utf-8")
  )
  eval_config = EvalConfig.model_validate_json(
      EVAL_CONFIG_PATH.read_text(encoding="utf-8")
  )

  assert eval_set.eval_set_id == "gaming_assistant_golden_evalset"
  assert len(eval_set.eval_cases) >= 6
  assert eval_config.criteria["tool_trajectory_avg_score"] >= 0.8
  assert eval_config.criteria["response_match_score"] >= 0.5


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("RUN_LIVE_EVALS") != "1",
    reason="Set RUN_LIVE_EVALS=1 with GOOGLE_API_KEY configured to execute live ADK AgentEvaluator runs.",
)
async def test_run_adk_agent_evaluator():
  """Runs the ADK golden evaluation suite end-to-end against gaming_assistant."""
  await AgentEvaluator.evaluate(
      agent_module="gaming_assistant",
      eval_dataset_file_path_or_dir=str(EVALSET_PATH),
      num_runs=1,
  )
