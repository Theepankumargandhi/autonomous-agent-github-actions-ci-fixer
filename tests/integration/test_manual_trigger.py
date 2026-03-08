from __future__ import annotations

import asyncio
from pathlib import Path

import httpx


def test_manual_failed_run_listing_and_trigger(test_app, broken_repo: Path, monkeypatch) -> None:
    github_client = test_app.state.orchestrator.context.github_client
    workspace_service = test_app.state.orchestrator.context.workspace_service

    monkeypatch.setattr(
        github_client,
        "list_failed_workflow_runs",
        lambda repo_full_name, limit=20: [
            {
                "id": 101,
                "name": "CI",
                "status": "completed",
                "conclusion": "failure",
                "event": "push",
                "head_branch": "main",
                "head_sha": "abc123",
                "html_url": "https://github.com/demo/calculator/actions/runs/101",
                "logs_url": "https://api.github.com/repos/demo/calculator/actions/runs/101/logs",
                "created_at": "2026-03-08T00:00:00Z",
                "updated_at": "2026-03-08T00:01:00Z",
            }
        ],
    )
    monkeypatch.setattr(
        github_client,
        "get_repository",
        lambda repo_full_name: {
            "full_name": "demo/calculator",
            "clone_url": "https://github.com/demo/calculator.git",
            "html_url": "https://github.com/demo/calculator",
            "default_branch": "main",
        },
    )
    monkeypatch.setattr(
        github_client,
        "get_workflow_run",
        lambda repo_full_name, workflow_run_id: {
            "id": workflow_run_id,
            "name": "CI",
            "status": "completed",
            "conclusion": "failure",
            "head_branch": "main",
            "head_sha": "abc123",
            "html_url": "https://github.com/demo/calculator/actions/runs/101",
            "logs_url": "https://api.github.com/repos/demo/calculator/actions/runs/101/logs",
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
    )
    monkeypatch.setattr(
        workspace_service,
        "prepare_workspace",
        lambda run_id, retry_count, event: {
            "repo_path": str(broken_repo.resolve()),
            "workspace_root": None,
            "workspace_mode": "cloned",
            "clone_url": "https://github.com/demo/calculator.git",
        },
    )

    async def run_scenario() -> tuple[httpx.Response, httpx.Response, httpx.Response]:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            list_response = await client.get(
                "/github/failed-runs",
                params={"repository": "https://github.com/demo/calculator", "limit": 5},
            )
            trigger_response = await client.post(
                "/runs/manual",
                json={
                    "repository": "https://github.com/demo/calculator",
                    "workflow_run_id": 101,
                },
            )
            run_id = trigger_response.json()["run_id"]
            run_response = await client.get(f"/runs/{run_id}")
            return list_response, trigger_response, run_response

    list_response, trigger_response, run_response = asyncio.run(run_scenario())

    assert list_response.status_code == 200
    assert list_response.json()[0]["id"] == 101

    assert trigger_response.status_code == 200
    assert trigger_response.json()["terminal_reason"] == "pr_opened"

    run_payload = run_response.json()
    assert run_payload["repository_full_name"] == "demo/calculator"
    assert run_payload["terminal_reason"] == "pr_opened"
    assert run_payload["source_event"]["workflow_run"]["id"] == 101
    assert run_payload["patch_attempts"]
    assert "return a + b" in run_payload["patch_attempts"][-1]["patch_diff"]


def test_manual_trigger_rejects_non_failed_runs(test_app, monkeypatch) -> None:
    github_client = test_app.state.orchestrator.context.github_client

    monkeypatch.setattr(
        github_client,
        "get_repository",
        lambda repo_full_name: {
            "full_name": "demo/calculator",
            "clone_url": "https://github.com/demo/calculator.git",
            "html_url": "https://github.com/demo/calculator",
            "default_branch": "main",
        },
    )
    monkeypatch.setattr(
        github_client,
        "get_workflow_run",
        lambda repo_full_name, workflow_run_id: {
            "id": workflow_run_id,
            "name": "CI",
            "status": "completed",
            "conclusion": "success",
            "head_branch": "main",
            "head_sha": "abc123",
        },
    )

    async def run_scenario() -> httpx.Response:
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(
                "/runs/manual",
                json={
                    "repository": "demo/calculator",
                    "workflow_run_id": 404,
                },
            )

    response = asyncio.run(run_scenario())

    assert response.status_code == 409
    assert response.json()["detail"] == "Only failed workflow_run events are processed."
