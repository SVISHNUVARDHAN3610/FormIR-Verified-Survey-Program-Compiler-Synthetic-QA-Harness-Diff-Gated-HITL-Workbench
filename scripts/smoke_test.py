"""End-to-end offline API and persistence smoke test."""

from __future__ import annotations

from pathlib import Path
import tempfile
import time

from fastapi.testclient import TestClient

from formir.api.main import create_app
from formir.config import Settings
from formir.paths import project_root


def wait_for_terminal(client: TestClient, run_id: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/runs/{run_id}")
        response.raise_for_status()
        payload = response.json()
        if payload["status"] in {"verified", "quarantined", "failed"}:
            return payload
        time.sleep(0.05)
    raise TimeoutError(f"Run {run_id} did not finish within {timeout}s")


def run_smoke(state_dir: Path) -> None:
    root = project_root()
    db_path = state_dir / "data" / "formir.db"
    with TestClient(create_app(settings=Settings(), root=root, runtime_root=state_dir, db_path=db_path)) as client:
        health = client.get("/health")
        health.raise_for_status()
        assert health.json()["status"] == "ok"

        demos = client.get("/demos")
        demos.raise_for_status()
        assert [item["id"] for item in demos.json()] == ["clean", "lint_repaired", "ambiguous_quarantined"]

        # 1. Clean demo -> verified
        clean = client.post("/compile", json={"input_kind": "demo", "demo_id": "clean", "seed": 42, "n": 200})
        assert clean.status_code == 202
        clean_run = wait_for_terminal(client, clean.json()["run_id"])
        assert clean_run["status"] == "verified"
        assert len(clean_run["findings"]) > 0

        # 2. Repaired demo -> bounded repair -> verified
        repaired = client.post(
            "/compile", json={"input_kind": "demo", "demo_id": "lint_repaired", "seed": 42, "n": 200},
        )
        assert repaired.status_code == 202
        repaired_run = wait_for_terminal(client, repaired.json()["run_id"])
        assert repaired_run["status"] == "verified"
        assert len(repaired_run["patches"]) == 1

        # 3. Ambiguous demo -> quarantined -> invalid edit blocked -> valid edit verified & approved
        ambiguous = client.post(
            "/compile", json={"input_kind": "demo", "demo_id": "ambiguous_quarantined", "seed": 42, "n": 200},
        )
        assert ambiguous.status_code == 202
        ambiguous_run = wait_for_terminal(client, ambiguous.json()["run_id"])
        assert ambiguous_run["status"] == "quarantined"
        proposal_id = ambiguous_run["proposal"]["id"]
        proposal = client.get(f"/proposals/{proposal_id}").json()

        bad_ir = proposal["proposed_ir"].replace("match Q2 == 1", "match Q2 == 99")
        bad_verify = client.post(
            f"/proposals/{proposal_id}/verify",
            json={"expected_revision": 1, "edited_ir": bad_ir},
        )
        assert bad_verify.status_code == 200 and bad_verify.json()["verified"] is False
        assert client.post(
            f"/proposals/{proposal_id}/approve",
            json={"expected_revision": 2, "edited_ir": bad_ir},
        ).status_code == 422

        good_ir = proposal["proposed_ir"].replace("match Q2 == 1", "match Q2 in [1, 2]")
        good_verify = client.post(
            f"/proposals/{proposal_id}/verify",
            json={"expected_revision": 2, "edited_ir": good_ir},
        )
        assert good_verify.status_code == 200 and good_verify.json()["verified"] is True
        approved = client.post(
            f"/proposals/{proposal_id}/approve",
            json={"expected_revision": 3, "edited_ir": good_ir},
        )
        assert approved.status_code == 200 and approved.json()["status"] == "approved"

        # 4. Rejection flow -> regression + skill patch created
        second = client.post(
            "/compile", json={"input_kind": "demo", "demo_id": "ambiguous_quarantined", "seed": 42, "n": 100},
        )
        second_run = wait_for_terminal(client, second.json()["run_id"])
        reject_id = second_run["proposal"]["id"]
        rejected = client.post(
            f"/proposals/{reject_id}/reject",
            json={"expected_revision": 1, "reason": "Escalate commuter threshold to brief owner"},
        )
        assert rejected.status_code == 200
        promotion = rejected.json()["promotion"]
        assert promotion["status"] == "promoted"
        assert Path(promotion["regression_path"]).is_file()
        assert Path(promotion["skill_patch_path"]).is_file()

        # 5. Eval endpoint responds cleanly
        evals = client.get("/evals/latest")
        assert evals.status_code == 200

    # 6. Restart persistence check
    with TestClient(create_app(settings=Settings(), root=root, runtime_root=state_dir, db_path=db_path)) as restarted:
        assert restarted.get(f"/proposals/{proposal_id}").json()["status"] == "approved"
        assert restarted.get(f"/proposals/{reject_id}").json()["status"] == "rejected"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="formir-smoke-") as temp_dir:
        run_smoke(Path(temp_dir))
    print("FormIR smoke test passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
