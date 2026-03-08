# Autonomous CI Failure Fixer

Autonomous CI Failure Fixer is a production-style Python service that watches failed GitHub Actions runs, diagnoses the failure, proposes a minimal code fix, validates that fix in an isolated workspace, and opens a pull request only when the result is safe.

It supports two ways to start a fix:

- automatic mode through a real GitHub `workflow_run` webhook
- manual mode through the Streamlit console, where an operator selects a failed run and clicks `Attempt Fix`

The system is designed to be safe by default:

- only allowlisted paths can be edited
- secret-like files are blocked
- fixes must pass lint and tests before a PR is opened
- low-confidence or repeated failures are escalated to a human

## What This Project Solves

CI pipelines often fail for small, repetitive reasons:

- wrong arithmetic or assertion-breaking code changes
- missing imports or dependency declarations
- simple syntax mistakes
- lint violations
- missing CI environment variables

Instead of asking a developer to inspect logs, clone the repo, patch the issue, rerun tests, and open a PR manually, this project automates that workflow for supported Python repositories.

## Core Capabilities

- FastAPI service for webhook ingestion, run inspection, retry, and manual triggering
- LangGraph orchestration with explicit state transitions
- GitHub REST API integration for logs, repository metadata, branch publishing, and PR creation
- isolated reproduction and validation flow using disposable workspaces
- OpenAI-backed patch generation with strict JSON-schema-constrained output
- heuristic fallback patching for predictable local demos and API-fallback scenarios
- PostgreSQL persistence for runs, failures, patches, validation results, PR events, and escalations
- Streamlit operations console for operators
- Prometheus metrics and Grafana dashboard support

## End-to-End Flow

The chart below matches the current implementation.

```mermaid
flowchart TD
    A[Start] --> B{Trigger source}

    B -->|Automatic| C[GitHub workflow_run webhook]
    B -->|Manual| D[Streamlit operator selects repo and failed run]

    C --> E[POST /webhook/github]
    D --> F[GET /github/failed-runs]
    F --> G[Select failed workflow run]
    G --> H[POST /runs/manual]

    H --> I[Build workflow_run-style event from GitHub API]
    E --> J[Verify webhook signature]
    I --> K[Validate event]
    J --> K

    K --> L{completed failure and not autofix branch?}
    L -->|No| M[Ignore or reject request]
    L -->|Yes| N[ingest_agent]

    N --> O[Create ci_run record]
    O --> P[Prepare disposable workspace]
    P --> Q[Resolve CI commands]
    Q --> R[triage_agent]

    R --> S[Fetch CI logs]
    S --> T[Classify failure]
    T --> U[Persist ci_failure]
    U --> V[diagnose_agent]

    V --> W[Find likely root cause and editable files]
    W --> X[reproduce_agent]
    X --> Y[Replay failing command]
    Y --> Z{workspace ready or reproduction acceptable?}

    Z -->|No| AA[escalate_agent]
    Z -->|Yes| AB[patch_agent]

    AB --> AC{Patch mode}
    AC -->|openai| AD[OpenAI Responses API]
    AC -->|openai_with_fallback| AD
    AC -->|heuristic| AE[Heuristic patch rules]

    AD --> AF{LLM patch generated?}
    AF -->|Yes| AG[Build patch candidate]
    AF -->|No| AE
    AE --> AG

    AG --> AH[Rebuild diff locally]
    AH --> AI[Guardrails: allowlist blocked paths minimal diff]
    AI --> AJ{Patch safe?}

    AJ -->|No| AA
    AJ -->|Yes| AK[Persist patch_attempt]
    AK --> AL[validate_agent]

    AL --> AM[Apply patch to disposable workspace]
    AM --> AN[Run lint and tests]
    AN --> AO[evaluation_agent]

    AO --> AP{Validation passed and confidence above threshold?}
    AP -->|Yes| AQ[pr_agent]
    AP -->|No, retry budget remains| AR[Retry from diagnose_agent]
    AP -->|No, low confidence or exhausted| AA

    AQ --> AS[Create unique autofix branch]
    AS --> AT[Commit and push fix]
    AT --> AU[Open pull request]
    AU --> AV[Persist pr_event]
    AV --> AW[close_run]

    AA --> AX[Persist escalation]
    AX --> AW

    AR --> V
    AW --> AY[Mark run closed]
```

## State Machine

The workflow moves through these states:

```text
pending -> triaged -> reproduced -> patched -> validated -> pr_opened -> closed
pending -> triaged -> reproduced -> patched -> validated -> escalated -> closed
```

Terminal decision rules:

- open a PR only if validation passes and confidence meets the threshold
- escalate if the patch is unsafe, confidence is too low, workspace preparation fails, or retries are exhausted

## Architecture Overview

### FastAPI

The API layer is responsible for:

- receiving GitHub webhooks
- exposing manual trigger endpoints
- returning run history and run details
- exposing Prometheus metrics
- exposing health and readiness probes

Main entrypoint:

- [app/main.py]

### LangGraph Workflow

The orchestration layer connects the autonomous agents and routing logic.

Workflow definition:

- [app/graph/workflow.py]

### Agents

- `ingest_agent`
  - creates a run record
  - prepares a disposable workspace
  - resolves CI commands
- `triage_agent`
  - fetches logs
  - classifies failure type
- `diagnose_agent`
  - identifies probable root cause and target files
- `reproduce_agent`
  - reruns the failure in an isolated workspace
- `patch_agent`
  - generates a patch through OpenAI or heuristics
- `validate_agent`
  - applies the patch and reruns lint/tests
- `evaluation_agent`
  - decides PR, retry, or escalation
- `pr_agent`
  - creates a unique autofix branch, pushes it, and opens a PR
- `escalate_agent`
  - records the reason for human review

Agent implementations:

- [app/agents]

### Patch Generation

Patch generation supports three modes:

- `openai`
  - OpenAI is required
  - no heuristic fallback
- `openai_with_fallback`
  - OpenAI is tried first
  - heuristic fallback is used if the API call fails
- `heuristic`
  - no LLM call
  - useful for deterministic local demos

Patch services:

- [app/services/openai_patch_client.py]
- [app/services/patch_engine.py]

### Persistence

PostgreSQL stores:

- `ci_runs`
- `ci_failures`
- `patch_attempts`
- `validation_results`
- `pr_events`
- `escalations`

Database models:

- [app/db/models.py]

### Operations Console

The Streamlit UI lets an operator:

- trigger the local demo
- inspect run history
- review failures, patch diffs, validations, PRs, and escalations
- load failed runs from a real GitHub repo
- trigger a fix manually for a selected failed run

UI entrypoint:

- [streamlit_app.py]

## Repository Layout

```text
app/
  agents/                 LangGraph agent nodes
  api/                    request and response schemas
  core/                   shared model compatibility and types
  db/                     SQLAlchemy models and repository helpers
  graph/                  workflow state and orchestration
  metrics/                Prometheus metric service
  services/               GitHub, workspace, patching, and runner services
demo/
  buggy_repo/             intentionally broken local demo repository
  workflow_run_failed.json
docs/
  architecture.md
  runbook.md
tests/
  unit/
  integration/
docker-compose.yml
README.md
streamlit_app.py
```

## Supported Failure Classes

Current V1 support:

- missing dependency or import error
- syntax error
- lint failure
- simple deterministic test assertion failure
- missing CI environment variable

The system is intentionally narrow for safety. It is best suited to standard Python repositories and common GitHub Actions pipelines.

## Safety Guardrails

The project does not directly push to `main`.

Guardrails in effect:

- edits only on allowlisted paths such as `src/`, `app/`, `tests/`, `.github/workflows/`, `requirements.txt`, and `pyproject.toml`
- secret-like files such as `.env`, `.pem`, `.key`, `terraform.tfvars`, `credentials`, and `secrets` are blocked
- patch size is limited
- empty patches are rejected
- validation must pass before a PR can be opened
- autofix workflow runs on `autofix/*` branches are ignored to avoid loops

## Modes of Operation

### 1. Local Demo Mode

Use this when you want to verify the project without GitHub.

Recommended `.env` values:

```env
MOCK_GITHUB_MODE=true
PATCH_GENERATION_MODE=heuristic
GITHUB_WEBHOOK_SECRET=testsecret123
GITHUB_TOKEN=
OPENAI_API_KEY=
```

What happens:

- Streamlit triggers a synthetic failed webhook using the demo payload
- the system works against a disposable copy of `demo/buggy_repo`
- a mock PR event is recorded instead of opening a real PR on GitHub

### 2. Live Manual GitHub Mode

Use this when you want to fix a real failed run by selecting it in Streamlit.

Recommended `.env` values:

```env
MOCK_GITHUB_MODE=false
GITHUB_TOKEN=ghp_or_github_pat_here
OPENAI_API_KEY=sk_your_openai_key_here
PATCH_GENERATION_MODE=openai_with_fallback
GITHUB_WEBHOOK_SECRET=testsecret123
```

What happens:

- Streamlit calls `GET /github/failed-runs`
- you select a failed run
- Streamlit calls `POST /runs/manual`
- the service fetches repo metadata and failed run details from GitHub
- the full autonomous flow runs and opens a real PR if safe

This mode does not require `ngrok` because GitHub is not calling your machine directly. The service only needs outbound internet access.

### 3. Live Automatic Webhook Mode

Use this when you want failed runs to be fixed automatically whenever they happen.

Requirements:

- same `.env` as live manual mode
- public HTTPS access to your API
- GitHub webhook configured for `workflow_run` events

If you run this on your laptop, you need:

- Docker running
- your laptop powered on
- internet access
- `ngrok` or another tunnel running

For always-on automation, deploy this project to a server or VM and point GitHub webhooks to that permanent URL.

## Quick Start

### 1. Run tests

```powershell
C:\Users\theep\anaconda3\envs\llm_env\python.exe -m pytest -q
```

### 2. Start the stack

```powershell
docker compose up --build
```

If port `3000` is already in use and you do not need Grafana during testing:

```powershell
docker compose up --build postgres api streamlit prometheus
```

### 3. Open the services

- Streamlit: `http://localhost:8501`
- Health: `http://localhost:8000/healthz`
- Ready: `http://localhost:8000/readyz`
- Prometheus: `http://localhost:9090`
- Grafana: `http://localhost:3000`

## Local Demo Walkthrough

1. Set `.env` for local demo mode
2. Start the stack
3. Open Streamlit
4. Click `Trigger Demo Failure`
5. Inspect the newest run

Success criteria:

- `status = closed`
- `terminal_reason = pr_opened`
- patch diff shows a minimal safe fix
- validation shows lint and tests passed

## Live Manual GitHub Walkthrough

1. Set `.env` for live mode
2. Start the stack
3. Open Streamlit
4. Enter a repo URL or `owner/repo`
5. Click `Load Failed Runs`
6. Select a failed workflow run
7. Click `Attempt Fix`

Success criteria:

- a new run appears in the run index
- the run reaches `closed`
- `terminal_reason = pr_opened`
- a real PR appears in the target GitHub repo

## Automatic GitHub Webhook Walkthrough

1. Expose your API publicly at `https://your-host/webhook/github`
2. Configure the GitHub webhook secret
3. Add the GitHub webhook to the target repo
4. Push a change that causes CI to fail
5. Let GitHub send the `workflow_run` event automatically

Expected result:

- the service receives the failed workflow event
- the run appears in Streamlit without manual intervention
- a PR is opened automatically if the fix is safe

## Environment Variables

Most important settings:

- `MOCK_GITHUB_MODE`
- `GITHUB_TOKEN`
- `GITHUB_WEBHOOK_SECRET`
- `OPENAI_API_KEY`
- `OPENAI_MODEL`
- `PATCH_GENERATION_MODE`
- `CONFIDENCE_THRESHOLD`
- `MAX_RETRIES`
- `ALLOWLISTED_PATHS`
- `BLOCKED_PATH_FRAGMENTS`

See the full template in:

- [.env.example]

## API Surface

- `POST /webhook/github`
  - receive GitHub `workflow_run` webhook events
- `GET /github/failed-runs`
  - list recent failed workflow runs for a repo
- `POST /runs/manual`
  - manually start remediation for a selected failed workflow run
- `GET /runs`
  - list stored autonomous remediation runs
- `GET /runs/{id}`
  - get full details for one run
- `POST /runs/{id}/retry`
  - retry an existing run while retry budget remains
- `GET /metrics`
  - Prometheus metrics
- `GET /healthz`
  - liveness probe
- `GET /readyz`
  - readiness probe

## Metrics

The service exposes:

- `autonomous_ci_auto_fix_success_rate`
- `autonomous_ci_first_patch_pass_rate`
- `autonomous_ci_mean_time_to_recovery_minutes`
- `autonomous_ci_escalation_rate`
- `autonomous_ci_false_positive_pr_rate`
- `autonomous_ci_retry_total`

## How To Understand This Codebase Quickly



## Known Limits

This project is not a universal CI/CD repair bot.

Current limitations:

- focused on Python repositories
- best with common GitHub Actions layouts
- limited V1 failure classes
- does not auto-merge PRs
- does not solve every infrastructure, Docker, database, or flaky-test failure

## Operational Notes

- local demo runs work on disposable copies of the demo repository so the checked-in demo assets remain intentionally broken
- live runs push a unique branch in the form `autofix/<workflow-run-id>-<retry>-<autonomous-run-id>`
- old failed or escalated runs remain in the database as history; they are not automatically rewritten after later fixes


