# Personal ADK Gaming Assistant

A multi-agent **Agent Development Kit (ADK)** gaming assistant for **Rocket League** and **Battlefield 6+**, designed to run seamlessly on a local **Raspberry Pi / homelab** (zero cloud dependencies required) while implementing production AgentOps patterns ready for optional Google Cloud deployment.

---

## Raspberry Pi / Homelab Quickstart

Pulling updates onto your Raspberry Pi keeps the exact same `.env` file, port `9999` web UI, `/api/chat` contract, and `/dev-ui` inline Matplotlib charts:

```bash
git pull
pip install -r requirements.txt
python3 ui/server.py
```

- **Zero cloud setup required:** By default, sessions persist to local SQLite (`.adk/sessions.db`), long-term memory persists to local SQLite (`.adk/memory.db`), secrets load from your existing `.env` (`/home/raspberrypi4/ADK/.env` or repo root), and logs emit PII-redacted structured JSON to stdout.
- **Health check:** `GET http://<pi-ip>:9999/healthz`
- **Web UI:** `http://<pi-ip>:9999/` (custom Gemini-style UI with inline Matplotlib charts via `/dev-ui`)
- **ADK Dev UI (optional):** `adk web --port 8000`

---

## Multi-Agent & AgentOps Architecture

```
gaming_assistant/
├── __init__.py              # Exports ADK `app` and `root_agent`
├── agent.py                 # Multi-agent topology, ADK App, plugins, compaction & cache
├── config.py                # Centralized settings + Secret Manager / `.env` loader
├── memory.py                # Persistent SQLite / Vertex AI Memory Bank + async consolidation
├── observability.py         # Structured JSON logging (Cloud Logging) + OpenTelemetry tracing
├── pii.py                   # Regex + optional Cloud DLP scrubbing for logs & memory
├── plugins.py               # BasePlugin: prompt/tool guardrails + correlated intent/outcome logs
├── prompts.py               # Dedicated persona/policy constitution & sub-agent instructions
├── schemas.py               # Explicit Pydantic input/output schemas & Literal constraints
├── sessions.py              # Persistent DatabaseSessionService (SQLite/Postgres) / Vertex AI
├── tools/
│   └── gaming_tools.py      # Typed ADK FunctionTools + HITL confirmation gates
└── skills/
    ├── battlefield-tracker/ # GameTools Network API client (BF6 default) + friends.json
    └── rocket-league/       # RLStats API client, Matplotlib MMR charts, news & benchmarks
evals/
├── gaming_assistant.evalset.json  # ADK golden trajectory & guardrail evaluation suite
└── test_config.json               # Pass thresholds (`tool_trajectory_avg_score`, `response_match_score`)
infra/
├── main.tf                  # Optional GCP Terraform (Artifact Registry, SA, Secret Manager, Cloud Run v2)
├── variables.tf
└── outputs.tf
tests/                       # Hermetic pytest suite (tools, guardrails, PII, memory, FastAPI, eval schemas)
ui/
├── server.py                # FastAPI backend (`:9999`), `/api/chat`, `/healthz`, `/dev-ui`
└── templates/index.html     # Gemini-style front-end
```

### Orchestration & Strategic Model / Thinking Routing

1. **`gaming_assistant` (`root_agent` — `gemini-4-hydrogen`, `MEDIUM` thinking)**
   - Routes user intent across specialist sub-agents, recalls prior sessions via `PreloadMemoryTool`, triggers non-blocking background memory consolidation (`asyncio.create_task` in `after_agent_callback`), and owns confirmation-gated admin tools.
2. **`stats_tracker_agent` (`gemini-4-hydrogen`, `MEDIUM` thinking)**
   - Handles low-latency Rocket League & Battlefield telemetry lookups, head-to-head comparisons, dark-mode Matplotlib MMR/match progression charts, and official Rocket League news scraping.
3. **`coaching_pipeline_agent` (`SequentialAgent` — `MEDIUM` → Schema → `HIGH` thinking)**
   - **`coaching_data_collector` (`gemini-4-hydrogen`, `MEDIUM` thinking):** Pulls coaching telemetry ratios and Google Search training packs/guides (`output_key="coaching_context"`).
   - **`coaching_diagnostic_scorer` (`gemini-4-hydrogen`, `MEDIUM` thinking, `include_contents="none"`, `output_schema=CoachingDiagnostic`):** Produces a strict JSON diagnostic classification (`output_key="coaching_diagnostic"`).
   - **`coaching_plan_writer` (`gemini-4-hydrogen`, `HIGH` thinking, `include_contents="none"`):** Synthesizes an actionable, prioritized esports coaching plan from the structured state without full chat history bloat.
4. **Background Compaction Summarizer (`gemini-3.5-flash-lite`)**
   - `EventsCompactionConfig` uses `gemini-3.5-flash-lite` for low-cost background history summarization, while Gemini 4 Hydrogen's built-in durable implicit context caching automatically discounts repeated prefixes by 95% (explicit `ContextCacheConfig` activates automatically if you override to a Gemini 3.x model).

### AgentOps Hardening Highlights

- **Tool Design & Guided Recovery:** All tools use descriptive `verb_object` names, Google-style `Args`/`Returns` docstrings, explicit Pydantic validation, structured error dicts with `recovery_hint`, and `ReflectAndRetryToolPlugin`.
- **Context & Persistent Memory:** ADK `App` configures `EventsCompactionConfig` (`LlmEventSummarizer`), `ContextCacheConfig`, persistent `DatabaseSessionService` (SQLite locally, Cloud SQL Postgres or `VertexAiSessionService` in GCP), and async background memory consolidation (`SqliteMemoryService` / `VertexAiMemoryBankService`).
- **Guardrails & HITL Hooks:** `AgentOpsGuardrailAndAuditPlugin` enforces `before_model_callback` prompt-injection/exfiltration blocking, `before_tool_callback` path-traversal/shell-metacharacter/SSRF allowlists, Gemini `SafetySetting`s, and `require_confirmation` Human-in-the-Loop gates on state-mutating tools (`update_friend_alias_registry`, `purge_battlefield_stats_cache`).
- **Observability & PII Scrubbing:** Correlated `tool_intent` and `tool_outcome` structured JSON logs with latency, OpenTelemetry spans around every external API call (exportable to Cloud Trace), and automatic PII/secret redaction across logs and memory (regex locally, optional Cloud DLP `deidentify_content`).

---

## Available Capabilities

### 1. Rocket League Coach & Tracker (`rocket-league`)
- **Friend Alias Mappings:** `me` / `alex`, `will` / `priesty`, `erik` / `rumble`, `david`, `emilio` / `flux` (plus HITL-gated `update_friend_alias_registry`).
- **Dynamic Season Detection & Percentiles:** Resolves the latest active season, MMR, division, and global percentile.
- **Multi-Player Progression Charts:** Generates inline dark-mode Matplotlib charts served over `/dev-ui`.
- **Sequential Esports Coaching:** Diagnoses shot accuracy, saves/win, and assists/win against rank benchmarks and grounds recommendations in custom training packs.
- **News & Patch Notes:** Lists latest official Rocket League news and scrapes full article details from `https://www.rocketleague.com`.

### 2. Battlefield Stat Tracker (`battlefield-tracker`)
- **GameTools Network API:** Public, keyless REST API defaulting to **BF6** (also supports `bf2042`, `bfv`, `bf1`, `bf4`, `bf3`, `bfh`, `bf2`).
- **Combat, Class, Weapon & Vehicle Telemetry:** K/D, Infantry K/D, Human Kill %, accuracy, top classes, top weapons, and top vehicles with local caching and HITL-gated cache purge.

---

## Environment Configuration

Copy `.env.example` to `.env` (`.env` is gitignored — never commit secrets):

```env
GOOGLE_API_KEY=your_google_gemini_api_key_here
GOOGLE_GENAI_USE_VERTEXAI=False
RLSTATS_API_KEY=your_rlstats_api_key_here
```

Optional overrides (all disabled by default for Raspberry Pi):
- `ADK_FAST_MODEL` / `ADK_PRO_MODEL` (default `gemini-4-hydrogen`), `ADK_SUMMARIZER_MODEL` (default `gemini-3.5-flash-lite`)
- `ADK_FAST_THINKING_LEVEL` (default `MEDIUM`; supports `LOW`, `MEDIUM`, `HIGH`) / `ADK_DEEP_THINKING_LEVEL` (default `HIGH`)
- `SESSION_SERVICE_URI` (default local SQLite `.adk/sessions.db`; supports `postgresql+asyncpg://...`)
- `USE_SECRET_MANAGER=true`, `ENABLE_CLOUD_TRACE=true`, `ENABLE_CLOUD_LOGGING=true`, `ENABLE_CLOUD_DLP=true`

---

## Testing & Evaluations

```bash
# Run unit, guardrail, PII, FastAPI, and ADK EvalSet schema tests (offline, zero API keys needed)
make test

# Run live ADK golden evaluations (requires GOOGLE_API_KEY)
make eval
```

GitHub Actions (`.github/workflows/ci.yml`) automatically runs `pytest`, Python compile checks, ADK EvalSet schema verification, and `terraform fmt`/`validate` on every push and pull request.

---

## Optional Google Cloud Production Deployment

> **Note:** Not required for Raspberry Pi / homelab usage.

For cloud deployments, optional SDKs live in `requirements-cloud.txt`, declarative Terraform lives in `infra/`, and a non-root container image is defined in `Dockerfile`:

```bash
# Optional: provision Artifact Registry, least-privilege SA, Secret Manager & Cloud Run v2
cd infra && terraform init && terraform plan -var="project_id=<YOUR_PROJECT_ID>"

# Optional: deploy directly to Vertex AI Agent Engine with Cloud Trace
make deploy-agent-engine GCP_PROJECT=<YOUR_PROJECT_ID> GCP_REGION=us-central1

# Optional: deploy to Cloud Run with Secret Manager mounts
make deploy-cloud-run GCP_PROJECT=<YOUR_PROJECT_ID> GCP_REGION=us-central1
```
