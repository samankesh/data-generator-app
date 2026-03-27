# Data Generator App

A Databricks App for generating realistic synthetic data into Delta tables, UC Volumes, and ZeroMQ streams. Designed for demoing data pipelines — spin up multiple jobs with different schemas, volumes, and cadences to simulate real production data sources.

---

## Table of Contents

- [What It Does](#what-it-does)
- [Quick Start](#quick-start)
- [Prerequisites](#prerequisites)
- [Configuration](#configuration)
- [Deployment](#deployment)
- [Lakebase (Job Persistence)](#lakebase-job-persistence)
- [Architecture](#architecture)
- [Sinks](#sinks)
- [Generator Plugin System](#generator-plugin-system)
- [Built-in Generators](#built-in-generators)
- [Adding a New Generator](#adding-a-new-generator)
- [MCP Server](#mcp-server)
- [Local Development](#local-development)
- [Pattern Reference](#pattern-reference)

---

## What It Does

- **Browse** built-in generator templates or **profile an existing table** to auto-generate a matching config
- **Configure** distribution parameters per field (normal, lognormal, categorical, etc.)
- **Set up correlation bindings** between jobs — link fields across generators for referential integrity, statistical correlation, time-signal coupling, or causal (parent-child) relationships
- **Write** to Delta tables, UC Volume files (JSON/CSV/TXT), or ZeroMQ sockets
- **Monitor** live job status, batch counts, row totals, and logs
- **Export / import** generator configs as portable JSON bundles (prod → staging workflows)
- **MCP server** — connect any MCP client (Claude Desktop, Cursor, Databricks AI Playground) to control the app programmatically

---

## Quick Start

```bash
git clone <this-repo>
cd data-generator-app

# 1. Configure your deployment
cp .env.example .env
# Edit .env with your workspace URL, CLI profile, and PAT

# 2. Deploy (builds frontend + deploys to Databricks)
./deploy.sh --build
```

---

## Prerequisites


| Tool           | Version | Install                                     |
| -------------- | ------- | ------------------------------------------- |
| Databricks CLI | v0.229+ | `brew install databricks/tap/databricks`    |
| Python         | 3.11+   | system or `pyenv`                           |
| Node.js        | 18+     | only needed for `--build` flag              |
| `envsubst`     | any     | `brew install gettext && brew link gettext` |


**Authenticate the CLI before deploying:**

```bash
databricks auth login --host https://your-workspace.cloud.databricks.com \
                      --profile my-profile
```

**Workspace requirements:**

- Unity Catalog enabled
- At least one SQL warehouse (needed for Delta writes and table profiling)
- The deploying user needs CREATE APP privilege or workspace admin

---

## Configuration

All deployment-specific values live in `.env`. This file is gitignored — never commit it.

```bash
cp .env.example .env
```

Then edit `.env`:

```bash
# Required
DATABRICKS_HOST=https://your-workspace.cloud.databricks.com
DATABRICKS_PROFILE=my-cli-profile   # from: databricks auth login
APP_NAME=data-generator              # must be unique per workspace

# Required — Personal Access Token
# Create at: workspace → User Settings → Developer → Access Tokens
# Needs: USE CATALOG, USE SCHEMA, CREATE TABLE on target catalogs
DATABRICKS_PAT=dapi...

# Optional — Lakebase (enables job state persistence across restarts)
# Leave blank to run in memory-only mode (jobs reset on app restart)
LAKEBASE_HOST=
LAKEBASE_PORT=5432
LAKEBASE_DATABASE=datagen_app
LAKEBASE_ENDPOINT_PATH=
```

### Why a PAT?

Databricks Apps in some workspaces inject only M2M credentials (`DATABRICKS_CLIENT_ID` + `DATABRICKS_CLIENT_SECRET`) without a pre-built `DATABRICKS_TOKEN`. A PAT is used to:

1. **Generate short-lived Lakebase credentials** on each app startup (the PAT calls `POST /api/2.0/postgres/credentials` on your behalf)
2. **Authenticate Delta writes** via the Statement Execution API when serverless DatabricksSession is unavailable

The PAT needs the following Unity Catalog privileges on any catalogs you intend to use:

- `USE CATALOG`
- `USE SCHEMA`
- `SELECT` (for profiling)
- `CREATE TABLE` + `MODIFY` (for Delta writes)
- `WRITE VOLUME` (for UC Volume file writes)

---

## Deployment

`deploy.sh` orchestrates everything: generates `app.yaml` from the template (substituting `.env` values), optionally builds the frontend, deploys the bundle, and starts the app.

```bash
# Standard deploy (uses pre-built ui/dist/)
./deploy.sh

# Rebuild the frontend first
./deploy.sh --build

# Deploy to prod target
./deploy.sh --target prod

# Rebuild + prod
./deploy.sh --build --target prod
```

### What deploy.sh does

1. Loads `.env`
2. Runs `envsubst` on `app.yaml.template` → generates `app.yaml` with your PAT and Lakebase config
3. Optionally runs `cd ui && npm run build`
4. Runs `databricks bundle deploy` with workspace vars injected via `-var` flags
5. Runs `databricks bundle run data-generator` to start/restart the app
6. Prints the app URL

### File roles


| File                | Committed    | Purpose                                                 |
| ------------------- | ------------ | ------------------------------------------------------- |
| `app.yaml.template` | ✅            | Runtime config template with `${VAR}` placeholders      |
| `app.yaml`          | ❌ gitignored | Generated by `deploy.sh` — contains your PAT            |
| `databricks.yml`    | ✅            | DABs bundle config — parameterized via variables        |
| `.env.example`      | ✅            | Documents all required variables                        |
| `.env`              | ❌ gitignored | Your actual values                                      |
| `deploy.sh`         | ✅            | Orchestrates everything                                 |
| `ui/dist/`          | ✅            | Pre-built frontend (no Node.js needed on deploy target) |


### Adding a new target workspace

1. Authenticate the CLI: `databricks auth login --host https://new-workspace.cloud.databricks.com --profile new-profile`
2. Update `.env` with the new `DATABRICKS_HOST`, `DATABRICKS_PROFILE`, and `DATABRICKS_PAT`
3. (Optional) Set up Lakebase in the new workspace (see below)
4. Run `./deploy.sh`

---

## Lakebase (Job Persistence)

Without Lakebase, all job state (configurations, run counts, logs) lives in memory and is lost when the app restarts or redeploys. With Lakebase, jobs survive restarts automatically.

### Setup

**1. Create a Lakebase project** (requires Databricks CLI v0.285+):

```bash
databricks postgres create-project datagen-db \
  --json '{"spec": {"display_name": "Data Generator DB"}}' \
  --profile my-profile

# Scale to smallest autoscaling tier (0.5–2 CU)
databricks postgres update-endpoint \
  projects/datagen-db/branches/production/endpoints/primary \
  "spec.autoscaling_limit_min_cu,spec.autoscaling_limit_max_cu" \
  --json '{"spec": {"autoscaling_limit_min_cu": 0.5, "autoscaling_limit_max_cu": 2.0}}' \
  --profile my-profile
```

**2. Get the endpoint host:**

```bash
databricks postgres list-endpoints projects/datagen-db/branches/production \
  --profile my-profile -o json | python3 -c "
import json,sys; print(json.load(sys.stdin)[0]['status']['hosts']['host'])"
```

**3. Create the database:**

```bash
TOKEN=$(databricks postgres generate-database-credential \
  projects/datagen-db/branches/production/endpoints/primary \
  --profile my-profile -o json | python3 -c "import json,sys; print(json.load(sys.stdin)['token'])")

LAKEBASE_HOST=<host-from-step-2>
YOUR_EMAIL=you@company.com

PGPASSWORD=$TOKEN psql \
  "host=$LAKEBASE_HOST port=5432 dbname=postgres user=$YOUR_EMAIL sslmode=require" \
  -c "CREATE DATABASE datagen_app;"
```

**4. Update `.env`:**

```bash
LAKEBASE_HOST=<host-from-step-2>
LAKEBASE_PORT=5432
LAKEBASE_DATABASE=datagen_app
LAKEBASE_ENDPOINT_PATH=projects/datagen-db/branches/production/endpoints/primary
```

**5. Redeploy:** `./deploy.sh`

### How the credential refresh works

On each app startup, the app uses your `DATABRICKS_PAT` to call `POST /api/2.0/postgres/credentials`, which returns a short-lived Lakebase OAuth token. The token's `sub` claim becomes the PostgreSQL username. The app will reconnect automatically if the token expires (Lakebase tokens are valid for 1 hour).

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        Databricks App                            │
│                                                                  │
│   ┌─────────────────────┐     ┌──────────────────────────────┐  │
│   │   React Frontend    │     │      FastAPI Backend          │  │
│   │   (Vite+TypeScript) │────▶│      src/app.py               │  │
│   └─────────────────────┘     └──────────────┬───────────────┘  │
│                                              │                  │
│                               ┌──────────────▼───────────────┐  │
│                               │       APScheduler             │  │
│                               │    src/scheduler.py           │  │
│                               └──────────────┬───────────────┘  │
│                                              │                  │
│   ┌──────────────────────────────────────────▼──────────────┐  │
│   │              Generator Registry                          │  │
│   │   Python subclasses + JSON configs (auto-discovered)     │  │
│   └──────────────────────────────────────────┬──────────────┘  │
│                                              │                  │
│   ┌──────────────────────────────────────────▼──────────────┐  │
│   │                    Sink Layer                             │  │
│   │   DeltaSink (warehouse API)  FileSink (Databricks Files API) │
│   │   ZeroMQSink                                              │  │
│   └──────────────────────────────────────────┬──────────────┘  │
│                                              │                  │
│   ┌──────────────────────────────────────────▼──────────────┐  │
│   │              Lakebase (PostgreSQL)                        │  │
│   │   Jobs · Configs · Logs · Bindings (optional)             │  │
│   └───────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────┘
                              │
              ┌───────────────┼───────────────┐
              ▼               ▼               ▼
        Delta Tables    UC Volumes       ZeroMQ
```

---

## Sinks

Each job writes to one of three sink types:


| Sink       | Config                                | Notes                                                              |
| ---------- | ------------------------------------- | ------------------------------------------------------------------ |
| **Delta**  | `catalog.schema.table`                | Creates table automatically; uses Statement Execution API          |
| **File**   | `/Volumes/catalog/schema/volume/path` | NDJSON / CSV / TSV; uses Databricks Files REST API (bypasses FUSE) |
| **ZeroMQ** | `tcp://*:5555`                        | PUSH/PUB patterns; requires pyzmq on consumer                      |


---

## Generator Plugin System

Generators are discovered from two sources at startup:

- **Python classes** — any `.py` in `src/generators/` subclassing `BaseGenerator`
- **JSON configs** — every `.json` in `src/generators/configs/` auto-wrapped in `ConfigurableGenerator`

### Generation pipeline (per batch)

```
1. SAMPLE     — draw values from configured distributions (incl. correlation bindings)
2. POST-PROC  — per-field ops: round, abs, clamp, floor, int
3. TRANSFORMS — named patterns: lookup, timestamp_add, conditional_null, etc.
4. OUTPUT     — select output_fields columns in declared order
```

### Correlation bindings

Jobs can be linked to produce correlated data:


| Type          | Effect                                                                              |
| ------------- | ----------------------------------------------------------------------------------- |
| `shared_pool` | Sample field values from a source job's recent sink output (FK integrity)           |
| `statistical` | Gaussian copula correlation — approximate Pearson ρ to a source field               |
| `time_signal` | Scale this job's batch size by the source job's throughput ratio                    |
| `causal`      | Row-aligned parent→child: this field receives values from the source field directly |


Bindings are configured per-field when creating a job and can be edited live (take effect on the next batch without a restart).

---

## Built-in Generators

### General Purpose


| Generator                | Cols | Key Features                                                                     |
| ------------------------ | ---- | -------------------------------------------------------------------------------- |
| `ecommerce_orders`       | 10   | Lognormal amounts, weighted product categories, regional distribution            |
| `iot_sensors`            | 10   | Per-sensor-type distributions (temp/humidity/pressure/vibration), anomaly spikes |
| `financial_transactions` | 11   | Signed amounts (debits negative), fraud score boosted for fraud rows             |
| `clickstream`            | 11   | Session grouping (Poisson size), 20% anonymous users, weighted page URLs         |


### Wiz Security


| Generator             | Cols | Key Features                                               |
| --------------------- | ---- | ---------------------------------------------------------- |
| `wiz_audit_logs`      | 16   | Conditional actor fields; 36 action types                  |
| `wiz_issue_history`   | 15   | Correlated timestamps; conditional nulls based on status   |
| `wiz_vuln_exceptions` | 15   | Reviewer fields null when UNDER_REVIEW; conditional expiry |


### Nexpose / InsightVM


| Generator                 | Cols | Key Features                                                      |
| ------------------------- | ---- | ----------------------------------------------------------------- |
| `nexpose_fact_scan`       | 13   | finished derived from started + duration; aborted scans truncated |
| `nexpose_vuln_exceptions` | 14   | Vulnerability lookup; scope-conditional nulls                     |
| `nexpose_fact_asset_scan` | 10   | Vuln count scaled by credential status                            |


### Cloudflare


| Generator                    | Cols | Key Features                                      |
| ---------------------------- | ---- | ------------------------------------------------- |
| `cloudflare_audit_logs`      | 17   | 28 action/resource pairs; actor lookup            |
| `cloudflare_access_requests` | 12   | User lookup (email, id, country, IP correlated)   |
| `cloudflare_warp_toggles`    | 9    | Device lookup (hostname, serial, user correlated) |


---

## Adding a New Generator

Drop a `.json` in `src/generators/configs/` — discovered on next app start.

```json
{
  "name": "my_generator",
  "description": "What this produces.",
  "fields": [
    { "name": "id",         "type": "string",    "distribution": { "type": "uuid", "params": {} } },
    { "name": "amount",     "type": "float",     "distribution": { "type": "lognormal", "params": { "mean": 3.5, "sigma": 0.8 } },
                                                  "post": [{ "op": "abs" }, { "op": "round", "decimals": 2 }] },
    { "name": "category",   "type": "string",    "distribution": { "type": "categorical", "params": { "categories": ["A","B","C"], "weights": [50,30,20] } } },
    { "name": "created_at", "type": "timestamp", "distribution": { "type": "timestamp_sequence", "params": { "start_offset_seconds": 86400, "freq_seconds": 60, "jitter_seconds": 10 } } }
  ],
  "transforms": [],
  "output_fields": ["id", "amount", "category", "created_at"]
}
```

You can also **profile an existing table** from the UI (Configs → Profile Table) to auto-generate a matching config, then export/import it between environments.

### Distribution types


| Type                 | Params                                                   | Use For                                 |
| -------------------- | -------------------------------------------------------- | --------------------------------------- |
| `uuid`               | —                                                        | Unique string IDs                       |
| `constant`           | `value`                                                  | Fixed value every row                   |
| `categorical`        | `categories`, `weights`                                  | Enums, string types                     |
| `normal`             | `mean`, `std`                                            | Symmetric continuous values             |
| `lognormal`          | `mean`, `sigma`, `shift`                                 | Right-skewed values (prices, durations) |
| `uniform`            | `min`, `max`                                             | Bounded random values                   |
| `exponential`        | `scale`                                                  | Time between events                     |
| `poisson`            | `lambda`                                                 | Count data                              |
| `bernoulli`          | `p`                                                      | Boolean flags                           |
| `timestamp_sequence` | `start_offset_seconds`, `freq_seconds`, `jitter_seconds` | Time series                             |


---

## MCP Server

The app exposes an MCP server so any MCP client (Claude Desktop, Cursor, Databricks AI Playground) can control it programmatically.

**SSE endpoint:** `https://<app-url>/mcp/sse`

**Supported tools:** `list_generators`, `get_generator_schema`, `preview_generator`, `profile_table`, `export_configs`, `import_configs`, `list_jobs`, `get_job_status`, `create_job`, `stop_job`, `delete_job`

**Claude Desktop** (`~/.claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "data-generator": {
      "url": "https://<your-app-url>/mcp/sse",
      "type": "sse"
    }
  }
}
```

Discovery doc: `GET https://<app-url>/.well-known/mcp.json`

---

## Local Development

```bash
# Python environment
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Frontend
cd ui && npm install && cd ..

# Set env vars for local auth (Delta writes + profiling)
export DATABRICKS_HOST=https://your-workspace.cloud.databricks.com
export DATABRICKS_TOKEN=dapi...   # or DATABRICKS_PAT

# Run backend (hot reload)
uvicorn src.app:app --reload --port 8000

# Run frontend (separate terminal, proxies /api → :8000)
cd ui && npm run dev
# Open http://localhost:5173
```

Without `DATABRICKS_HOST`/`DATABRICKS_TOKEN`, Delta writes and table profiling are unavailable, but the UI and generator preview still work.

---

## Pattern Reference


| Pattern                       | Key Params                                                                                               | Effect                                        |
| ----------------------------- | -------------------------------------------------------------------------------------------------------- | --------------------------------------------- |
| `timestamp_add`               | `from_field`, `delta_field`, `unit`, `output_field`                                                      | Derive timestamp by adding a duration column  |
| `timestamp_add_status_factor` | `from_field`, `delta_field`, `unit`, `output_field`, `status_field`, `completed_value`, `factor_min/max` | Like above but truncates non-completed rows   |
| `copy_field`                  | `source_field`, `output_field`                                                                           | Duplicate a column                            |
| `conditional_copy`            | `source_field`, `output_field`, `condition`, `when_false`                                                | Conditional column copy                       |
| `lookup`                      | `index_field`, `table`, `output_fields`                                                                  | Map integer index to correlated column values |
| `value_map`                   | `input_field`, `output_field`, `mapping`, `default`                                                      | Map categorical values                        |
| `conditional_null`            | `condition`, `when_true_null`, `when_false_null`                                                         | Null columns based on a condition             |
| `value_override`              | `condition`, `set`                                                                                       | Override field values when condition is met   |
| `category_scale`              | `value_field`, `category_field`, `scales`                                                                | Scale a numeric column per-category           |
| `negate_if`                   | `value_field`, `condition`                                                                               | Make values negative on condition             |
| `boost_if`                    | `value_field`, `condition`, `boost_min/max`, `clamp_min/max`                                             | Add random boost + clamp                      |
| `category_distribution`       | `output_field`, `category_field`, `distributions`                                                        | Different distributions per category          |
| `anomaly_spike`               | `value_field`, `condition`, `spike_min/max`                                                              | Multiply values by spike factor               |
| `name_from_email`             | `email_field`, `output_field`                                                                            | Derive display name from email                |
| `session_group`               | `output_field`, `avg_group_size`                                                                         | Assign shared session IDs to row groups       |


### Condition format

```json
{ "field": "status", "op": "eq",     "value": "RESOLVED" }
{ "field": "status", "op": "ne",     "value": "OPEN" }
{ "field": "status", "op": "in",     "values": ["RESOLVED", "REJECTED"] }
{ "field": "status", "op": "not_in", "values": ["OPEN", "IN_PROGRESS"] }
```

