from __future__ import annotations

from app.services.failure_classifier import FailureClassifier


def test_classifier_detects_test_assertion_failure() -> None:
    logs = """
=================================== FAILURES ===================================
___________________________________ test_add ___________________________________

    def test_add():
>       assert add(2, 3) == 5
E       assert -1 == 5
E        +  where -1 = add(2, 3)

tests/test_calculator.py:5: AssertionError
FAILED tests/test_calculator.py::test_add - assert -1 == 5
"""
    analysis = FailureClassifier().classify(logs)
    assert analysis.failure_class == "test_assertion_failure"
    assert analysis.metadata["assertion"] == "add(2, 3) == 5"


def test_classifier_detects_missing_env_var() -> None:
    logs = "RuntimeError: Environment variable API_TOKEN is not set"
    analysis = FailureClassifier().classify(logs)
    assert analysis.failure_class == "missing_env_var"
    assert analysis.metadata["variable"] == "API_TOKEN"
