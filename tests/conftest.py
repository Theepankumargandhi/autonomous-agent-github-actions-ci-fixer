from __future__ import annotations

import importlib
import shutil
from pathlib import Path
from uuid import uuid4

import pytest


def create_buggy_repo(root: Path) -> Path:
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "src" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "calculator.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a - b\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_calculator.py").write_text(
        "from src.calculator import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    return root


@pytest.fixture(autouse=True)
def isolate_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("PATCH_GENERATION_MODE", raising=False)


@pytest.fixture
def temp_workspace() -> Path:
    runtime_root = Path("tests_runtime")
    runtime_root.mkdir(parents=True, exist_ok=True)
    path = runtime_root / f"autonomous-ci-{uuid4().hex}"
    path.mkdir(parents=True, exist_ok=False)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def broken_repo(temp_workspace: Path) -> Path:
    return create_buggy_repo(temp_workspace / "buggy_repo")


@pytest.fixture
def test_app(temp_workspace: Path, monkeypatch: pytest.MonkeyPatch):
    return _build_test_app(temp_workspace, monkeypatch, webhook_secret="")


@pytest.fixture
def signed_test_app(temp_workspace: Path, monkeypatch: pytest.MonkeyPatch):
    return _build_test_app(temp_workspace, monkeypatch, webhook_secret="testsecret123")


def _build_test_app(temp_workspace: Path, monkeypatch: pytest.MonkeyPatch, webhook_secret: str):
    db_path = temp_workspace / "autonomous_ci_fixer_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("MOCK_GITHUB_MODE", "true")
    monkeypatch.setenv("AUTONOMOUS_CI_LOCAL_RUNNER", "true")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", webhook_secret)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    import app.config as config_module
    import app.db.models as models_module
    import app.db.session as session_module
    import app.main as main_module

    config_module.get_settings.cache_clear()
    session_module.configure_session(f"sqlite:///{db_path.as_posix()}")
    models_module.Base.metadata.create_all(bind=session_module.engine)
    main_module = importlib.reload(main_module)
    return main_module.create_app()
