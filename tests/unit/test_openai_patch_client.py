from __future__ import annotations

import json
from pathlib import Path

import httpx

from app.config import Settings
from app.core.types import DiagnosisResult, FailureAnalysis
from app.services.openai_patch_client import OpenAIPatchClient


def test_openai_patch_client_requests_structured_patch(temp_workspace: Path) -> None:
    repo = temp_workspace / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "src" / "calculator.py").write_text(
        "def add(a, b):\n    return a - b\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_calculator.py").write_text(
        "from src.calculator import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )

    captured_request: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_request["url"] = str(request.url)
        captured_request["authorization"] = request.headers["Authorization"]
        payload = json.loads(request.content.decode("utf-8"))
        captured_request["payload"] = payload
        return httpx.Response(
            status_code=200,
            json={
                "output": [
                    {
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(
                                    {
                                        "rationale": "The return operator is incorrect.",
                                        "confidence": 0.95,
                                        "edits": [
                                            {
                                                "path": "src/calculator.py",
                                                "new_content": "def add(a, b):\n    return a + b\n",
                                            }
                                        ],
                                    }
                                ),
                            }
                        ]
                    }
                ]
            },
        )

    settings = Settings(
        openai_api_key="test-key",
        openai_model="gpt-4o-mini",
        patch_generation_mode="openai",
    )
    http_client = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url=settings.openai_api_base.rstrip("/"),
    )
    client = OpenAIPatchClient(settings, http_client=http_client)

    patch = client.generate_patch(
        str(repo),
        FailureAnalysis(
            failure_class="test_assertion_failure",
            summary="Deterministic assertion failure detected.",
            confidence=0.84,
            metadata={
                "assertion": "add(2, 3) == 5",
                "test_file": "tests/test_calculator.py",
            },
        ),
        DiagnosisResult(
            summary="The implementation likely uses the wrong arithmetic operator for the failing function.",
            confidence=0.93,
            metadata={
                "function_name": "add",
                "suspect_file": "src/calculator.py",
                "suspect_line": 2,
                "test_file": "tests/test_calculator.py",
            },
        ),
        logs="FAILED tests/test_calculator.py::test_add - assert -1 == 5",
    )

    payload = captured_request["payload"]
    assert captured_request["url"].endswith("/responses")
    assert captured_request["authorization"] == "Bearer test-key"
    assert payload["model"] == "gpt-4o-mini"
    assert payload["text"]["format"]["schema"]["properties"]["edits"]["items"]["properties"]["path"][
        "enum"
    ] == ["src/calculator.py"]
    assert patch.model_name == "gpt-4o-mini"
    assert patch.metadata["provider"] == "openai"
    assert patch.metadata["editable_paths"] == ["src/calculator.py"]
    assert patch.metadata["context_paths"] == ["tests/test_calculator.py"]
    assert patch.edits[0].path == "src/calculator.py"
    assert "return a + b" in patch.edits[0].new_content
