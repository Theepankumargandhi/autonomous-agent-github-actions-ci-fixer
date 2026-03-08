# Architecture

```mermaid
flowchart LR
    GH[GitHub workflow_run webhook] --> API[FastAPI webhook endpoint]
    UI[Streamlit ops console] --> API
    API --> WS[repo workspace service]
    API --> LG[LangGraph workflow]
    LG --> I[ingest_agent]
    I --> T[triage_agent]
    T --> D[diagnose_agent]
    D --> R[reproduce_agent]
    R --> P[patch_agent]
    P --> OA[OpenAI Responses API]
    P --> V[validate_agent]
    V --> E[evaluation_agent]
    E -->|confidence ok + validation pass| PR[pr_agent]
    E -->|low confidence / retries exhausted| ESC[escalate_agent]
    PR --> CLOSE[closed]
    ESC --> CLOSE

    T --> PG[(PostgreSQL)]
    D --> PG
    P --> PG
    V --> PG
    PR --> PG
    ESC --> PG

    API --> PROM[/metrics/]
    PROM --> GRAF[Grafana]
    WS --> GIT[(clone checkout push)]
```

## State Machine

- `pending`: webhook accepted and run created.
- `triaged`: logs downloaded and failure class identified.
- `reproduced`: failure replay attempted in the runner.
- `patched`: candidate diff generated under guardrails.
- `validated`: lint and tests executed against the patched workspace.
- `pr_opened`: PR opened through the GitHub client.
- `escalated`: human review required with an explicit reason.
- `closed`: terminal state after PR creation or escalation.

## Persistence Model

- `ci_runs`: workflow run lifecycle, retry budget, source payload, timeline.
- `ci_failures`: classified failure details and diagnosis.
- `patch_attempts`: candidate diffs, edited files, rationale, and safety flags.
- `validation_results`: lint/test outputs and timing.
- `pr_events`: PR metadata and bad PR tracking.
- `escalations`: human-review records with reason and details.

## Live GitHub Flow

1. The webhook arrives with repository metadata and the failing `head_sha`.
1a. Operators can alternatively select a repository and failed workflow run through the manual lookup API or Streamlit console, which synthesizes the same `workflow_run` event shape used by webhook ingestion.
2. The ingest step prepares a disposable workspace by cloning the repository and checking out the failing commit.
3. The CI context resolver infers setup, repro, and validation commands from `requirements.txt`, `pyproject.toml`, `setup.py`, `pytest`, `ruff`, and `flake8` hints when explicit commands are not provided.
4. The patch agent sends a minimal editable-file context package to the OpenAI Responses API and requires a JSON-schema-constrained patch response when LLM mode is enabled.
5. The service reconstructs the unified diff locally, reapplies allowlist and secret-path guardrails, and rejects empty or oversized patches.
6. The patch candidate is applied to the cloned workspace before branch creation.
7. The GitHub client configures a bot identity, pushes a guarded `autofix/...` branch, and opens a PR against the inferred base branch.
