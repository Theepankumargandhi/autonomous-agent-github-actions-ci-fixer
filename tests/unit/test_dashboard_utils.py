from __future__ import annotations

from app.dashboard.utils import (
    build_github_webhook_headers,
    build_run_option_label,
    build_workflow_run_option_label,
    encode_json_body,
    latest_item,
    parse_prometheus_metrics,
)


def test_parse_prometheus_metrics_extracts_requested_values() -> None:
    payload = """
# HELP autonomous_ci_auto_fix_success_rate Ratio of successful automatic fixes.
# TYPE autonomous_ci_auto_fix_success_rate gauge
autonomous_ci_auto_fix_success_rate 0.75
autonomous_ci_retry_total 4
process_cpu_seconds_total 1.25
"""

    parsed = parse_prometheus_metrics(payload)

    assert parsed["autonomous_ci_auto_fix_success_rate"] == 0.75
    assert parsed["autonomous_ci_retry_total"] == 4.0
    assert "process_cpu_seconds_total" not in parsed


def test_build_run_option_label_includes_terminal_context() -> None:
    label = build_run_option_label(
        {
            "id": "12345678-1234-1234-1234-123456789abc",
            "status": "closed",
            "repository_full_name": "demo/calculator",
            "failure_class": "test_assertion_failure",
            "terminal_reason": "pr_opened",
        }
    )

    assert "CLOSED" in label
    assert "demo/calculator" in label
    assert "test_assertion_failure" in label
    assert "pr_opened" in label
    assert "12345678" in label


def test_latest_item_returns_last_entry() -> None:
    assert latest_item([]) is None
    assert latest_item([{"id": 1}, {"id": 2}]) == {"id": 2}


def test_build_workflow_run_option_label_includes_branch_and_conclusion() -> None:
    label = build_workflow_run_option_label(
        {
            "id": 22810391966,
            "name": "CI",
            "conclusion": "failure",
            "head_branch": "main",
        }
    )

    assert "CI" in label
    assert "failure" in label
    assert "main" in label
    assert "22810391966" in label


def test_build_github_webhook_headers_adds_signature_when_secret_is_present() -> None:
    body = encode_json_body({"action": "completed", "workflow_run": {"id": 101}})
    headers = build_github_webhook_headers(
        "workflow_run",
        body,
        "testsecret123",
    )

    assert headers["Content-Type"] == "application/json"
    assert headers["X-GitHub-Event"] == "workflow_run"
    assert headers["X-Hub-Signature-256"].startswith("sha256=")
