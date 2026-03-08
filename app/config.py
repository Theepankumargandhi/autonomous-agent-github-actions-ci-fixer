from __future__ import annotations

import json
from functools import lru_cache

from pydantic import Field

try:
    from pydantic import field_validator
    from pydantic_settings import BaseSettings, SettingsConfigDict

    PYDANTIC_V2 = True
except ImportError:
    from pydantic import BaseSettings, validator

    PYDANTIC_V2 = False


def settings_validator(*fields: str, pre: bool = False):
    if PYDANTIC_V2:
        mode = "before" if pre else "after"
        return field_validator(*fields, mode=mode)
    return validator(*fields, pre=pre)


def _parse_collection_value(value: object) -> object:
    if not isinstance(value, str):
        return value

    stripped = value.strip()
    if not stripped:
        return []

    if stripped.startswith(("[", "{")):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass

    return [item.strip() for item in stripped.split(",") if item.strip()]


def _parse_command_value(value: object) -> object:
    if not isinstance(value, str):
        return value

    stripped = value.strip()
    if not stripped:
        return []

    if stripped.startswith("["):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass

    return [item.strip() for item in stripped.split(";") if item.strip()]


class Settings(BaseSettings):
    app_name: str = "Autonomous CI Failure Fixer"
    app_env: str = "development"
    database_url: str = "sqlite:///./autonomous_ci_fixer.db"
    github_api_base: str = "https://api.github.com"
    github_token: str | None = None
    github_webhook_secret: str | None = None
    openai_api_base: str = "https://api.openai.com/v1"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_timeout_seconds: float = 60.0
    openai_max_output_tokens: int = 4000
    patch_generation_mode: str = "openai_with_fallback"
    confidence_threshold: float = 0.85
    max_retries: int = 2
    runner_image: str = "autonomous-ci-failure-fixer-api:latest"
    runner_workspace_root: str = ".runner_workspaces/repos"
    git_operation_timeout_seconds: int = 300
    git_author_name: str = "Autonomous CI Failure Fixer"
    git_author_email: str = "autofix-bot@example.com"
    allowlisted_paths: list[str] = Field(
        default_factory=lambda: [
            "src/",
            "app/",
            "tests/",
            ".github/workflows/",
            "requirements.txt",
            "pyproject.toml",
            "setup.py",
        ]
    )
    blocked_path_fragments: list[str] = Field(
        default_factory=lambda: [
            ".env",
            ".pem",
            ".key",
            ".p12",
            ".pfx",
            "secrets",
            "credentials",
            "id_rsa",
            "terraform.tfvars",
        ]
    )
    default_repro_commands: list[str] = Field(default_factory=lambda: ["python -m pytest -q"])
    default_validation_commands: list[str] = Field(
        default_factory=lambda: ["internal:lint", "python -m pytest -q"]
    )
    sync_webhook_processing: bool = True
    mock_github_mode: bool = True

    if PYDANTIC_V2:
        model_config = SettingsConfigDict(
            env_file=".env",
            env_file_encoding="utf-8",
            case_sensitive=False,
            extra="ignore",
        )
    else:
        class Config:
            env_file = ".env"
            env_file_encoding = "utf-8"
            case_sensitive = False
            extra = "ignore"

    @settings_validator("allowlisted_paths", "blocked_path_fragments", pre=True)
    def split_csv_fields(cls, value: object) -> object:
        return _parse_collection_value(value)

    @settings_validator("default_repro_commands", "default_validation_commands", pre=True)
    def split_command_fields(cls, value: object) -> object:
        return _parse_command_value(value)

    @settings_validator("patch_generation_mode", pre=True)
    def normalize_patch_generation_mode(cls, value: object) -> str:
        normalized = str(value or "openai_with_fallback").strip().lower()
        allowed = {"heuristic", "openai", "openai_with_fallback"}
        if normalized not in allowed:
            raise ValueError(
                f"Unsupported PATCH_GENERATION_MODE '{normalized}'. Expected one of: {sorted(allowed)}."
            )
        return normalized


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
