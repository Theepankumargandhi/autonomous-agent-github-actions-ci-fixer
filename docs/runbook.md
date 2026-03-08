# Runbook

## Startup

1. Start the stack with `docker compose up --build`.
2. Verify `http://localhost:8000/healthz` and `http://localhost:8000/readyz`.
3. Open the Streamlit console at `http://localhost:8501`.
4. Open Grafana at `http://localhost:3000` and Prometheus at `http://localhost:9090`.

## Live GitHub Setup

1. Create `.env` from `.env.example`.
2. Set `MOCK_GITHUB_MODE=false`.
3. Set `GITHUB_TOKEN` with Actions read, Contents write, Pull requests write, and Metadata read access.
4. Set `GITHUB_WEBHOOK_SECRET`.
5. Set `OPENAI_API_KEY` and choose `PATCH_GENERATION_MODE=openai` or `openai_with_fallback`.
6. Expose `POST /webhook/github` on a public HTTPS URL.
7. Register a repository webhook for the `Workflow runs` event.

## Demo Flow

1. Trigger the demo failure from the Streamlit sidebar or POST [`demo/workflow_run_failed.json`](/d:/Studies/Theepan/Studies/Project/gen ai Project/autonomous agent/demo/workflow_run_failed.json) to `/webhook/github`.
2. Inspect the returned run id.
3. Use the run index in the Streamlit console or query `/runs/{id}` to review timeline, patch diff, validation output, and PR metadata.
4. Query `/runs` to list recent workflow remediation attempts.
5. Query `/metrics` to confirm success-rate and MTTR updates.

## Live GitHub Flow

1. Push code to a configured GitHub repository with Actions enabled.
2. Allow the `workflow_run` to fail naturally.
3. Confirm the webhook reaches `/webhook/github`.
4. Inspect the Streamlit run index or `GET /runs` for the new run.
5. Verify the timeline shows workspace preparation, diagnosis, reproduction, LLM patch generation, validation, and PR creation.
6. Review the opened PR before merge; this system does not auto-merge.

## Manual Trigger Flow

1. Open the Streamlit console.
2. Enter a GitHub repo URL or `owner/repo` reference in the sidebar.
3. Click `Load Failed Runs`.
4. Select one of the returned failed workflow runs.
5. Click `Attempt Fix`.
6. Review the newly created remediation run in the dashboard and inspect the PR before merge.

## Event Filtering

- Only `workflow_run` events with `action=completed` and `conclusion=failure` are ingested.
- `autofix/*` branch workflow runs are ignored to prevent remediation loops and dashboard noise.

## Escalation Reasons

- `reproduction_failed`: the runner could not replay the CI failure.
- `workspace_checkout_failed`: the repository could not be cloned or checked out at the failing commit.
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

- OpenAI patch generation is constrained to a JSON schema that only permits edits on the diagnosed editable file set.
- Auto-edits are constrained to allowlisted paths such as `src/`, `app/`, `tests/`, and `.github/workflows/`.
- Secret-like files (`.env`, `.pem`, `.key`, `terraform.tfvars`, and credential folders) are blocked.
- No force pushes are issued.
- No PR is opened unless validation passes and confidence meets the configured threshold.
