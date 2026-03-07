# Runbook

## Startup

1. Start the stack with `docker compose up --build`.
2. Verify `http://localhost:8000/healthz` and `http://localhost:8000/readyz`.
3. Open Grafana at `http://localhost:3000` and Prometheus at `http://localhost:9090`.

## Demo Flow

1. POST [`demo/workflow_run_failed.json`](/d:/Studies/Theepan/Studies/Project/gen ai Project/autonomous agent/demo/workflow_run_failed.json) to `/webhook/github`.
2. Inspect the returned run id.
3. Query `/runs/{id}` to review timeline, patch diff, validation output, and PR metadata.
4. Query `/metrics` to confirm success-rate and MTTR updates.

## Escalation Reasons

- `reproduction_failed`: the runner could not replay the CI failure.
- `unsafe_patch`: patch generation violated allowlist or secret guardrails.
- `low_confidence`: validation passed but the diagnosis confidence remained below threshold.
- `retries_exhausted`: patch validation failed twice and the retry budget hit the hard cap.
- `unsupported_failure`: failure class is outside the V1 support matrix.

## Operator Actions

1. Review the latest entry in `escalations`.
2. Inspect the saved `patch_attempts` and `validation_results`.
3. Retry manually with `POST /runs/{id}/retry` only if the underlying repo state changed.
4. Mark false-positive PRs in `pr_events.bad_pr` to keep the `false_positive_pr_rate` metric accurate.

## Safety Checks

- Auto-edits are constrained to allowlisted paths such as `src/`, `app/`, `tests/`, and `.github/workflows/`.
- Secret-like files (`.env`, `.pem`, `.key`, `terraform.tfvars`, and credential folders) are blocked.
- No force pushes are issued.
- No PR is opened unless validation passes and confidence meets the configured threshold.
