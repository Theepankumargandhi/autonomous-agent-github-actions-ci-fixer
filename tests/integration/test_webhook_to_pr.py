from __future__ import annotations

import asyncio
from pathlib import Path

import httpx


def build_failure_payload(repo_path: Path) -> dict:
    return {
        "action": "completed",
        "repository": {
            "full_name": "demo/calculator",
            "local_path": str(repo_path),
        },
        "workflow_run": {
            "id": 101,
            "name": "CI",
            "conclusion": "failure",
            "head_branch": "main",
            "head_sha": "abc123",
            "mock_logs": """
=================================== FAILURES ===================================
___________________________________ test_add ___________________________________

    def test_add():
>       assert add(2, 3) == 5
E       assert -1 == 5
E        +  where -1 = add(2, 3)

tests/test_calculator.py:5: AssertionError
FAILED tests/test_calculator.py::test_add - assert -1 == 5
""",
        },
        "ci_context": {
            "repro_commands": ["python -m pytest -q"],
            "validation_commands": ["internal:lint", "python -m pytest -q"],
            "base_branch": "main",
        },
    }


def test_failed_workflow_event_can_reach_mock_pr(test_app, broken_repo: Path) -> None:
    async def run_scenario() -> tuple[httpx.Response, httpx.Response, httpx.Response]:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            webhook = await client.post(
                "/webhook/github",
                headers={"X-GitHub-Event": "workflow_run"},
                json=build_failure_payload(broken_repo),
            )
            run_id = webhook.json()["run_id"]
            run_response = await client.get(f"/runs/{run_id}")
            metrics_response = await client.get("/metrics")
            return webhook, run_response, metrics_response

    response, run_response, metrics_response = asyncio.run(run_scenario())

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "closed"
    assert payload["terminal_reason"] == "pr_opened"

    run_payload = run_response.json()
    assert run_response.status_code == 200
    assert run_payload["terminal_reason"] == "pr_opened"
    assert run_payload["patch_attempts"]
    assert "return a + b" in run_payload["patch_attempts"][0]["patch_diff"]
    assert run_payload["validation_results"][0]["lint_passed"] is True
    assert run_payload["validation_results"][0]["tests_passed"] is True
    assert run_payload["pr_events"][0]["pr_url"].endswith("/pull/1")
    assert [event["status"] for event in run_payload["timeline"]][-1] == "closed"
    assert metrics_response.status_code == 200
    assert "autonomous_ci_auto_fix_success_rate" in metrics_response.text
