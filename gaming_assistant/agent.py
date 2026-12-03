"""Multi-agent Gaming Assistant ADK App & Coordinator definition.

Architecture:
  - `root_agent` (Coordinator, `gemini-4-hydrogen` / `MEDIUM` thinking): Routes
    queries to specialist sub-agents, preloads cross-session memory via
    `PreloadMemoryTool`, handles Human-in-the-Loop confirmation-gated admin
    tools, and triggers async background memory consolidation in
    `after_agent_callback`.
  - `stats_tracker_agent` (`gemini-4-hydrogen` / `MEDIUM` thinking): Low-latency
    deterministic Rocket League & Battlefield telemetry, comparisons, Matplotlib
    charting, and official news.
  - `coaching_pipeline_agent` (`SequentialAgent`):
      1. `coaching_data_collector` (`MEDIUM` thinking): Gathers telemetry +
         Google Search training packs/guides -> `output_key="coaching_context"`.
      2. `coaching_diagnostic_scorer` (`MEDIUM` thinking, `include_contents="none"`,
         `output_schema=CoachingDiagnostic`): Strict Pydantic classification ->
         `output_key="coaching_diagnostic"`.
      3. `coaching_plan_writer` (`HIGH` thinking, `include_contents="none"`):
         Deep strategic coaching plan rendered cleanly in Markdown.
  - `app` (`google.adk.apps.app.App`): Wires `EventsCompactionConfig`
    (`gemini-3.5-flash-lite` summarizer), implicit/explicit context caching,
    `AgentOpsGuardrailAndAuditPlugin`, `ReflectAndRetryToolPlugin`, and
    `LoggingPlugin`.
"""

from __future__ import annotations

from google.adk.agents import Agent, SequentialAgent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import App, EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.models import Gemini
from google.adk.planners import BuiltInPlanner
from google.adk.plugins.logging_plugin import LoggingPlugin
from google.adk.plugins.reflect_retry_tool_plugin import (
    ReflectAndRetryToolPlugin,
)
from google.adk.tools import FunctionTool
from google.adk.tools.google_search_agent_tool import (
    GoogleSearchAgentTool,
    create_google_search_agent,
)
from google.adk.tools.preload_memory_tool import PreloadMemoryTool
from google.genai import types

from .config import load_settings
from .memory import schedule_async_memory_consolidation
from .observability import configure_logging, configure_tracing
from .plugins import AgentOpsGuardrailAndAuditPlugin
from .prompts import (
    COACHING_COLLECTOR_INSTRUCTION,
    COACHING_DIAGNOSTIC_INSTRUCTION,
    COACHING_PLAN_WRITER_INSTRUCTION,
    COORDINATOR_INSTRUCTION,
    STATS_TRACKER_INSTRUCTION,
)
from .schemas import CoachingDiagnostic
from .tools import (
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

settings = load_settings()
configure_logging(settings)
configure_tracing(settings)

SAFETY_SETTINGS = [
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
        threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
        threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
    ),
    types.SafetySetting(
        category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
        threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
    ),
]

DEFAULT_GEN_CONFIG = types.GenerateContentConfig(
    safety_settings=SAFETY_SETTINGS,
)

STRATEGIC_GEN_CONFIG = types.GenerateContentConfig(
    safety_settings=SAFETY_SETTINGS,
)

# Strategic thinking-effort routing on Gemini 4 Hydrogen:
# MEDIUM for snappy routing, telemetry lookups, and JSON scoring;
# HIGH for deep tactical esports coaching plan synthesis.
FAST_PLANNER = BuiltInPlanner(
    thinking_config=types.ThinkingConfig(
        thinking_level=settings.fast_thinking_level,
    )
)
DEEP_PLANNER = BuiltInPlanner(
    thinking_config=types.ThinkingConfig(
        thinking_level=settings.deep_thinking_level,
    )
)

# Google Search grounding agent (isolated as an AgentTool to avoid AFC conflicts).
search_agent = create_google_search_agent(model=settings.fast_model)
google_search_tool = GoogleSearchAgentTool(agent=search_agent)

# Typed ADK FunctionTools for deterministic telemetry & charting.
stats_tools = [
    FunctionTool(get_rocket_league_player_stats),
    FunctionTool(compare_rocket_league_players),
    FunctionTool(plot_rocket_league_progression_chart),
    FunctionTool(list_rocket_league_news),
    FunctionTool(fetch_rocket_league_article_details),
    FunctionTool(get_battlefield_player_stats),
    FunctionTool(compare_battlefield_players),
]

# Human-in-the-Loop confirmation-gated administrative tools.
update_friend_alias_tool = FunctionTool(
    update_friend_alias_registry,
    require_confirmation=True,
)
purge_cache_tool = FunctionTool(
    purge_battlefield_stats_cache,
    require_confirmation=needs_purge_confirmation,
)

# Specialist 1: Low-latency Stats, Comparisons, Charts & News (MEDIUM thinking).
stats_tracker_agent = Agent(
    name="stats_tracker_agent",
    model=settings.fast_model,
    description=(
        "Retrieves live Rocket League and Battlefield player statistics, "
        "head-to-head comparisons, Matplotlib MMR/matches charts, and official "
        "game news."
    ),
    instruction=STATS_TRACKER_INSTRUCTION,
    generate_content_config=DEFAULT_GEN_CONFIG,
    planner=FAST_PLANNER,
    tools=stats_tools,
)

# Specialist 2: 3-stage Sequential Coaching Pipeline (MEDIUM -> Schema -> HIGH).
coaching_data_collector = Agent(
    name="coaching_data_collector",
    model=settings.fast_model,
    description="Collects player coaching ratios and grounded training pack links.",
    instruction=COACHING_COLLECTOR_INSTRUCTION,
    generate_content_config=DEFAULT_GEN_CONFIG,
    planner=FAST_PLANNER,
    tools=[
        FunctionTool(get_rocket_league_coaching_metrics),
        FunctionTool(get_battlefield_player_stats),
        google_search_tool,
    ],
    output_key="coaching_context",
)

coaching_diagnostic_scorer = Agent(
    name="coaching_diagnostic_scorer",
    model=settings.fast_model,
    description="Classifies player ratios into a strict CoachingDiagnostic JSON schema.",
    instruction=COACHING_DIAGNOSTIC_INSTRUCTION,
    generate_content_config=DEFAULT_GEN_CONFIG,
    planner=FAST_PLANNER,
    include_contents="none",
    output_schema=CoachingDiagnostic,
    output_key="coaching_diagnostic",
)

coaching_plan_writer = Agent(
    name="coaching_plan_writer",
    model=settings.pro_model,
    description="Synthesizes deep tactical coaching reports using HIGH thinking.",
    instruction=COACHING_PLAN_WRITER_INSTRUCTION,
    generate_content_config=STRATEGIC_GEN_CONFIG,
    planner=DEEP_PLANNER,
    include_contents="none",
)

coaching_pipeline_agent = SequentialAgent(
    name="coaching_pipeline_agent",
    description=(
        "Runs an end-to-end esports coaching workflow: gathers Rocket League "
        "or Battlefield telemetry and web training packs, produces a structured"
        " diagnostic classification, and writes an actionable Pro-model "
        "coaching plan."
    ),
    sub_agents=[
        coaching_data_collector,
        coaching_diagnostic_scorer,
        coaching_plan_writer,
    ],
)

# Root Coordinator Agent (MEDIUM thinking router + HITL + async memory).
root_agent = Agent(
    name="gaming_assistant",
    model=settings.fast_model,
    description=(
        "Unified Gaming Assistant coordinator for Rocket League and "
        "Battlefield 6+ telemetry, progression graphing, news, and esports "
        "coaching."
    ),
    instruction=COORDINATOR_INSTRUCTION,
    generate_content_config=DEFAULT_GEN_CONFIG,
    planner=FAST_PLANNER,
    sub_agents=[stats_tracker_agent, coaching_pipeline_agent],
    tools=[
        PreloadMemoryTool(),
        update_friend_alias_tool,
        purge_cache_tool,
    ],
    after_agent_callback=schedule_async_memory_consolidation,
)

# Gemini 4 Hydrogen uses built-in durable implicit context caching (95% discount
# at 4K+ tokens) and does not support explicit ContextCacheConfig API calls.
# Enable explicit ContextCacheConfig automatically when using Gemini 3.x models.
_explicit_context_cache = (
    None
    if "hydrogen" in settings.fast_model.lower()
    else ContextCacheConfig(
        min_tokens=2048,
        ttl_seconds=1800,
        cache_intervals=10,
    )
)

# ADK App binding plugins, low-cost Flash-Lite compaction, and context caching.
app = App(
    name="gaming_assistant",
    root_agent=root_agent,
    plugins=[
        AgentOpsGuardrailAndAuditPlugin(
            use_cloud_dlp=settings.enable_cloud_dlp
        ),
        ReflectAndRetryToolPlugin(
            max_retries=2,
            throw_exception_if_retry_exceeded=False,
        ),
        LoggingPlugin(),
    ],
    events_compaction_config=EventsCompactionConfig(
        compaction_interval=settings.compaction_interval,
        overlap_size=settings.compaction_overlap,
        token_threshold=settings.compaction_token_threshold,
        event_retention_size=6,
        summarizer=LlmEventSummarizer(
            llm=Gemini(model=settings.summarizer_model)
        ),
    ),
    context_cache_config=_explicit_context_cache,
)
