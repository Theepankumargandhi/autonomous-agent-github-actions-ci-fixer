# Architecture

```mermaid
flowchart LR
    GH[GitHub workflow_run webhook] --> API[FastAPI webhook endpoint]
    API --> LG[LangGraph workflow]
    LG --> I[ingest_agent]
    I --> T[triage_agent]
    T --> D[diagnose_agent]
    D --> R[reproduce_agent]
    R --> P[patch_agent]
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
