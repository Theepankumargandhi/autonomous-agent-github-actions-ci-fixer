from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from app.dashboard.utils import build_github_webhook_headers, encode_json_body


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


def build_remote_failure_payload() -> dict:
    return {
        "action": "completed",
        "repository": {
            "full_name": "demo/calculator",
            "clone_url": "https://github.com/demo/calculator.git",
            "default_branch": "main",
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
    }


def build_ignored_success_payload() -> dict:
    return {
        "action": "completed",
        "repository": {
            "full_name": "demo/calculator",
            "local_path": "ignored",
        },
        "workflow_run": {
            "id": 404,
            "name": "CI",
            "conclusion": "success",
            "head_branch": "main",
            "head_sha": "def456",
        },
    }


def build_ignored_autofix_payload() -> dict:
    payload = build_ignored_success_payload()
    payload["workflow_run"]["conclusion"] = "failure"
    payload["workflow_run"]["head_branch"] = "autofix/123-0"
    return payload


def test_failed_workflow_event_can_reach_mock_pr(test_app, broken_repo: Path) -> None:
    async def run_scenario() -> tuple[httpx.Response, httpx.Response, httpx.Response, httpx.Response]:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            webhook = await client.post(
                "/webhook/github",
                headers={"X-GitHub-Event": "workflow_run"},
                json=build_failure_payload(broken_repo),
            )
            run_id = webhook.json()["run_id"]
            runs_response = await client.get("/runs?limit=5")
            run_response = await client.get(f"/runs/{run_id}")
            metrics_response = await client.get("/metrics")
            return webhook, runs_response, run_response, metrics_response

    response, runs_response, run_response, metrics_response = asyncio.run(run_scenario())

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "closed"
    assert payload["terminal_reason"] == "pr_opened"

    runs_payload = runs_response.json()
    run_payload = run_response.json()
    latest_patch = run_payload["patch_attempts"][-1]
    latest_validation = run_payload["validation_results"][-1]

    assert runs_response.status_code == 200
    assert runs_payload
    assert runs_payload[0]["id"] == payload["run_id"]
    assert runs_payload[0]["terminal_reason"] == "pr_opened"
    assert run_response.status_code == 200
    assert run_payload["terminal_reason"] == "pr_opened"
    assert run_payload["patch_attempts"]
    assert "return a + b" in latest_patch["patch_diff"]
    assert latest_validation["lint_passed"] is True
    assert latest_validation["tests_passed"] is True
    assert run_payload["pr_events"][0]["pr_url"].endswith("/pull/1")
    assert [event["status"] for event in run_payload["timeline"]][-1] == "closed"
    assert metrics_response.status_code == 200
    assert "autonomous_ci_auto_fix_success_rate" in metrics_response.text


def test_failed_workflow_event_can_clone_remote_repo(test_app, broken_repo: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        test_app.state.orchestrator.context.workspace_service,
        "prepare_workspace",
        lambda run_id, retry_count, event: {
            "repo_path": str(broken_repo.resolve()),
            "workspace_root": None,
            "workspace_mode": "cloned",
            "clone_url": event["repository"]["clone_url"],
        },
    )

    async def run_scenario() -> tuple[httpx.Response, httpx.Response]:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            webhook = await client.post(
                "/webhook/github",
                headers={"X-GitHub-Event": "workflow_run"},
                json=build_remote_failure_payload(),
            )
            run_id = webhook.json()["run_id"]
            run_response = await client.get(f"/runs/{run_id}")
            return webhook, run_response

    response, run_response = asyncio.run(run_scenario())

    assert response.status_code == 200
    payload = response.json()
    assert payload["terminal_reason"] == "pr_opened"

    run_payload = run_response.json()
    assert run_payload["terminal_reason"] == "pr_opened"
    assert run_payload["patch_attempts"]
    assert "return a + b" in run_payload["patch_attempts"][-1]["patch_diff"]
    assert any(
        item["message"] == "Repository workspace prepared."
        and item["metadata"].get("workspace_mode") == "cloned"
        for item in run_payload["timeline"]
    )


def test_non_failed_or_autofix_workflow_events_are_ignored(test_app) -> None:
    async def run_scenario() -> tuple[httpx.Response, httpx.Response, httpx.Response]:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            before = await client.get("/runs?limit=20")
            success_event = await client.post(
                "/webhook/github",
                headers={"X-GitHub-Event": "workflow_run"},
                json=build_ignored_success_payload(),
            )
            autofix_event = await client.post(
                "/webhook/github",
                headers={"X-GitHub-Event": "workflow_run"},
                json=build_ignored_autofix_payload(),
            )
            after = await client.get("/runs?limit=20")
            return before, success_event, autofix_event, after

    before, success_event, autofix_event, after = asyncio.run(run_scenario())

    assert success_event.status_code == 202
    assert success_event.json() == {
        "accepted": False,
        "run_id": None,
        "status": "ignored",
        "terminal_reason": None,
        "ignored_reason": "Only failed workflow_run events are processed.",
    }
    assert autofix_event.status_code == 202
    assert autofix_event.json() == {
        "accepted": False,
        "run_id": None,
        "status": "ignored",
        "terminal_reason": None,
        "ignored_reason": "Autofix branch workflow runs are ignored.",
    }
    assert after.json() == before.json()


def test_signed_webhook_request_is_accepted(signed_test_app, broken_repo: Path) -> None:
    payload = build_failure_payload(broken_repo)
    body = encode_json_body(payload)
    headers = build_github_webhook_headers("workflow_run", body, "testsecret123")

    async def run_scenario() -> httpx.Response:
        transport = httpx.ASGITransport(app=signed_test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(
                "/webhook/github",
                headers=headers,
                content=body,
            )

    response = asyncio.run(run_scenario())

    assert response.status_code == 200
    assert response.json()["terminal_reason"] == "pr_opened"
