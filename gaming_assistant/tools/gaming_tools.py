"""Typed, schema-validated ADK tools wrapping Rocket League & Battlefield clients.

Every tool follows AgentOps best practices:
  - Specific `verb_object` naming with Google-style docstrings (`Args`/`Returns`).
  - Explicit Pydantic schema validation (`gaming_assistant.schemas`).
  - Guided structured error dicts (`status`, `error_code`, `error_message`,
    `recovery_hint`) instead of uncaught crashes.
  - OpenTelemetry custom spans around external API calls.
  - Human-in-the-Loop confirmation gates on mutating tools (`update_friend_alias_registry`,
    `purge_battlefield_stats_cache`).
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
import types
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from pydantic import ValidationError

from ..config import PACKAGE_DIR, REPO_ROOT, get_rlstats_api_key
from ..observability import traced_span
from ..schemas import (
    BFGame,
    BFPlatform,
    BattlefieldStatsRequest,
    ChartMetric,
    FriendAliasUpdateRequest,
    GameRegistryTarget,
    RLPlatform,
    RocketLeagueChartRequest,
    RocketLeagueCompareRequest,
    RocketLeagueNewsRequest,
    RocketLeagueStatsRequest,
)

logger = logging.getLogger("gaming_assistant.tools")

_SKILLS_DIR = PACKAGE_DIR / "skills"
_RL_SCRIPTS_DIR = _SKILLS_DIR / "rocket-league" / "scripts"
_RL_REFS_DIR = _SKILLS_DIR / "rocket-league" / "references"
_BF_SCRIPTS_DIR = _SKILLS_DIR / "battlefield-tracker" / "scripts"
_BF_REFS_DIR = _SKILLS_DIR / "battlefield-tracker" / "references"

_LOADED_MODULES: dict[str, types.ModuleType] = {}


def _load_script_module(module_key: str, script_path: Path) -> types.ModuleType:
  """Loads an existing deterministic skill script once as a Python module."""
  if module_key in _LOADED_MODULES:
    return _LOADED_MODULES[module_key]
  spec = importlib.util.spec_from_file_location(module_key, str(script_path))
  if spec is None or spec.loader is None:
    raise ImportError(f"Could not load module from {script_path}")
  module = importlib.util.module_from_spec(spec)
  sys.modules[module_key] = module
  spec.loader.exec_module(module)
  _LOADED_MODULES[module_key] = module
  return module


def _rl_stats_mod() -> types.ModuleType:
  mod = _load_script_module("_ga_rl_stats", _RL_SCRIPTS_DIR / "rl_stats.py")
  api_key = get_rlstats_api_key()
  if api_key:
    mod.API_KEY = api_key
  _sync_rl_friend_mappings(mod)
  return mod


def _graph_ranks_mod() -> types.ModuleType:
  mod = _load_script_module("_ga_graph_ranks", _RL_SCRIPTS_DIR / "graph_ranks.py")
  api_key = get_rlstats_api_key()
  if api_key:
    mod.API_KEY = api_key
  _sync_rl_friend_mappings(mod)
  return mod


def _rl_news_mod() -> types.ModuleType:
  mod = _load_script_module("_ga_rl_news", _RL_SCRIPTS_DIR / "rl_news.py")
  api_key = get_rlstats_api_key()
  if api_key:
    mod.API_KEY = api_key
  return mod


def _bf_mod() -> types.ModuleType:
  mod = _load_script_module(
      "_ga_fetch_battlefield", _BF_SCRIPTS_DIR / "fetch_battlefield.py"
  )
  _sync_bf_friend_mappings(mod)
  return mod


def _sync_rl_friend_mappings(mod: types.ModuleType) -> None:
  friends_path = _RL_REFS_DIR / "friends.json"
  if friends_path.is_file():
    try:
      data = json.loads(friends_path.read_text(encoding="utf-8"))
      for alias, entry in data.items():
        if isinstance(entry, dict) and entry.get("player_id"):
          mod.PLAYER_NAME_MAPPINGS[alias.lower()] = {
              "player_id": entry["player_id"],
              "platform": entry.get("platform", "steam"),
          }
    except Exception:  # noqa: BLE001
      pass


def _sync_bf_friend_mappings(mod: types.ModuleType) -> None:
  friends_path = _BF_REFS_DIR / "friends.json"
  if friends_path.is_file():
    try:
      data = json.loads(friends_path.read_text(encoding="utf-8"))
      for alias, entry in data.items():
        if isinstance(entry, dict) and entry.get("player_name"):
          mod.PLAYER_MAPPINGS[alias.lower()] = {
              "player_name": entry["player_name"],
              "platform": entry.get("platform", "pc"),
              "display_name": entry.get("display_name", entry["player_name"]),
          }
    except Exception:  # noqa: BLE001
      pass


def _error_response(
    error_code: str, error_message: str, recovery_hint: str
) -> dict[str, Any]:
  return {
      "status": "error",
      "error_code": error_code,
      "error_message": error_message,
      "recovery_hint": recovery_hint,
  }


def get_rocket_league_player_stats(
    player: str = "me",
    platform: RLPlatform = "steam",
    season: Optional[int] = None,
    is_legacy: bool = False,
) -> dict[str, Any]:
  """Fetches Rocket League seasonal ranks, MMR, percentiles, and core ratios.

  Use this tool whenever the user asks for a single player's Rocket League
  ranks, MMR, division, percentile, or win/goal/save stats. Supports built-in
  friend nicknames (`me`, `alex`, `will`, `priesty`, `erik`, `david`, `emilio`).

  Args:
      player: Player handle, Steam ID64, or friend alias (defaults to 'me').
      platform: Gaming platform ('steam', 'ps4', 'xbox', 'switch', or 'epic').
      season: Optional season number; omit to fetch the latest active season.
      is_legacy: Set True only when requesting pre-Free-to-Play OG seasons.

  Returns:
      Dictionary containing `status`, `display_name`, `platform`,
      `season_display`, `metrics`, and `playlists` (or structured error details
      with `recovery_hint`).
  """
  try:
    req = RocketLeagueStatsRequest(
        player=player, platform=platform, season=season, is_legacy=is_legacy
    )
  except ValidationError as exc:
    return _error_response(
        "VALIDATION_ERROR",
        f"Invalid Rocket League stats request: {exc.errors()[0]['msg']}",
        "Valid platforms are: steam, ps4, xbox, switch, epic. Season must be "
        "an integer between 1 and 100. Ask the user to clarify and try again.",
    )

  if not get_rlstats_api_key():
    return _error_response(
        "MISSING_API_KEY",
        "RLSTATS_API_KEY is not configured.",
        "Inform the user to set RLSTATS_API_KEY in their local .env file or "
        "Google Cloud Secret Manager before retrying.",
    )

  with traced_span(
      "tool.get_rocket_league_player_stats",
      {"player_alias": req.player, "platform": req.platform},
  ):
    try:
      mod = _rl_stats_mod()
      r_id, r_plat = mod.resolve_player(req.player, req.platform)
      raw = mod.fetch_player_data(r_id, r_plat)
      parsed = mod.parse_season_stats(
          raw, r_plat, season=req.season, is_legacy=req.is_legacy
      )
      return {"status": "success", **parsed}
    except ValueError as exc:
      return _error_response(
          "PLAYER_OR_SEASON_NOT_FOUND",
          str(exc),
          "Verify the player handle spelling, confirm whether they play on "
          "steam/epic/xbox/ps4/switch, or omit the season to query the latest "
          "active season.",
      )
    except Exception as exc:  # noqa: BLE001
      return _error_response(
          "RLSTATS_API_ERROR",
          f"Unable to retrieve Rocket League stats: {exc}",
          "The RLStats API may be temporarily unavailable or rate-limited. "
          "Suggest retrying in a few seconds.",
      )


def compare_rocket_league_players(
    player_one: str,
    player_two: str,
    platform_one: RLPlatform = "steam",
    platform_two: RLPlatform = "steam",
    season: Optional[int] = None,
    is_legacy: bool = False,
) -> dict[str, Any]:
  """Compares two Rocket League players side-by-side across ranks and ratios.

  Use this tool when the user wants a head-to-head comparison between two
  players or friends (e.g. 'compare me and will in 2s').

  Args:
      player_one: First player handle, Steam ID64, or friend alias.
      player_two: Second player handle, Steam ID64, or friend alias.
      platform_one: Platform for player_one ('steam', 'ps4', 'xbox', 'switch', 'epic').
      platform_two: Platform for player_two ('steam', 'ps4', 'xbox', 'switch', 'epic').
      season: Optional season number; omit to compare the latest active season.
      is_legacy: Set True only for legacy OG seasons.

  Returns:
      Dictionary with `status`, `player_1`, and `player_2` stat objects (or
      structured error details with `recovery_hint`).
  """
  try:
    req = RocketLeagueCompareRequest(
        player_one=player_one,
        player_two=player_two,
        platform_one=platform_one,
        platform_two=platform_two,
        season=season,
        is_legacy=is_legacy,
    )
  except ValidationError as exc:
    return _error_response(
        "VALIDATION_ERROR",
        f"Invalid comparison parameters: {exc.errors()[0]['msg']}",
        "Provide two valid player handles or friend aliases and valid platforms"
        " (steam, ps4, xbox, switch, epic), then try again.",
    )

  if not get_rlstats_api_key():
    return _error_response(
        "MISSING_API_KEY",
        "RLSTATS_API_KEY is not configured.",
        "Ask the user to configure RLSTATS_API_KEY in .env or Secret Manager.",
    )

  with traced_span(
      "tool.compare_rocket_league_players",
      {"player_one": req.player_one, "player_two": req.player_two},
  ):
    try:
      mod = _rl_stats_mod()
      r1_id, r1_plat = mod.resolve_player(req.player_one, req.platform_one)
      r2_id, r2_plat = mod.resolve_player(req.player_two, req.platform_two)
      d1 = mod.fetch_player_data(r1_id, r1_plat)
      d2 = mod.fetch_player_data(r2_id, r2_plat)
      p1 = mod.parse_season_stats(
          d1, r1_plat, season=req.season, is_legacy=req.is_legacy
      )
      p2 = mod.parse_season_stats(
          d2, r2_plat, season=req.season, is_legacy=req.is_legacy
      )
      return {"status": "success", "player_1": p1, "player_2": p2}
    except ValueError as exc:
      return _error_response(
          "PLAYER_NOT_FOUND",
          str(exc),
          "Check which of the two player handles or platforms was not found "
          "and ask the user to confirm before retrying.",
      )
    except Exception as exc:  # noqa: BLE001
      return _error_response(
          "RLSTATS_API_ERROR",
          f"Comparison request failed: {exc}",
          "RLStats API returned an error; try querying each player individually"
          " or retry shortly.",
      )


def get_rocket_league_coaching_metrics(
    player: str = "me",
    gamemode: str = "2v2",
    platform: RLPlatform = "steam",
    season: Optional[int] = None,
    is_legacy: bool = False,
) -> dict[str, Any]:
  """Retrieves Rocket League coaching telemetry ratios for a target playlist.

  Computes shot accuracy %, saves per win, assists per win, goals per win,
  current rank, percentile, and matches played for diagnostic coaching.

  Args:
      player: Player handle, Steam ID64, or friend alias (defaults to 'me').
      gamemode: Target playlist or alias (e.g. '2v2', '2s', '3v3', '1v1', 'rumble').
      platform: Platform ('steam', 'ps4', 'xbox', 'switch', or 'epic').
      season: Optional season number; omit for the latest active season.
      is_legacy: Set True only for legacy OG seasons.

  Returns:
      Dictionary with `status`, `player`, `gamemode`, `current_rank`,
      `rank_percentile`, `mmr`, `matches_played`, and `metrics`.
  """
  try:
    req = RocketLeagueStatsRequest(
        player=player, platform=platform, season=season, is_legacy=is_legacy
    )
  except ValidationError as exc:
    return _error_response(
        "VALIDATION_ERROR",
        f"Invalid coaching metrics request: {exc.errors()[0]['msg']}",
        "Provide a valid player name and platform (steam, ps4, xbox, switch, "
        "epic) and retry.",
    )

  if not get_rlstats_api_key():
    return _error_response(
        "MISSING_API_KEY",
        "RLSTATS_API_KEY is not configured.",
        "Ask the user to configure RLSTATS_API_KEY in .env or Secret Manager.",
    )

  with traced_span(
      "tool.get_rocket_league_coaching_metrics",
      {"player_alias": req.player, "gamemode": gamemode},
  ):
    try:
      mod = _rl_stats_mod()
      r_id, r_plat = mod.resolve_player(req.player, req.platform)
      raw = mod.fetch_player_data(r_id, r_plat)
      payload = mod.get_coaching_payload(
          raw, gamemode=gamemode, season=req.season, is_legacy=req.is_legacy
      )
      return {"status": "success", **payload}
    except ValueError as exc:
      return _error_response(
          "COACHING_DATA_NOT_FOUND",
          str(exc),
          "Ask the user to verify their player handle, platform, or try "
          "another playlist (e.g. '2v2' or '3v3').",
      )
    except Exception as exc:  # noqa: BLE001
      return _error_response(
          "RLSTATS_API_ERROR",
          f"Unable to compute coaching metrics: {exc}",
          "Try again shortly or check RLStats API connectivity.",
      )


def plot_rocket_league_progression_chart(
    gamemode: str = "2v2",
    players: str = "me",
    metric: ChartMetric = "mmr",
    seasons: Optional[str] = None,
    limit_seasons: Optional[int] = 5,
) -> dict[str, Any]:
  """Generates a dark-mode Matplotlib progression chart across Rocket League seasons.

  Saves the PNG chart into the web UI's static directory and returns the exact
  `![MMR Chart](/dev-ui/...)` Markdown string that MUST be echoed verbatim so
  the chart displays inline.

  Args:
      gamemode: Playlist or alias (e.g. '2s', 'ranked 2s', '3v3', '1v1', 'rumble').
      players: Comma-separated player aliases or 'id:platform' entries (e.g. 'me,will').
      metric: Metric to plot on the Y-axis ('mmr' or 'matches').
      seasons: Optional explicit season range (e.g. '10-15' or '19,20,21').
      limit_seasons: Limit chart to the last N seasons (defaults to 5 when seasons is None).

  Returns:
      Dictionary with `status`, `chart_markdown`, `gamemode`, and `metric`
      (or structured error details with `recovery_hint`).
  """
  try:
    req = RocketLeagueChartRequest(
        gamemode=gamemode,
        players=players,
        metric=metric,
        seasons=seasons,
        limit_seasons=limit_seasons,
    )
  except ValidationError as exc:
    return _error_response(
        "VALIDATION_ERROR",
        f"Invalid chart request: {exc.errors()[0]['msg']}",
        "Valid options are metric='mmr' or 'matches', seasons like '10-15', "
        "and limit_seasons between 1 and 40. Correct the input and try again.",
    )

  if not get_rlstats_api_key():
    return _error_response(
        "MISSING_API_KEY",
        "RLSTATS_API_KEY is not configured.",
        "Ask the user to set RLSTATS_API_KEY in .env or Secret Manager.",
    )

  with traced_span(
      "tool.plot_rocket_league_progression_chart",
      {"gamemode": req.gamemode, "metric": req.metric},
  ):
    try:
      mod = _graph_ranks_mod()
      markdown_output = mod.generate_graph(
          gamemode=req.gamemode,
          players=req.players,
          metric=req.metric,
          seasons_str=req.seasons,
          limit_seasons=req.limit_seasons,
      )
      if markdown_output.startswith("No historical stats found"):
        return _error_response(
            "NO_CHART_DATA",
            markdown_output,
            "Try removing the season filter or verify that the player has "
            "played ranked matches in that playlist.",
        )

      # Ensure chart file is also mirrored into repo-local ui/static when
      # running outside /home/raspberrypi4/ADK.
      if "/dev-ui/" in markdown_output:
        fname = markdown_output.split("/dev-ui/", 1)[1].split(")", 1)[0]
        local_static = REPO_ROOT / "ui" / "static"
        pi_static = Path("/home/raspberrypi4/ADK/ui/static")
        if (pi_static / fname).is_file() and not (local_static / fname).is_file():
          local_static.mkdir(parents=True, exist_ok=True)
          (local_static / fname).write_bytes((pi_static / fname).read_bytes())

      return {
          "status": "success",
          "chart_markdown": markdown_output,
          "gamemode": req.gamemode,
          "metric": req.metric,
      }
    except Exception as exc:  # noqa: BLE001
      return _error_response(
          "CHART_GENERATION_ERROR",
          f"Failed to generate progression chart: {exc}",
          "Verify player aliases and retry with a smaller season window.",
      )


def list_rocket_league_news(count: int = 5, offset: int = 0) -> dict[str, Any]:
  """Fetches the latest official Rocket League news and patch note summaries.

  Args:
      count: Number of articles to return (1 to 15, defaults to 5).
      offset: Pagination offset for older articles (defaults to 0).

  Returns:
      Dictionary with `status`, `count`, `offset`, and formatted `articles_markdown`.
  """
  try:
    req = RocketLeagueNewsRequest(count=count, offset=offset)
  except ValidationError as exc:
    return _error_response(
        "VALIDATION_ERROR",
        f"Invalid news query parameters: {exc.errors()[0]['msg']}",
        "Use count between 1 and 15 and offset >= 0, then retry.",
    )

  if not get_rlstats_api_key():
    return _error_response(
        "MISSING_API_KEY",
        "RLSTATS_API_KEY is not configured.",
        "Ask the user to set RLSTATS_API_KEY in .env or Secret Manager.",
    )

  with traced_span(
      "tool.list_rocket_league_news",
      {"count": req.count, "offset": req.offset},
  ):
    try:
      mod = _rl_news_mod()
      text = mod.fetch_latest_news(count=req.count, offset=req.offset)
      if text.startswith("Error fetching news"):
        return _error_response(
            "RLSTATS_NEWS_ERROR",
            text,
            "RLStats news endpoint returned an error; try again shortly.",
        )
      return {
          "status": "success",
          "count": req.count,
          "offset": req.offset,
          "articles_markdown": text,
      }
    except Exception as exc:  # noqa: BLE001
      return _error_response(
          "RLSTATS_NEWS_ERROR",
          f"Could not fetch Rocket League news: {exc}",
          "Check network connectivity and retry shortly.",
      )


def fetch_rocket_league_article_details(article_url: str) -> dict[str, Any]:
  """Scrapes full text from an official rocketleague.com news or patch note URL.

  Only URLs on `https://www.rocketleague.com` (or relative paths starting with
  `/`) are permitted.

  Args:
      article_url: Full https://www.rocketleague.com/... URL or relative path.

  Returns:
      Dictionary with `status`, `article_url`, and extracted `article_text`.
  """
  cleaned_url = (article_url or "").strip()
  if not cleaned_url:
    return _error_response(
        "VALIDATION_ERROR",
        "article_url is required.",
        "Call list_rocket_league_news first to get a valid article URL.",
    )
  if cleaned_url.startswith("http"):
    parsed_url = urllib.parse.urlparse(cleaned_url)
    if parsed_url.scheme != "https" or parsed_url.hostname not in {
        "www.rocketleague.com",
        "rocketleague.com",
    }:
      return _error_response(
          "VALIDATION_ERROR",
          "Only https://www.rocketleague.com article URLs are allowed.",
          "Call list_rocket_league_news first to obtain an official "
          "rocketleague.com URL, then retry.",
      )
  elif not cleaned_url.startswith("/") or ".." in cleaned_url:
    return _error_response(
        "VALIDATION_ERROR",
        "Relative article paths must start with '/' and cannot contain '..'.",
        "Pass an official https://www.rocketleague.com/... URL from "
        "list_rocket_league_news.",
    )

  with traced_span(
      "tool.fetch_rocket_league_article_details", {"article_url": cleaned_url}
  ):
    try:
      mod = _rl_news_mod()
      body = mod.get_news_article_details(cleaned_url)
      if body.startswith("Error loading article"):
        return _error_response(
            "ARTICLE_FETCH_ERROR",
            body,
            "Suggest opening the article link directly in a browser or try "
            "another article from list_rocket_league_news.",
        )
      return {
          "status": "success",
          "article_url": cleaned_url,
          "article_text": body,
      }
    except Exception as exc:  # noqa: BLE001
      return _error_response(
          "ARTICLE_FETCH_ERROR",
          f"Failed to scrape article details: {exc}",
          "Verify the article URL from list_rocket_league_news and retry.",
      )


def get_battlefield_player_stats(
    player_name: str = "me",
    platform: BFPlatform = "pc",
    game: BFGame = "bf6",
    refresh: bool = False,
) -> dict[str, Any]:
  """Fetches Battlefield series combat overview, classes, top weapons, and vehicles.

  Powered by the public GameTools Network API. Defaults to `bf6` on `pc` and
  supports friend aliases (`me`, `alex`, `will`, `priesty`).

  Args:
      player_name: EA/Battlefield handle or friend alias (defaults to 'me').
      platform: Platform ('pc', 'ea', 'steam', 'xbox', 'psn', 'ps4', 'xboxone').
      game: Franchise title ('bf6', 'bf2042', 'bfv', 'bf1', 'bf4', 'bf3', 'bfh', 'bf2').
      refresh: Set True to bypass the local disk cache and force a live API call.

  Returns:
      Dictionary with `status`, `combat_overview`, `classes_and_kits`,
      `top_weapons`, and `top_vehicles` (or structured error with `recovery_hint`).
  """
  try:
    req = BattlefieldStatsRequest(
        player_name=player_name, platform=platform, game=game, refresh=refresh
    )
  except ValidationError as exc:
    return _error_response(
        "VALIDATION_ERROR",
        f"Invalid Battlefield stats request: {exc.errors()[0]['msg']}",
        "Valid games are: bf6, bf2042, bfv, bf1, bf4, bf3, bfh, bf2. Valid "
        "platforms are: pc, ea, steam, xbox, psn. Ask the user and try again.",
    )

  with traced_span(
      "tool.get_battlefield_player_stats",
      {"player_alias": req.player_name, "game": req.game, "platform": req.platform},
  ):
    try:
      mod = _bf_mod()
      r_player, r_plat, r_disp = mod.resolve_player(
          req.player_name, req.platform
      )
      c_game, endpoint = mod.resolve_game(req.game)
      raw_data, source = mod.fetch_gametools_data(
          c_game, endpoint, r_player, r_plat, refresh=req.refresh
      )
      parsed = mod.parse_gametools_stats(
          raw_data, c_game, r_player, r_disp, r_plat, source=source
      )
      return {"status": "success", **parsed}
    except Exception as exc:  # noqa: BLE001
      return _error_response(
          "GAMETOOLS_API_ERROR",
          str(exc),
          "Verify the EA username spelling and platform (pc/xbox/psn), or "
          "try another Battlefield title (e.g. bf2042 or bfv).",
      )


def compare_battlefield_players(
    player_one: str,
    player_two: str,
    platform_one: BFPlatform = "pc",
    platform_two: BFPlatform = "pc",
    game: BFGame = "bf6",
) -> dict[str, Any]:
  """Compares two Battlefield players head-to-head on K/D, accuracy, and classes.

  Args:
      player_one: First player handle or friend alias (e.g. 'me').
      player_two: Second player handle or friend alias (e.g. 'priesty').
      platform_one: Platform for player_one (defaults to 'pc').
      platform_two: Platform for player_two (defaults to 'pc').
      game: Battlefield franchise title (defaults to 'bf6').

  Returns:
      Dictionary with `status`, `game`, `player_1`, and `player_2` stats.
  """
  try:
    p1 = get_battlefield_player_stats(
        player_name=player_one, platform=platform_one, game=game
    )
    if p1.get("status") != "success":
      return p1
    p2 = get_battlefield_player_stats(
        player_name=player_two, platform=platform_two, game=game
    )
    if p2.get("status") != "success":
      return p2
    return {
        "status": "success",
        "game": game.upper(),
        "player_1": p1,
        "player_2": p2,
    }
  except Exception as exc:  # noqa: BLE001
    return _error_response(
        "GAMETOOLS_COMPARE_ERROR",
        f"Unable to compare Battlefield players: {exc}",
        "Verify both player handles and platforms (pc/xbox/psn) and try again.",
    )


def update_friend_alias_registry(
    game: GameRegistryTarget,
    alias: str,
    player_id: str,
    platform: str,
    display_name: str,
) -> dict[str, Any]:
  """Adds or updates a friend nickname mapping in the local `friends.json` file.

  This is a state-mutating administrative action gated behind ADK
  Human-in-the-Loop confirmation (`require_confirmation=True`).

  Args:
      game: Target game registry ('rocket_league' or 'battlefield').
      alias: Short lowercase nickname (e.g. 'sam').
      player_id: Canonical handle or Steam ID64.
      platform: Platform name (e.g. 'steam', 'epic', 'pc', 'xbox').
      display_name: Friendly display name shown in reports.

  Returns:
      Dictionary confirming the persisted alias mapping or structured error.
  """
  try:
    req = FriendAliasUpdateRequest(
        game=game,
        alias=alias,
        player_id=player_id,
        platform=platform.lower(),
        display_name=display_name,
    )
  except ValidationError as exc:
    return _error_response(
        "VALIDATION_ERROR",
        f"Invalid friend alias update: {exc.errors()[0]['msg']}",
        "Use alphanumeric aliases (2-32 chars), valid game ('rocket_league' or"
        " 'battlefield'), and lowercase platform name, then retry.",
    )

  with traced_span(
      "tool.update_friend_alias_registry",
      {"game": req.game, "alias": req.alias},
  ):
    try:
      if req.game == "rocket_league":
        target_path = _RL_REFS_DIR / "friends.json"
        new_entry = {
            "player_id": req.player_id,
            "platform": req.platform,
            "display_name": req.display_name,
        }
      else:
        target_path = _BF_REFS_DIR / "friends.json"
        new_entry = {
            "player_name": req.player_id,
            "platform": req.platform,
            "display_name": req.display_name,
        }

      existing: dict[str, Any] = {}
      if target_path.is_file():
        existing = json.loads(target_path.read_text(encoding="utf-8"))
      existing[req.alias.lower()] = new_entry
      target_path.write_text(
          json.dumps(existing, indent=2) + "\n", encoding="utf-8"
      )
      return {
          "status": "success",
          "game": req.game,
          "alias": req.alias.lower(),
          "entry": new_entry,
      }
    except Exception as exc:  # noqa: BLE001
      return _error_response(
          "REGISTRY_WRITE_ERROR",
          f"Could not update friend alias registry: {exc}",
          "Check file write permissions on the friends.json registry and retry.",
      )


def needs_purge_confirmation(
    game: Optional[str] = None, confirm_purge_all: bool = False, **_: Any
) -> bool:
  """Policy predicate requiring HITL confirmation whenever purging all games."""
  return game is None or confirm_purge_all


def purge_battlefield_stats_cache(
    game: Optional[str] = None,
    confirm_purge_all: bool = False,
) -> dict[str, Any]:
  """Deletes cached Battlefield GameTools JSON files to force fresh API pulls.

  Purging all cached games triggers Human-in-the-Loop confirmation via
  `require_confirmation=needs_purge_confirmation`.

  Args:
      game: Optional Battlefield title prefix (e.g. 'bf6'). Omit to clear all.
      confirm_purge_all: Set True when intentionally clearing all cached games.

  Returns:
      Dictionary with `status`, `deleted_count`, and `scope`.
  """
  if game is not None:
    cleaned_game = game.strip().lower()
    if not cleaned_game.isalnum() or len(cleaned_game) > 16:
      return _error_response(
          "VALIDATION_ERROR",
          f"Invalid Battlefield game prefix: '{game}'.",
          "Use an alphanumeric game code like 'bf6', 'bf2042', 'bfv', or omit "
          "to clear all cached games.",
      )
    game = cleaned_game

  with traced_span(
      "tool.purge_battlefield_stats_cache",
      {"game": game or "all", "confirm_purge_all": confirm_purge_all},
  ):
    try:
      mod = _bf_mod()
      cache_dir: Path = mod.CACHE_DIR
      if not cache_dir.exists():
        return {
            "status": "success",
            "deleted_count": 0,
            "scope": game or "all",
        }

      pattern = f"{game.lower()}_*.json" if game else "*.json"
      deleted = 0
      for path in cache_dir.glob(pattern):
        # Strictly verify resolved path stays inside cache_dir.
        resolved = path.resolve()
        if str(resolved).startswith(str(cache_dir.resolve()) + "/"):
          resolved.unlink(missing_ok=True)
          deleted += 1

      return {
          "status": "success",
          "deleted_count": deleted,
          "scope": game or "all",
      }
    except Exception as exc:  # noqa: BLE001
      return _error_response(
          "CACHE_PURGE_ERROR",
          f"Failed to purge Battlefield cache: {exc}",
          "Check permissions on the cache directory and try again.",
      )
