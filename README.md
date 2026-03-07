# Autonomous CI Failure Fixer

Production-style autonomous remediation service for failed GitHub Actions runs. It ingests `workflow_run` failure webhooks, classifies the failure, reproduces it, generates a minimal guarded patch, validates the patch, opens a PR when safe, and escalates to a human when confidence is too low or retries are exhausted.

## Stack

- Python 3.11
- LangGraph
- FastAPI
- PostgreSQL
- Docker Compose
- GitHub REST API
- pytest
- Prometheus
- Grafana

## Features

- Explicit LangGraph state transitions: `pending -> triaged -> reproduced -> patched -> validated -> pr_opened|escalated -> closed`
- V1 failure classes:
  - missing dependency/import error
  - syntax error
  - lint failure
  - deterministic test assertion failure
  - missing CI environment variable
- Strict patch guardrails:
  - allowlisted edit paths only
  - secret and credential files blocked
  - minimal diff limit
  - no force push
- PostgreSQL persistence for runs, failures, patches, validation, PRs, and escalations
- Prometheus metrics for success rate, retry count, MTTR, escalation rate, and bad PR rate

## Architecture

```mermaid
flowchart LR
    GH[GitHub workflow_run failed webhook] --> API[FastAPI]
    API --> LG[LangGraph Workflow]
    LG --> I[ingest_agent]
    I --> T[triage_agent]
    T --> D[diagnose_agent]
    D --> R[reproduce_agent]
    R --> P[patch_agent]
    P --> V[validate_agent]
    V --> E[evaluation_agent]
    E -->|pass + confidence| PR[pr_agent]
    E -->|low confidence / retries exhausted| ESC[escalate_agent]
    PR --> CLOSE[closed]
    ESC --> CLOSE
    API --> PG[(PostgreSQL)]
    API --> MET[/metrics/]
    MET --> GRAF[Grafana]
```

More detail: [docs/architecture.md](/d:/Studies/Theepan/Studies/Project/gen ai Project/autonomous agent/docs/architecture.md)

## Repository Layout

```text
app/
  agents/
  api/
  core/
  db/
  graph/
  metrics/
  services/
demo/
  buggy_repo/
docs/
  architecture.md
  runbook.md
tests/
  unit/
  integration/
```

## Quick Start

### 1. Start the stack

```powershell
docker compose up --build
```

### 2. Send the demo failed workflow event

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri http://localhost:8000/webhook/github `
  -Headers @{ "X-GitHub-Event" = "workflow_run" } `
  -ContentType "application/json" `
  -InFile demo/workflow_run_failed.json
```

### 3. Inspect the run

```powershell
Invoke-RestMethod http://localhost:8000/runs/<RUN_ID>
```

### 4. Inspect metrics

```powershell
Invoke-WebRequest http://localhost:8000/metrics
```

## Local Development

Use the existing Python 3.11 environment or any Python 3.11 virtualenv.

```powershell
C:\Users\theep\anaconda3\envs\llm_env\python.exe -m pytest -q
```

If you run the API directly on the host and want host-side validation instead of Docker-first execution:

```powershell
$env:AUTONOMOUS_CI_LOCAL_RUNNER="true"
C:\Users\theep\anaconda3\envs\llm_env\python.exe -m uvicorn app.main:app --reload
```

## API Surface

- `POST /webhook/github`: ingest failed `workflow_run` events.
- `POST /runs/{id}/retry`: manually retry a run while retry budget remains.
- `GET /runs/{id}`: fetch status, timeline, failures, patches, validation, PRs, and escalations.
- `GET /metrics`: Prometheus metrics.
- `GET /healthz`: liveness probe.
- `GET /readyz`: readiness probe.

## Metrics

- `autonomous_ci_auto_fix_success_rate`
- `autonomous_ci_first_patch_pass_rate`
- `autonomous_ci_mean_time_to_recovery_minutes`
- `autonomous_ci_escalation_rate`
- `autonomous_ci_false_positive_pr_rate`
- `autonomous_ci_retry_total`

## Demo Outcome

The included demo repo intentionally fails because `src/calculator.py` subtracts instead of adds. The agent:

1. triages the failure as a deterministic assertion failure
2. reproduces the failing pytest run
3. proposes a one-line guarded patch
4. reruns lint and tests on the patched workspace
5. opens a mock PR and persists the full timeline

## Notes

- The GitHub client defaults to mock mode for the demo and tests. Set `MOCK_GITHUB_MODE=false` and provide `GITHUB_TOKEN` to target the GitHub REST API.
- The runner prefers Docker isolation. If Docker is unavailable where the API executes, it falls back to local execution and records the runner mode in the run timeline.
- Migrations are available in `migrations/`; the app also creates the schema automatically on startup for local development.

## Runbook

Operational guidance: [docs/runbook.md](/d:/Studies/Theepan/Studies/Project/gen ai Project/autonomous agent/docs/runbook.md)
