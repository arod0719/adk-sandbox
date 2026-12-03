"""Explicit Pydantic input/output schemas for tools and structured agent outputs."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

RLPlatform = Literal["steam", "ps4", "xbox", "switch", "epic"]
BFPlatform = Literal["pc", "ea", "steam", "xbox", "psn", "ps4", "xboxone"]
BFGame = Literal[
    "bf6", "bf2042", "bfv", "bf5", "bf1", "bf4", "bf3", "bfh", "hardline", "bf2"
]
ChartMetric = Literal["mmr", "matches"]
GameRegistryTarget = Literal["rocket_league", "battlefield"]


class RocketLeagueStatsRequest(BaseModel):
  """Validated parameters for fetching Rocket League seasonal player statistics."""

  player: str = Field(
      min_length=1,
      max_length=64,
      description="Player handle, Steam ID64, or friend alias (e.g. 'me', 'will').",
  )
  platform: RLPlatform = Field(
      default="steam",
      description="Gaming platform: steam, ps4, xbox, switch, or epic.",
  )
  season: Optional[int] = Field(
      default=None,
      ge=1,
      le=100,
      description="Optional season number (defaults to latest active season).",
  )
  is_legacy: bool = Field(
      default=False,
      description="Set True only when querying pre-Free-to-Play OG seasons.",
  )


class RocketLeagueCompareRequest(BaseModel):
  """Validated parameters for comparing two Rocket League players."""

  player_one: str = Field(
      min_length=1,
      max_length=64,
      description="First player username, ID, or friend alias.",
  )
  player_two: str = Field(
      min_length=1,
      max_length=64,
      description="Second player username, ID, or friend alias.",
  )
  platform_one: RLPlatform = Field(
      default="steam", description="Platform for the first player."
  )
  platform_two: RLPlatform = Field(
      default="steam", description="Platform for the second player."
  )
  season: Optional[int] = Field(
      default=None, ge=1, le=100, description="Optional season number."
  )
  is_legacy: bool = Field(
      default=False, description="Set True for legacy OG seasons."
  )


class RocketLeagueChartRequest(BaseModel):
  """Validated parameters for plotting multi-season MMR or match charts."""

  gamemode: str = Field(
      default="2v2",
      min_length=2,
      max_length=32,
      description="Playlist name or natural alias (e.g. '2s', '3v3', 'rumble').",
  )
  players: str = Field(
      default="me",
      min_length=1,
      max_length=256,
      description="Comma-separated player names/aliases (e.g. 'me,will').",
  )
  metric: ChartMetric = Field(
      default="mmr", description="Metric to plot: 'mmr' or 'matches'."
  )
  seasons: Optional[str] = Field(
      default=None,
      max_length=64,
      pattern=r"^[0-9,\-\s]+$",
      description="Optional season range string (e.g. '10-15' or '20,22,24').",
  )
  limit_seasons: Optional[int] = Field(
      default=None,
      ge=1,
      le=40,
      description="Optional count of most recent seasons to plot.",
  )


class RocketLeagueNewsRequest(BaseModel):
  """Validated parameters for listing official Rocket League news articles."""

  count: int = Field(
      default=5, ge=1, le=15, description="Number of articles to return."
  )
  offset: int = Field(
      default=0, ge=0, le=100, description="Pagination offset into news feed."
  )


class BattlefieldStatsRequest(BaseModel):
  """Validated parameters for fetching Battlefield series player statistics."""

  player_name: str = Field(
      default="me",
      min_length=1,
      max_length=64,
      description="EA handle, player username, or friend alias ('me', 'will').",
  )
  platform: BFPlatform = Field(
      default="pc",
      description="Platform: pc, ea, steam, xbox, psn, ps4, or xboxone.",
  )
  game: BFGame = Field(
      default="bf6",
      description="Battlefield franchise title (defaults to 'bf6').",
  )
  refresh: bool = Field(
      default=False,
      description="Set True to bypass local disk cache and fetch live stats.",
  )


class FriendAliasUpdateRequest(BaseModel):
  """Validated parameters for adding or updating a friend roster alias (HITL)."""

  game: GameRegistryTarget = Field(
      description="Target roster registry: 'rocket_league' or 'battlefield'."
  )
  alias: str = Field(
      min_length=2,
      max_length=32,
      pattern=r"^[a-zA-Z0-9_-]+$",
      description="Short nickname to bind (letters, digits, hyphens, underscores).",
  )
  player_id: str = Field(
      min_length=1,
      max_length=64,
      pattern=r"^[a-zA-Z0-9_.\-]+$",
      description="Canonical in-game handle or Steam ID64.",
  )
  platform: str = Field(
      min_length=2,
      max_length=16,
      pattern=r"^[a-z0-9]+$",
      description="Platform identifier (e.g. 'steam', 'epic', 'pc', 'xbox').",
  )
  display_name: str = Field(
      min_length=1,
      max_length=48,
      description="Human-readable display name shown in stat summaries.",
  )


class CoachingDiagnostic(BaseModel):
  """Structured coaching diagnostic schema enforced via ADK `output_schema`."""

  player: str = Field(description="Canonical display name of the evaluated player.")
  gamemode: str = Field(description="Evaluated Rocket League playlist.")
  current_rank: str = Field(description="Current rank and division string.")
  shot_accuracy_assessment: Literal[
      "under_converting", "consistent", "clinical_finisher", "insufficient_data"
  ] = Field(description="Classification based on goals/shots percentage.")
  defensive_ratio_assessment: Literal[
      "defensive_overload", "balanced", "aggressive_rotator", "insufficient_data"
  ] = Field(description="Classification based on saves-per-win ratio.")
  playmaking_assessment: Literal[
      "master_playmaker", "balanced", "solo_focus", "insufficient_data"
  ] = Field(description="Classification based on assists-per-win ratio.")
  primary_improvement_focus: str = Field(
      min_length=5,
      max_length=200,
      description="Highest-leverage mechanic or rotational habit to improve.",
  )
  recommended_drills: list[str] = Field(
      min_length=1,
      max_length=5,
      description="Concrete drills, training pack codes, or tactical habits.",
  )
