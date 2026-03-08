from __future__ import annotations

import io
import zipfile

import httpx

from app.config import Settings
from app.services.github_client import GitHubRestClient, normalize_repo_full_name


def test_fetch_workflow_logs_follows_redirect_and_extracts_zip() -> None:
    requests: list[str] = []

    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, "w") as archive:
        archive.writestr("job.txt", "FAILED tests/test_calculator.py::test_add - assert -1 == 5")
    archive_bytes = archive_buffer.getvalue()

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.host == "api.github.com":
            return httpx.Response(
                302,
                headers={
                    "Location": "https://results-receiver.actions.githubusercontent.com/logs/download.zip"
                },
                request=request,
            )
        return httpx.Response(
            200,
            headers={"Content-Type": "application/zip"},
            content=archive_bytes,
            request=request,
        )

    client = GitHubRestClient(Settings(github_token="test-token"))
    client.http.close()
    client.http = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="https://api.github.com",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer test-token",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=30.0,
    )

    logs = client.fetch_workflow_logs(
        {
            "repository": {"full_name": "demo/calculator"},
            "workflow_run": {"id": 123},
        }
    )

    client.http.close()

    assert "FAILED tests/test_calculator.py::test_add" in logs
    assert requests == [
        "https://api.github.com/repos/demo/calculator/actions/runs/123/logs",
        "https://results-receiver.actions.githubusercontent.com/logs/download.zip",
    ]


def test_list_failed_workflow_runs_filters_success_and_autofix() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.github.com/repos/demo/calculator/actions/runs?status=completed&per_page=12"
        return httpx.Response(
            200,
            json={
                "workflow_runs": [
                    {
                        "id": 1,
                        "name": "CI",
                        "status": "completed",
                        "conclusion": "failure",
                        "head_branch": "main",
                        "head_sha": "abc123",
                        "html_url": "https://github.com/demo/calculator/actions/runs/1",
                        "created_at": "2026-03-08T00:00:00Z",
                        "updated_at": "2026-03-08T00:01:00Z",
                    },
                    {
                        "id": 2,
                        "name": "CI",
                        "status": "completed",
                        "conclusion": "success",
                        "head_branch": "main",
                    },
                    {
                        "id": 3,
                        "name": "CI",
                        "status": "completed",
                        "conclusion": "failure",
                        "head_branch": "autofix/101-0",
                    },
                ]
            },
            request=request,
        )

    client = GitHubRestClient(Settings(github_token="test-token"))
    client.http.close()
    client.http = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="https://api.github.com",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer test-token",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=30.0,
    )

    runs = client.list_failed_workflow_runs("demo/calculator", limit=4)

    client.http.close()

    assert runs == [
        {
            "id": 1,
            "name": "CI",
            "status": "completed",
            "conclusion": "failure",
            "event": None,
            "head_branch": "main",
            "head_sha": "abc123",
            "html_url": "https://github.com/demo/calculator/actions/runs/1",
            "logs_url": "https://api.github.com/repos/demo/calculator/actions/runs/1/logs",
            "created_at": "2026-03-08T00:00:00Z",
            "updated_at": "2026-03-08T00:01:00Z",
        }
    ]


def test_normalize_repo_full_name_accepts_url_and_owner_repo() -> None:
    assert normalize_repo_full_name("demo/calculator") == "demo/calculator"
    assert normalize_repo_full_name("https://github.com/demo/calculator") == "demo/calculator"
    assert normalize_repo_full_name("https://github.com/demo/calculator.git") == "demo/calculator"
