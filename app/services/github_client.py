from __future__ import annotations

import io
import itertools
import json
import subprocess
import zipfile
import base64
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.core.types import PatchCandidate, PullRequestResult


class GitHubClientProtocol(Protocol):
    def get_repository(self, repo_full_name: str) -> dict[str, Any]: ...

    def list_failed_workflow_runs(self, repo_full_name: str, limit: int = 20) -> list[dict[str, Any]]: ...

    def get_workflow_run(self, repo_full_name: str, workflow_run_id: int | str) -> dict[str, Any]: ...

    def fetch_workflow_logs(self, event: dict[str, Any]) -> str: ...

    def publish_patch_branch(
        self, repo_path: str, branch_name: str, commit_message: str, patch: PatchCandidate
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

    def get_repository(self, repo_full_name: str) -> dict[str, Any]:
        return {
            "full_name": repo_full_name,
            "clone_url": f"https://github.com/{repo_full_name}.git",
            "html_url": f"https://github.com/{repo_full_name}",
            "default_branch": "main",
        }

    def list_failed_workflow_runs(self, repo_full_name: str, limit: int = 20) -> list[dict[str, Any]]:
        return []

    def get_workflow_run(self, repo_full_name: str, workflow_run_id: int | str) -> dict[str, Any]:
        raise ValueError("Mock GitHub client does not expose remote workflow runs.")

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
        self, repo_path: str, branch_name: str, commit_message: str, patch: PatchCandidate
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
        self.settings = settings
        self.http = httpx.Client(
            base_url=settings.github_api_base,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {settings.github_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=30.0,
        )

    def get_repository(self, repo_full_name: str) -> dict[str, Any]:
        response = self.http.get(f"/repos/{repo_full_name}")
        response.raise_for_status()
        payload = response.json()
        return {
            "full_name": payload.get("full_name", repo_full_name),
            "clone_url": payload.get("clone_url"),
            "html_url": payload.get("html_url"),
            "default_branch": payload.get("default_branch"),
        }

    def list_failed_workflow_runs(self, repo_full_name: str, limit: int = 20) -> list[dict[str, Any]]:
        per_page = min(max(limit * 3, limit), 100)
        response = self.http.get(
            f"/repos/{repo_full_name}/actions/runs",
            params={"status": "completed", "per_page": per_page},
        )
        response.raise_for_status()
        payload = response.json()
        failed_runs = []
        for run in payload.get("workflow_runs", []):
            if run.get("conclusion") != "failure":
                continue
            branch_name = (run.get("head_branch") or "").lower()
            if branch_name.startswith("autofix/"):
                continue
            failed_runs.append(self._serialize_workflow_run(repo_full_name, run))
            if len(failed_runs) >= limit:
                break
        return failed_runs

    def get_workflow_run(self, repo_full_name: str, workflow_run_id: int | str) -> dict[str, Any]:
        response = self.http.get(f"/repos/{repo_full_name}/actions/runs/{workflow_run_id}")
        response.raise_for_status()
        return self._serialize_workflow_run(repo_full_name, response.json())

    def fetch_workflow_logs(self, event: dict[str, Any]) -> str:
        repository = event.get("repository", {})
        workflow_run = event.get("workflow_run", {})
        if logs_url := workflow_run.get("logs_url"):
            response = self.http.get(logs_url, follow_redirects=True)
        else:
            response = self.http.get(
                f"/repos/{repository.get('full_name')}/actions/runs/{workflow_run.get('id')}/logs",
                follow_redirects=True,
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
        self, repo_path: str, branch_name: str, commit_message: str, patch: PatchCandidate
    ) -> str:
        repo = Path(repo_path)
        self._run_git(repo, ["config", "user.name", self.settings.git_author_name], clone_url=None)
        self._run_git(repo, ["config", "user.email", self.settings.git_author_email], clone_url=None)
        self._run_git(repo, ["checkout", "-b", branch_name], clone_url=None)
        self._run_git(repo, ["add", *[edit.path for edit in patch.edits]], clone_url=None)
        self._run_git(repo, ["commit", "-m", commit_message], clone_url=None)
        remote_url = self._remote_origin_url(repo)
        self._run_git(repo, ["push", "origin", branch_name], clone_url=remote_url)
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

    def _run_git(self, repo: Path, args: list[str], clone_url: str | None) -> None:
        command = ["git"]
        if header := self._build_http_extra_header(clone_url):
            command.extend(["-c", f"http.extraHeader={header}"])
        command.extend(args)
        completed = subprocess.run(
            command,
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
            timeout=self.settings.git_operation_timeout_seconds,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"git {' '.join(args)} failed with code {completed.returncode}: {completed.stderr}"
            )

    @staticmethod
    def _remote_origin_url(repo: Path) -> str | None:
        completed = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            return None
        return completed.stdout.strip() or None

    def _build_http_extra_header(self, clone_url: str | None) -> str | None:
        if not clone_url:
            return None
        parsed = urlparse(clone_url)
        if parsed.scheme not in {"http", "https"}:
            return None
        credentials = base64.b64encode(f"x-access-token:{self.settings.github_token}".encode("utf-8"))
        return f"AUTHORIZATION: basic {credentials.decode('utf-8')}"

    @staticmethod
    def _serialize_workflow_run(repo_full_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        run_id = payload.get("id")
        return {
            "id": run_id,
            "name": payload.get("name"),
            "status": payload.get("status"),
            "conclusion": payload.get("conclusion"),
            "event": payload.get("event"),
            "head_branch": payload.get("head_branch"),
            "head_sha": payload.get("head_sha"),
            "html_url": payload.get("html_url"),
            "logs_url": payload.get("logs_url")
            or f"https://api.github.com/repos/{repo_full_name}/actions/runs/{run_id}/logs",
            "created_at": payload.get("created_at"),
            "updated_at": payload.get("updated_at"),
        }


def normalize_repo_full_name(repo_reference: str) -> str:
    candidate = str(repo_reference or "").strip()
    if not candidate:
        raise ValueError("A repository URL or owner/name reference is required.")

    if candidate.startswith(("http://", "https://")):
        parsed = urlparse(candidate)
        path = parsed.path.strip("/")
        if path.endswith(".git"):
            path = path[:-4]
        parts = [part for part in path.split("/") if part]
    else:
        normalized = candidate[:-4] if candidate.endswith(".git") else candidate
        parts = [part for part in normalized.strip("/").split("/") if part]

    if len(parts) < 2:
        raise ValueError("Repository reference must look like owner/repo or a GitHub repository URL.")
    return f"{parts[0]}/{parts[1]}"


def build_github_client(settings: Settings) -> GitHubClientProtocol:
    if settings.mock_github_mode:
        return MockGitHubClient()
    return GitHubRestClient(settings)
