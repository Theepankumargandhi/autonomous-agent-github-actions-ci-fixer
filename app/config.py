from __future__ import annotations

from functools import lru_cache

from pydantic import BaseSettings, Field, validator


class Settings(BaseSettings):
    app_name: str = "Autonomous CI Failure Fixer"
    app_env: str = "development"
    database_url: str = "sqlite:///./autonomous_ci_fixer.db"
    github_api_base: str = "https://api.github.com"
    github_token: str | None = None
    github_webhook_secret: str | None = None
    confidence_threshold: float = 0.85
    max_retries: int = 2
    runner_image: str = "autonomous-ci-failure-fixer-api:latest"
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

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False
        extra = "ignore"

    @validator("allowlisted_paths", "blocked_path_fragments", pre=True)
    def split_csv_fields(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @validator("default_repro_commands", "default_validation_commands", pre=True)
    def split_command_fields(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(";") if item.strip()]
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
