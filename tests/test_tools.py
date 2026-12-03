"""Unit tests for typed ADK tools, schema validation, error hints, and HITL."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.adk.tools import FunctionTool

from gaming_assistant.agent import (
    coaching_data_collector,
    purge_cache_tool,
    stats_tools,
    update_friend_alias_tool,
)
from gaming_assistant.tools import gaming_tools


def test_all_function_tools_produce_valid_adk_declarations():
  """Every ADK FunctionTool must compile a clean Gemini tool declaration."""
  all_tools = [
      *stats_tools,
      update_friend_alias_tool,
      purge_cache_tool,
      *[t for t in coaching_data_collector.tools if isinstance(t, FunctionTool)],
  ]
  assert len(all_tools) >= 10
  for tool in all_tools:
    decl = tool._get_declaration()
    assert decl is not None, f"{tool.name} failed declaration generation"
    assert decl.name
    assert decl.description and len(decl.description) > 25


def test_rl_stats_validation_returns_guided_recovery_hint():
  result = gaming_tools.get_rocket_league_player_stats(
      player="me", platform="nintendo_ds"  # type: ignore[arg-type]
  )
  assert result["status"] == "error"
  assert result["error_code"] == "VALIDATION_ERROR"
  assert "Valid platforms" in result["recovery_hint"]


def test_rl_stats_missing_api_key_returns_structured_error(monkeypatch):
  monkeypatch.delenv("RLSTATS_API_KEY", raising=False)
  monkeypatch.setattr(gaming_tools, "get_rlstats_api_key", lambda: None)

  result = gaming_tools.get_rocket_league_player_stats(player="me")
  assert result["status"] == "error"
  assert result["error_code"] == "MISSING_API_KEY"
  assert "RLSTATS_API_KEY" in result["recovery_hint"]


def test_rl_stats_success_with_mocked_client(monkeypatch):
  monkeypatch.setattr(gaming_tools, "get_rlstats_api_key", lambda: "test-key")
  fake_mod = SimpleNamespace(
      resolve_player=lambda p, plat: ("karmajuney", "steam"),
      fetch_player_data=lambda pid, plat: {"player": {"displayName": "Alex"}},
      parse_season_stats=lambda raw, plat, season=None, is_legacy=False: {
          "display_name": "Alex",
          "platform": "steam",
          "season_display": "Season 24 (API 38)",
          "metrics": {"wins": 100, "goals": 250, "saves": 140},
          "playlists": [{"playlist": "2v2 Doubles", "mmr": 1450}],
      },
  )
  monkeypatch.setattr(gaming_tools, "_rl_stats_mod", lambda: fake_mod)

  result = gaming_tools.get_rocket_league_player_stats(player="me")
  assert result["status"] == "success"
  assert result["display_name"] == "Alex"
  assert result["playlists"][0]["mmr"] == 1450


def test_rl_compare_success_with_mocked_client(monkeypatch):
  monkeypatch.setattr(gaming_tools, "get_rlstats_api_key", lambda: "test-key")
  fake_mod = SimpleNamespace(
      resolve_player=lambda p, plat: (p, plat),
      fetch_player_data=lambda pid, plat: {"id": pid},
      parse_season_stats=lambda raw, plat, season=None, is_legacy=False: {
          "display_name": raw["id"],
          "platform": plat,
      },
  )
  monkeypatch.setattr(gaming_tools, "_rl_stats_mod", lambda: fake_mod)

  result = gaming_tools.compare_rocket_league_players("me", "will")
  assert result["status"] == "success"
  assert result["player_1"]["display_name"] == "me"
  assert result["player_2"]["display_name"] == "will"


def test_rl_chart_returns_dev_ui_markdown(monkeypatch, tmp_path: Path):
  monkeypatch.setattr(gaming_tools, "get_rlstats_api_key", lambda: "test-key")
  fake_mod = SimpleNamespace(
      generate_graph=lambda **kwargs: "![MMR Chart](/dev-ui/rl_mmr_2v2_test.png)"
  )
  monkeypatch.setattr(gaming_tools, "_graph_ranks_mod", lambda: fake_mod)

  result = gaming_tools.plot_rocket_league_progression_chart(
      gamemode="2v2", players="me", metric="mmr", limit_seasons=5
  )
  assert result["status"] == "success"
  assert result["chart_markdown"] == "![MMR Chart](/dev-ui/rl_mmr_2v2_test.png)"


def test_rl_article_details_blocks_non_rocketleague_url():
  result = gaming_tools.fetch_rocket_league_article_details(
      "https://evil.example.com/steal"
  )
  assert result["status"] == "error"
  assert result["error_code"] == "VALIDATION_ERROR"
  assert "rocketleague.com" in result["recovery_hint"]


def test_bf_stats_validation_and_success(monkeypatch):
  bad = gaming_tools.get_battlefield_player_stats(
      player_name="me", game="halo"  # type: ignore[arg-type]
  )
  assert bad["status"] == "error"
  assert bad["error_code"] == "VALIDATION_ERROR"

  fake_bf = SimpleNamespace(
      resolve_player=lambda p, plat: ("Karmajuney", "pc", "Alex"),
      resolve_game=lambda g: ("bf6", "bf6"),
      fetch_gametools_data=lambda cg, ep, rp, rpl, refresh=False: (
          {"kills": 420},
          "LIVE API",
      ),
      parse_gametools_stats=lambda raw, cg, rp, rd, rpl, source="LIVE API": {
          "game": "BF6",
          "display_name": rd,
          "combat_overview": {"kills": raw["kills"], "kd": 1.85},
      },
  )
  monkeypatch.setattr(gaming_tools, "_bf_mod", lambda: fake_bf)

  ok = gaming_tools.get_battlefield_player_stats(player_name="me", game="bf6")
  assert ok["status"] == "success"
  assert ok["combat_overview"]["kd"] == 1.85


def test_hitl_confirmation_configuration():
  assert update_friend_alias_tool._require_confirmation is True
  assert callable(purge_cache_tool._require_confirmation)
  assert gaming_tools.needs_purge_confirmation(game=None) is True
  assert gaming_tools.needs_purge_confirmation(game="bf6", confirm_purge_all=True) is True
  assert gaming_tools.needs_purge_confirmation(game="bf6", confirm_purge_all=False) is False


def test_update_friend_alias_and_purge_cache_in_temp_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
  refs_dir = tmp_path / "refs"
  refs_dir.mkdir()
  (refs_dir / "friends.json").write_text("{}", encoding="utf-8")
  monkeypatch.setattr(gaming_tools, "_RL_REFS_DIR", refs_dir)

  res = gaming_tools.update_friend_alias_registry(
      game="rocket_league",
      alias="sam",
      player_id="SamRL",
      platform="epic",
      display_name="Sam",
  )
  assert res["status"] == "success"
  saved = json.loads((refs_dir / "friends.json").read_text(encoding="utf-8"))
  assert saved["sam"]["player_id"] == "SamRL"

  cache_dir = tmp_path / "bf_cache"
  cache_dir.mkdir()
  (cache_dir / "bf6_pc_karmajuney.json").write_text("{}", encoding="utf-8")
  (cache_dir / "bfv_pc_karmajuney.json").write_text("{}", encoding="utf-8")
  monkeypatch.setattr(
      gaming_tools, "_bf_mod", lambda: SimpleNamespace(CACHE_DIR=cache_dir)
  )

  purged_bf6 = gaming_tools.purge_battlefield_stats_cache(game="bf6")
  assert purged_bf6["status"] == "success"
  assert purged_bf6["deleted_count"] == 1
  assert not (cache_dir / "bf6_pc_karmajuney.json").exists()
  assert (cache_dir / "bfv_pc_karmajuney.json").exists()

  bad_prefix = gaming_tools.purge_battlefield_stats_cache(game="../etc")
  assert bad_prefix["status"] == "error"
  assert bad_prefix["error_code"] == "VALIDATION_ERROR"
