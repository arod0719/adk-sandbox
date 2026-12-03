"""Typed ADK FunctionTools for Rocket League, Battlefield, and HITL admin ops."""

from .gaming_tools import (
    compare_battlefield_players,
    compare_rocket_league_players,
    fetch_rocket_league_article_details,
    get_battlefield_player_stats,
    get_rocket_league_coaching_metrics,
    get_rocket_league_player_stats,
    list_rocket_league_news,
    needs_purge_confirmation,
    plot_rocket_league_progression_chart,
    purge_battlefield_stats_cache,
    update_friend_alias_registry,
)

__all__ = [
    "compare_battlefield_players",
    "compare_rocket_league_players",
    "fetch_rocket_league_article_details",
    "get_battlefield_player_stats",
    "get_rocket_league_coaching_metrics",
    "get_rocket_league_player_stats",
    "list_rocket_league_news",
    "needs_purge_confirmation",
    "plot_rocket_league_progression_chart",
    "purge_battlefield_stats_cache",
    "update_friend_alias_registry",
]
