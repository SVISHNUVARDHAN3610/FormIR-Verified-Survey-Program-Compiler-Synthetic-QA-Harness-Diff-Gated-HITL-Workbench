"""Integration tests for the FastAPI backend, SQLite persistence, SSE, and HITL review."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr

from formir.api.main import create_app
from formir.config import Settings
from formir.evals.models import (
    CalibrationSummary, DatasetSimulation, EvalManifest, EvalReport, FaultSummary, Rate,
)
from formir.evals.reporting import write_report
from formir.paths import project_root


def _client(tmp_path: Path, *, settings: Settings | None = None, root: Path | None = None) -> TestClient:
    app = create_app(
        settings=settings or Settings(),
        root=root or project_root(),
        runtime_root=tmp_path,
        db_path=tmp_path / "data" / "formir.db",
    )
    return TestClient(app)


def _wait_for_run(client: TestClient, run_id: str, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < timeout + deadline:
        response = client.get(f"/runs/{run_id}")
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] in {"verified", "quarantined", "failed"}:
            return payload
        if time.monotonic() > deadline:
            break
        time.sleep(0.05)
    raise AssertionError(f"Run {run_id} did not finish within {timeout}s")


def _parse_sse(text: str) -> list[dict]:
    events = []
    for chunk in text.strip().split("\n\n"):
        if not chunk or chunk.startswith(":"):
            continue
        entry: dict = {}
        data_lines = []
        for line in chunk.splitlines():
            if line.startswith("id: "):
                entry["id"] = int(line[4:])
            elif line.startswith("event: "):
                entry["event"] = line[7:]
            elif line.startswith("data: "):
                data_lines.append(line[6:])
        if data_lines:
            entry["data"] = json.loads("\n".join(data_lines))
            events.append(entry)
    return events


def test_health_demos_and_secret_exclusion(tmp_path: Path) -> None:
    secret_value = "sk-proj-super-secret-value-123456"
    settings = Settings(
        llm_provider="openai",
        llm_model="gpt-4.1",
        openai_api_key=SecretStr(secret_value),
        langfuse_secret_key=SecretStr("sk-lf-secret-9876543210"),
    )
    with _client(tmp_path, settings=settings) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "storage": "ready", "provider_available": True}
        assert secret_value not in health.text

        demos = client.get("/demos")
        assert demos.status_code == 200
        ids = [item["id"] for item in demos.json()]
        assert ids == ["clean", "lint_repaired", "ambiguous_quarantined"]

        invalid = client.post("/compile", json={"input_kind": "demo", "demo_id": "missing"})
        assert invalid.status_code == 422
        assert secret_value not in invalid.text

        bad_raw = client.post("/compile", json={"input_kind": "raw_spec", "raw_spec": "   "})
        assert bad_raw.status_code == 422

        bad_count = client.post("/compile", json={"input_kind": "formir", "raw_spec": "x", "n": 10001})
        assert bad_count.status_code == 422


def test_health_reports_openai_compatible_provider_and_excludes_secrets(tmp_path: Path) -> None:
    secret_value = "compat-super-secret-value-98765"
    settings = Settings(
        llm_provider="openai_compatible",
        llm_model="google/gemini-2.5-flash",
        llm_base_url="https://openrouter.ai/api/v1",
        llm_api_key=SecretStr(secret_value),
    )
    with _client(tmp_path, settings=settings) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "storage": "ready", "provider_available": True}
        assert secret_value not in health.text


def test_direct_formir_compile_and_ordered_sse_stream(tmp_path: Path) -> None:
    source = """
    survey "Quick Check" {
      q Q1 single "Region?" {
        1 "North"
        2 "South"
      }
      q Q2 numeric(1..5) "Score"
    }
    """
    with _client(tmp_path) as client:
        submitted = client.post(
            "/compile",
            json={"input_kind": "formir", "raw_spec": source, "seed": 7, "n": 120},
        )
        assert submitted.status_code == 202
        body = submitted.json()
        assert body["status"] == "queued"

        run = _wait_for_run(client, body["run_id"])
        assert run["status"] == "verified"
        assert run["simulation"]["config"] == {"n": 120, "seed": 7}
        assert len(run["findings"]) > 0

        stream = client.get(body["events_url"])
        assert stream.status_code == 200
        events = _parse_sse(stream.text)
        assert len(events) >= 4
        assert events[0]["data"]["event"] == "run_started"
        assert events[-1]["data"]["event"] == "run_finished"
        assert events[-1]["data"]["status"] == "verified"
        ids = [entry["id"] for entry in events]
        assert ids == sorted(ids) and len(set(ids)) == len(ids)

        resumed = client.get(body["events_url"], headers={"Last-Event-ID": str(ids[-1])})
        assert resumed.status_code == 200
        assert _parse_sse(resumed.text) == []

        missing_run = client.get("/runs/nonexistent/events")
        assert missing_run.status_code == 404


def test_ambiguous_demo_edit_verify_approve_and_restart_persistence(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        res = client.post(
            "/compile",
            json={"input_kind": "demo", "demo_id": "ambiguous_quarantined", "seed": 42, "n": 200},
        )
        assert res.status_code == 202
        run_id = res.json()["run_id"]
        run = _wait_for_run(client, run_id)
        assert run["status"] == "quarantined"
        proposal_id = run["proposal"]["id"]

        listed = client.get(f"/proposals?status=pending&run_id={run_id}")
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        detail = client.get(f"/proposals/{proposal_id}")
        assert detail.status_code == 200
        proposal = detail.json()
        assert proposal["revision"] == 1
        assert proposal["status"] == "pending"

        initial_blast = client.get(f"/proposals/{proposal_id}/blast-radius")
        assert initial_blast.status_code == 200
        assert initial_blast.json()["unavailable"] == []

        # Invalid edit fails verification and blocks approval
        bad_ir = proposal["proposed_ir"].replace("match Q2 == 1", "match Q2 == 99")
        verify_bad = client.post(
            f"/proposals/{proposal_id}/verify",
            json={"expected_revision": 1, "edited_ir": bad_ir},
        )
        assert verify_bad.status_code == 200
        bad_payload = verify_bad.json()
        assert bad_payload["verified"] is False
        assert bad_payload["proposal"]["revision"] == 2
        assert len(bad_payload["blast_radius"]["unavailable"]) > 0

        approve_bad = client.post(
            f"/proposals/{proposal_id}/approve",
            json={"expected_revision": 2, "edited_ir": bad_ir},
        )
        assert approve_bad.status_code == 422
        assert len(approve_bad.json()["diagnostics"]) > 0

        # Stale revision returns 409
        stale = client.post(
            f"/proposals/{proposal_id}/verify",
            json={"expected_revision": 1, "edited_ir": bad_ir},
        )
        assert stale.status_code == 409

        # Valid edit verifies with refreshed blast radius and approves atomically
        good_ir = proposal["proposed_ir"].replace("match Q2 == 1", "match Q2 in [1, 2]")
        verify_good = client.post(
            f"/proposals/{proposal_id}/verify",
            json={"expected_revision": 2, "edited_ir": good_ir},
        )
        assert verify_good.status_code == 200
        good_payload = verify_good.json()
        assert good_payload["verified"] is True
        assert good_payload["proposal"]["revision"] == 3
        assert good_payload["blast_radius"]["unavailable"] == []

        approved = client.post(
            f"/proposals/{proposal_id}/approve",
            json={"expected_revision": 3, "edited_ir": good_ir},
        )
        assert approved.status_code == 200
        approved_payload = approved.json()
        assert approved_payload["status"] == "approved"
        assert approved_payload["verified"] is True
        assert "Q2 in [1, 2]" in approved_payload["applied_ir"]

        # Duplicate decision fails with 409
        again = client.post(
            f"/proposals/{proposal_id}/reject",
            json={"expected_revision": approved_payload["revision"], "reason": "Too late"},
        )
        assert again.status_code == 409

    # Restart against the same SQLite database preserves run and approved decision
    with _client(tmp_path) as restarted:
        reloaded_run = restarted.get(f"/runs/{run_id}")
        assert reloaded_run.status_code == 200
        assert reloaded_run.json()["status"] == "verified"
        reloaded_prop = restarted.get(f"/proposals/{proposal_id}")
        assert reloaded_prop.status_code == 200
        assert reloaded_prop.json()["status"] == "approved"


def test_rejection_promotes_regression_and_recovers_on_restart(tmp_path: Path, monkeypatch) -> None:
    with _client(tmp_path) as client:
        res = client.post(
            "/compile",
            json={"input_kind": "demo", "demo_id": "ambiguous_quarantined", "seed": 42, "n": 150},
        )
        run = _wait_for_run(client, res.json()["run_id"])
        proposal_id = run["proposal"]["id"]

        # Simulate a transient filesystem failure during promotion
        def boom(*_args, **_kwargs):
            raise OSError("disk full")

        monkeypatch.setattr("formir.api.services.promote_failure", boom)
        rejected = client.post(
            f"/proposals/{proposal_id}/reject",
            json={"expected_revision": 1, "reason": "Ambiguous commuter threshold"},
        )
        assert rejected.status_code == 200
        payload = rejected.json()
        assert payload["status"] == "rejected"
        assert payload["promotion"]["status"] == "failed"

    # Restart without the fault recovers the pending promotion cleanly
    monkeypatch.undo()
    with _client(tmp_path) as restarted:
        recovered = restarted.get(f"/proposals/{proposal_id}")
        assert recovered.status_code == 200
        prop = recovered.json()
        assert prop["status"] == "rejected"
        assert prop["promotion"]["status"] == "promoted"
        assert Path(prop["promotion"]["regression_path"]).is_file()
        assert Path(prop["promotion"]["skill_patch_path"]).is_file()


def test_clean_and_repaired_demos_run_to_verified(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        clean_res = client.post("/compile", json={"input_kind": "demo", "demo_id": "clean", "n": 150})
        assert clean_res.status_code == 202
        clean_run = _wait_for_run(client, clean_res.json()["run_id"])
        assert clean_run["status"] == "verified"
        assert all(gate["status"] == "passed" for gate in clean_run["gates"])

        repaired_res = client.post("/compile", json={"input_kind": "demo", "demo_id": "lint_repaired", "n": 150})
        assert repaired_res.status_code == 202
        repaired_run = _wait_for_run(client, repaired_res.json()["run_id"])
        assert repaired_run["status"] == "verified"
        assert len(repaired_run["patches"]) == 1
        assert repaired_run["patches"][0]["status"] == "applied"


def test_latest_eval_unavailable_and_ready(tmp_path: Path) -> None:
    empty_root = tmp_path / "repo"
    (empty_root / "demos").mkdir(parents=True)
    for name in ("clean.yaml", "lint_repaired.yaml", "ambiguous_quarantined.yaml"):
        (empty_root / "demos" / name).write_text(
            (project_root() / "demos" / name).read_text(encoding="utf-8"), encoding="utf-8",
        )

    with _client(tmp_path, root=empty_root) as client:
        unavailable = client.get("/evals/latest")
        assert unavailable.status_code == 200
        assert unavailable.json() == {"status": "unavailable", "report": None}

        report = EvalReport(
            manifest=EvalManifest(
                run_id="dryrun-1",
                mode="fixture",
                finished_at="2026-12-15T00:01:00+00:00",
                provider="fixture",
                model="offline-fixtures-v1",
                judge_enabled=False,
                cases=40,
                dataset_sha256="abc123",
                skill_sha256={},
                simulations=(DatasetSimulation(seed=42, n=1000),),
            ),
            ablations=(),
            fault_injection=FaultSummary(
                overall_cecr=Rate(numerator=0, denominator=0, value=None),
                classes=(),
            ),
            calibration=CalibrationSummary(dimensions=()),
        )
        write_report(empty_root / "evals" / "results", report, (), ())

        ready = client.get("/evals/latest")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"
        assert ready.json()["report"]["manifest"]["run_id"] == "dryrun-1"
