from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api import create_app


class StubManager:
    def __init__(self, artifact: Path) -> None:
        self.artifact = artifact
        self.cancelled: list[str] = []
        self.submitted: list[object] = []

    def submit(self, request: object, idempotency_key: str | None) -> str:
        assert idempotency_key == "intent-1"
        self.submitted.append(request)
        return "run-1"

    def get_run(self, run_id: str) -> dict[str, object]:
        if run_id != "run-1":
            raise KeyError(run_id)
        return {
            "id": run_id,
            "status": "completed",
            "verdict": "no_failure_found_in_tested_cases",
            "events": [{"sequence": 1, "state": "completed", "message": "Done"}],
        }

    def cancel(self, run_id: str) -> None:
        if run_id != "run-1":
            raise KeyError(run_id)
        self.cancelled.append(run_id)

    def examples(self) -> list[dict[str, object]]:
        return [{"id": "case-005", "dataWidth": 8, "depth": 3}]

    def list_artifacts(self, run_id: str) -> list[dict[str, object]]:
        return [{"name": self.artifact.name, "size": self.artifact.stat().st_size}]

    def artifact_path(self, run_id: str, name: str) -> Path:
        if run_id != "run-1" or name != self.artifact.name:
            raise KeyError(name)
        return self.artifact

    def health(self) -> dict[str, object]:
        return {
            "status": "ok",
            "repairReady": True,
            "provider": {
                "name": "Nebius Token Factory",
                "configured": True,
                "modelId": "nvidia/example-nemotron",
            },
            "worker": {"uploadsReady": False, "maxPendingRuns": 4},
        }


def test_run_api_contract_and_security_headers(tmp_path: Path) -> None:
    artifact = tmp_path / "report.json"
    artifact.write_text("{}", encoding="utf-8")
    client = TestClient(create_app(StubManager(artifact)))

    response = client.post(
        "/api/runs",
        headers={"Idempotency-Key": "intent-1"},
        json={"exampleId": "case-005", "dataWidth": 8, "depth": 3},
    )

    assert response.status_code == 202
    assert response.json() == {"id": "run-1", "status": "queued"}
    assert response.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/runs/run-1").json()["verdict"] == "no_failure_found_in_tested_cases"
    assert client.get("/api/examples").json()[0]["id"] == "case-005"


@pytest.mark.parametrize("path", ["/", "/styles.css", "/app.js", "/trace.js"])
def test_workbench_assets_revalidate_across_deployments(tmp_path: Path, path: str) -> None:
    client = TestClient(create_app(StubManager(tmp_path)))
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"


def test_capture_endpoint_returns_paired_signals_without_a_simulation(tmp_path: Path) -> None:
    manager = StubManager(tmp_path)
    response = TestClient(create_app(manager)).get("/api/captures/rasterion")
    data = response.json()
    assert data["cycles"] == 38 and data["seed"] == 42
    assert data["clean"]["controller_address"][6] == 50
    assert data["fault"]["controller_address"][6] == 51
    assert data["fault"]["fifo_write_data"][10] == 0xA003A002
    assert all(len(series) == 38 for mode in ("clean", "fault") for series in data[mode].values())
    assert manager.submitted == []
    assert len(response.content) < 8192


def test_health_reports_provider_readiness_without_exposing_the_key(tmp_path: Path) -> None:
    artifact = tmp_path / "report.json"
    artifact.write_text("{}", encoding="utf-8")
    client = TestClient(create_app(StubManager(artifact)))

    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "repairReady": True,
        "provider": {
            "name": "Nebius Token Factory",
            "configured": True,
            "modelId": "nvidia/example-nemotron",
        },
        "worker": {"uploadsReady": False, "maxPendingRuns": 4},
    }
    assert "secret-value" not in response.text


def test_create_run_requires_exactly_one_source(tmp_path: Path) -> None:
    artifact = tmp_path / "report.json"
    artifact.write_text("{}", encoding="utf-8")
    client = TestClient(create_app(StubManager(artifact)))

    response = client.post(
        "/api/runs",
        headers={"Idempotency-Key": "intent-1"},
        json={"exampleId": "case-005", "source": "module fifo; endmodule", "dataWidth": 8, "depth": 3},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("payload", [{"exampleId": ""}, {"source": ""}])
def test_create_run_rejects_empty_source_selectors(tmp_path: Path, payload: dict[str, str]) -> None:
    artifact = tmp_path / "report.json"
    artifact.write_text("{}", encoding="utf-8")
    client = TestClient(create_app(StubManager(artifact)))

    response = client.post(
        "/api/runs",
        headers={"Idempotency-Key": "intent-1"},
        json=payload,
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_run_api_accepts_round_robin_arbiter_parameters(tmp_path: Path) -> None:
    artifact = tmp_path / "report.json"
    artifact.write_text("{}", encoding="utf-8")
    manager = StubManager(artifact)
    client = TestClient(create_app(manager))

    response = client.post(
        "/api/runs",
        headers={"Idempotency-Key": "intent-1"},
        json={"exampleId": "arbiter-case-003", "contractId": "arbiter", "requesters": 3},
    )

    assert response.status_code == 202
    request = manager.submitted[0]
    assert request.contract_id == "arbiter"
    assert request.requesters == 3


def test_cancel_and_artifact_download(tmp_path: Path) -> None:
    artifact = tmp_path / "report.json"
    artifact.write_text('{"status":"completed"}', encoding="utf-8")
    manager = StubManager(artifact)
    client = TestClient(create_app(manager))

    assert client.post("/api/runs/run-1/cancel").status_code == 202
    assert manager.cancelled == ["run-1"]
    assert client.get("/api/runs/run-1/artifacts").json()[0]["name"] == "report.json"
    assert client.get("/api/runs/run-1/artifacts/report.json").text == '{"status":"completed"}'


def test_terminal_run_events_are_streamed_as_sse(tmp_path: Path) -> None:
    artifact = tmp_path / "report.json"
    artifact.write_text("{}", encoding="utf-8")
    client = TestClient(create_app(StubManager(artifact)))

    response = client.get("/api/runs/run-1/events")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: run_event" in response.text
    assert 'data: {"sequence": 1, "state": "completed", "message": "Done"}' in response.text
    assert "event: done" in response.text

