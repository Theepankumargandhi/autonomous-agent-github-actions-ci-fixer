from __future__ import annotations

from app.config import Settings
from app.services.ci_context_resolver import CIContextResolver


def test_ci_context_resolver_infers_python_commands(broken_repo) -> None:
    resolver = CIContextResolver(Settings())

    context = resolver.resolve(
        {
            "repository": {"full_name": "demo/calculator", "default_branch": "main"},
            "workflow_run": {"head_branch": "main"},
        },
        str(broken_repo),
    )

    assert context["mode"] == "inferred"
    assert "python -m pytest -q" in context["repro_commands"]
    assert context["validation_commands"][-1] == "python -m pytest -q"
    assert context["base_branch"] == "main"
    assert context["setup_commands"] == []


def test_ci_context_resolver_prefers_explicit_ci_context(broken_repo) -> None:
    resolver = CIContextResolver(Settings())

    context = resolver.resolve(
        {
            "repository": {"full_name": "demo/calculator", "default_branch": "main"},
            "workflow_run": {"head_branch": "main"},
            "ci_context": {
                "setup_commands": ["python -m pip install -r custom.txt"],
                "repro_commands": ["python -m pytest tests/test_subset.py -q"],
                "validation_commands": ["internal:lint", "python -m pytest tests/test_subset.py -q"],
                "env": {"MODE": "ci"},
                "base_branch": "develop",
            },
        },
        str(broken_repo),
    )

    assert context["mode"] == "explicit"
    assert context["setup_commands"] == ["python -m pip install -r custom.txt"]
    assert context["repro_commands"] == ["python -m pytest tests/test_subset.py -q"]
    assert context["validation_commands"] == ["internal:lint", "python -m pytest tests/test_subset.py -q"]
    assert context["env"] == {"MODE": "ci"}
    assert context["base_branch"] == "develop"
