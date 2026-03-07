from __future__ import annotations

import io
import itertools
import json
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.config import Settings
from app.core.types import PullRequestResult


class GitHubClientProtocol(Protocol):
    def fetch_workflow_logs(self, event: dict[str, Any]) -> str: ...

    def publish_patch_branch(
        self, repo_path: str, branch_name: str, commit_message: str, edited_paths: list[str]
    ) -> str: ...

    def create_pull_request(
        self,
        repo_full_name: str,
        title: str,
        body: str,
        head: str,
        base: str,
    ) -> PullRequestResult: ...


class MockGitHubClient:
    def __init__(self) -> None:
        self._pr_counter = itertools.count(1)

    def fetch_workflow_logs(self, event: dict[str, Any]) -> str:
        workflow_run = event.get("workflow_run", {})
        if workflow_run.get("mock_logs"):
            return workflow_run["mock_logs"]
        if event.get("mock_logs"):
            return event["mock_logs"]
        if workflow_run.get("logs_path"):
            return Path(workflow_run["logs_path"]).read_text(encoding="utf-8")
        raise ValueError("Mock GitHub client expected inline logs or a logs_path.")

    def publish_patch_branch(
        self, repo_path: str, branch_name: str, commit_message: str, edited_paths: list[str]
    ) -> str:
        return branch_name

    def create_pull_request(
        self,
        repo_full_name: str,
        title: str,
        body: str,
        head: str,
        base: str,
    ) -> PullRequestResult:
        pr_number = next(self._pr_counter)
        return PullRequestResult(
            branch_name=head,
            pr_number=pr_number,
            pr_url=f"https://github.com/{repo_full_name}/pull/{pr_number}",
            status="opened",
            payload={"mode": "mock", "title": title, "body": body, "base": base},
        )


class GitHubRestClient:
    def __init__(self, settings: Settings):
        if not settings.github_token:
            raise ValueError("A GitHub token is required when mock mode is disabled.")
        self.http = httpx.Client(
            base_url=settings.github_api_base,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {settings.github_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=30.0,
        )

    def fetch_workflow_logs(self, event: dict[str, Any]) -> str:
        repository = event.get("repository", {})
        workflow_run = event.get("workflow_run", {})
        if logs_url := workflow_run.get("logs_url"):
            response = self.http.get(logs_url)
        else:
            response = self.http.get(
                f"/repos/{repository.get('full_name')}/actions/runs/{workflow_run.get('id')}/logs"
            )
        response.raise_for_status()

        content_type = response.headers.get("content-type", "")
        if "application/zip" in content_type or response.content[:2] == b"PK":
            archive = zipfile.ZipFile(io.BytesIO(response.content))
            files = []
            for member in archive.namelist():
                files.append(archive.read(member).decode("utf-8", errors="replace"))
            return "\n".join(files)
        return response.text

    def publish_patch_branch(
        self, repo_path: str, branch_name: str, commit_message: str, edited_paths: list[str]
    ) -> str:
        repo = Path(repo_path)
        self._run_git(repo, ["checkout", "-b", branch_name])
        self._run_git(repo, ["add", *edited_paths])
        self._run_git(repo, ["commit", "-m", commit_message])
        self._run_git(repo, ["push", "origin", branch_name])
        return branch_name

    def create_pull_request(
        self,
        repo_full_name: str,
        title: str,
        body: str,
        head: str,
        base: str,
    ) -> PullRequestResult:
        response = self.http.post(
            f"/repos/{repo_full_name}/pulls",
            json={"title": title, "body": body, "head": head, "base": base},
        )
        response.raise_for_status()
        payload = response.json()
        return PullRequestResult(
            branch_name=head,
            pr_number=payload.get("number"),
            pr_url=payload.get("html_url"),
            status=payload.get("state", "opened"),
            payload=json.loads(json.dumps(payload)),
        )

    @staticmethod
    def _run_git(repo: Path, args: list[str]) -> None:
        completed = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"git {' '.join(args)} failed with code {completed.returncode}: {completed.stderr}"
            )


def build_github_client(settings: Settings) -> GitHubClientProtocol:
    if settings.mock_github_mode:
        return MockGitHubClient()
    return GitHubRestClient(settings)
