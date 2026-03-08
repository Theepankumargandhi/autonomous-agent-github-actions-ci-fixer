from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Iterable, Mapping, Sequence


KEY_METRICS = (
    "autonomous_ci_auto_fix_success_rate",
    "autonomous_ci_first_patch_pass_rate",
    "autonomous_ci_mean_time_to_recovery_minutes",
    "autonomous_ci_escalation_rate",
    "autonomous_ci_false_positive_pr_rate",
    "autonomous_ci_retry_total",
)


def parse_prometheus_metrics(
    payload: str, metric_names: Iterable[str] = KEY_METRICS
) -> dict[str, float]:
    names = set(metric_names)
    parsed: dict[str, float] = {}
    for line in payload.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        if len(parts) != 2:
            continue
        metric_name, raw_value = parts
        base_name = metric_name.split("{", maxsplit=1)[0]
        if base_name not in names:
            continue
        try:
            parsed[base_name] = float(raw_value)
        except ValueError:
            continue
    return parsed


def build_run_option_label(run_summary: Mapping[str, Any]) -> str:
    run_id = str(run_summary["id"])
    status = str(run_summary["status"]).upper()
    repo = str(run_summary["repository_full_name"])
    failure_class = run_summary.get("failure_class") or "unknown_failure"
    terminal_reason = run_summary.get("terminal_reason") or "in_progress"
    return f"{status} | {repo} | {failure_class} | {terminal_reason} | {run_id[:8]}"


def build_workflow_run_option_label(workflow_run: Mapping[str, Any]) -> str:
    run_id = str(workflow_run["id"])
    name = workflow_run.get("name") or "workflow"
    conclusion = workflow_run.get("conclusion") or workflow_run.get("status") or "unknown"
    branch = workflow_run.get("head_branch") or "unknown-branch"
    return f"{name} | {conclusion} | {branch} | {run_id}"


def encode_json_body(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def build_github_webhook_headers(
    event_name: str,
    body: bytes,
    secret: str | None,
) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "X-GitHub-Event": event_name,
    }
    if not secret:
        return headers

    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    headers["X-Hub-Signature-256"] = f"sha256={signature}"
    return headers


def latest_item(entries: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    if not entries:
        return None
    return entries[-1]
