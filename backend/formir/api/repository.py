"""Persist the run timeline, proposal revisions and review decisions."""

from __future__ import annotations

from datetime import datetime, timezone

from formir.harness.models import GateResult, Proposal, Run, StageResult, TraceEvent
from formir.vm.models import BlastRadiusReport

from .database import Database
from .schemas import (
    CompileRequest, PromotionStatus, ProposalDetail, ProposalPage, ProposalStatus, StoredEvent,
    StoredRun,
)

TERMINAL = {"verified", "quarantined", "failed"}
_PROPOSAL_SELECT = """
SELECT p.id, p.status, p.revision, r.snapshot, r.blast_radius, d.reason, m.snapshot AS promotion
FROM proposals AS p
JOIN proposal_revisions AS r ON r.proposal_id = p.id AND r.revision = p.revision
LEFT JOIN decisions AS d ON d.proposal_id = p.id
LEFT JOIN promotions AS m ON m.proposal_id = p.id
"""


class MissingResource(LookupError):
    """The requested run or proposal is missing."""


class RevisionConflict(ValueError):
    """A terminal decision or newer revision already exists."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stored_run(row) -> StoredRun:
    if row is None:
        raise MissingResource("Run was not found")
    return StoredRun(
        request=CompileRequest.model_validate_json(row["request"]),
        run=Run.model_validate_json(row["snapshot"]),
    )


def _detail(row) -> ProposalDetail:
    if row is None:
        raise MissingResource("Proposal was not found")
    proposal = ProposalDetail.model_validate_json(row["snapshot"])
    promotion = PromotionStatus.model_validate_json(row["promotion"]) if row["promotion"] else None
    return proposal.model_copy(update={
        "status": row["status"], "decision_reason": row["reason"], "promotion": promotion,
    })


def _base_proposal(proposal: ProposalDetail) -> Proposal:
    return Proposal.model_validate(proposal.model_dump(include=set(Proposal.model_fields)))


def _check_revision(row, expected_revision):
    if row is None:
        raise MissingResource("Proposal was not found")
    if row["status"] != "pending":
        raise RevisionConflict("This proposal already has a decision")
    if row["revision"] != expected_revision:
        raise RevisionConflict("The proposal revision changed. Reload the current proposal.")


def _write_event(connection, event: TraceEvent) -> None:
    connection.execute(
        "INSERT INTO run_events (run_id, payload) VALUES (?, ?)",
        (event.run_id, event.model_dump_json()),
    )


def _update_snapshot(connection, run: Run) -> None:
    connection.execute(
        "UPDATE runs SET status = ?, snapshot = ? WHERE id = ?",
        (run.status, run.model_dump_json(), run.id),
    )


def _insert_revision(connection, proposal: ProposalDetail, blast: BlastRadiusReport | None) -> None:
    connection.execute(
        "INSERT INTO proposal_revisions (proposal_id, revision, snapshot, blast_radius) "
        "VALUES (?, ?, ?, ?)",
        (proposal.id, proposal.revision, proposal.model_dump_json(),
         blast.model_dump_json() if blast else None),
    )


class Repository:
    def __init__(self, database: Database):
        self.database = database

    def enqueue(self, request: CompileRequest, run: Run) -> None:
        with self.database.connect(write=True) as connection:
            connection.execute(
                "INSERT INTO runs (id, trace_id, status, request, snapshot, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (run.id, run.trace_id, run.status, request.model_dump_json(), run.model_dump_json(), now()),
            )

    def start(self, run_id: str) -> StoredRun | None:
        with self.database.connect(write=True) as connection:
            row = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["status"] != "queued":
                return None
            stored = _stored_run(row)
            run = stored.run.model_copy(update={"status": "running"})
            _update_snapshot(connection, run)
            return stored.model_copy(update={"run": run})

    def incomplete_runs(self) -> tuple[StoredRun, ...]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM runs WHERE status IN ('queued', 'running') ORDER BY created_at, id"
            )
            return tuple(map(_stored_run, rows))

    def get_run(self, run_id: str) -> StoredRun:
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            stored = _stored_run(row)
            if stored.run.proposal is None:
                return stored
            review = self._find_proposal(connection, stored.run.proposal.id)
            run = stored.run.model_copy(update={"proposal": _base_proposal(_detail(review))})
            return stored.model_copy(update={"run": run})

    def record_event(self, event: TraceEvent) -> None:
        with self.database.connect(write=True) as connection:
            _write_event(connection, event)
            if event.stage is None and event.gate is None:
                return
            row = connection.execute("SELECT * FROM runs WHERE id = ?", (event.run_id,)).fetchone()
            stored = _stored_run(row)
            stages, gates = stored.run.stages, stored.run.gates
            if event.stage and event.event in {"stage_started", "stage_finished"}:
                stage = StageResult(
                    id=event.stage, status=event.status, duration_ms=event.duration_ms,
                )
                stages = tuple(stage if step.id == stage.id else step for step in stages)
            if event.gate is not None and event.event == "gate_finished":
                gate = GateResult(id=event.gate, status=event.status)
                gates = tuple(gate if step.id == gate.id else step for step in gates)
            _update_snapshot(connection, stored.run.model_copy(update={"stages": stages, "gates": gates}))

    def finish(self, run: Run, event: TraceEvent) -> None:
        with self.database.connect(write=True) as connection:
            if run.proposal is not None:
                proposal = ProposalDetail.model_validate(run.proposal.model_dump())
                connection.execute(
                    "INSERT INTO proposals (id, run_id, status, revision, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (proposal.id, run.id, proposal.status, proposal.revision, now()),
                )
                _insert_revision(connection, proposal, blast=None)
            connection.execute(
                "INSERT INTO artifacts (run_id, kind, revision, payload) VALUES (?, 'initial', 0, ?)",
                (run.id, run.model_dump_json()),
            )
            _update_snapshot(connection, run)
            _write_event(connection, event)

    def event_batch(self, run_id: str, after: int) -> tuple[tuple[StoredEvent, ...], bool]:
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                raise MissingResource("Run was not found")
            events = tuple(
                StoredEvent(id=item["id"], event=TraceEvent.model_validate_json(item["payload"]))
                for item in connection.execute(
                    "SELECT id, payload FROM run_events WHERE run_id = ? AND id > ? "
                    "ORDER BY id LIMIT 100",
                    (run_id, after),
                )
            )
            return events, row["status"] in TERMINAL

    @staticmethod
    def _find_proposal(connection, proposal_id: str):
        return connection.execute(_PROPOSAL_SELECT + " WHERE p.id = ?", (proposal_id,)).fetchone()

    def get_proposal(self, proposal_id: str) -> tuple[ProposalDetail, BlastRadiusReport | None]:
        with self.database.connect() as connection:
            row = self._find_proposal(connection, proposal_id)
            proposal = _detail(row)
            blast = BlastRadiusReport.model_validate_json(row["blast_radius"]) if row["blast_radius"] else None
            return proposal, blast

    def list_proposals(
        self, *, status: ProposalStatus | None, run_id: str | None, limit: int, offset: int,
    ) -> ProposalPage:
        terms, params = [], []
        if status is not None:
            terms.append("p.status = ?")
            params.append(status)
        if run_id is not None:
            terms.append("p.run_id = ?")
            params.append(run_id)
        condition = (" WHERE " + " AND ".join(terms)) if terms else ""
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            total = connection.execute(
                "SELECT count(*) FROM proposals AS p" + condition, params
            ).fetchone()[0]
            rows = connection.execute(
                _PROPOSAL_SELECT + condition + " ORDER BY p.created_at DESC, p.id LIMIT ? OFFSET ?",
                (*params, limit, offset),
            )
            return ProposalPage(items=tuple(map(_detail, rows)), total=total, limit=limit, offset=offset)

    def save_verification(
        self, proposal: ProposalDetail, expected_revision: int, blast: BlastRadiusReport,
        *, approved_run: Run | None = None,
    ) -> ProposalDetail:
        with self.database.connect(write=True) as connection:
            row = self._find_proposal(connection, proposal.id)
            _check_revision(row, expected_revision)
            _insert_revision(connection, proposal, blast)
            connection.execute(
                "UPDATE proposals SET revision = ?, status = ? WHERE id = ?",
                (proposal.revision, proposal.status, proposal.id),
            )
            if approved_run is not None:
                connection.execute(
                    "INSERT INTO decisions (proposal_id, revision, status, created_at) VALUES (?, ?, 'approved', ?)",
                    (proposal.id, proposal.revision, now()),
                )
                approved_run = approved_run.model_copy(update={"proposal": _base_proposal(proposal)})
                connection.execute(
                    "INSERT INTO artifacts (run_id, kind, revision, payload) VALUES (?, 'approved', ?, ?)",
                    (approved_run.id, proposal.revision, approved_run.model_dump_json()),
                )
                _update_snapshot(connection, approved_run)
            return _detail(self._find_proposal(connection, proposal.id))

    def reject(self, proposal_id: str, expected_revision: int, reason: str) -> ProposalDetail:
        with self.database.connect(write=True) as connection:
            row = self._find_proposal(connection, proposal_id)
            _check_revision(row, expected_revision)
            connection.execute("UPDATE proposals SET status = 'rejected' WHERE id = ?", (proposal_id,))
            connection.execute(
                "INSERT INTO decisions (proposal_id, revision, status, reason, created_at) "
                "VALUES (?, ?, 'rejected', ?, ?)",
                (proposal_id, expected_revision, reason, now()),
            )
            connection.execute(
                "INSERT INTO promotions (proposal_id, snapshot) VALUES (?, ?)",
                (proposal_id, PromotionStatus(status="pending").model_dump_json()),
            )
            return _detail(self._find_proposal(connection, proposal_id))

    def finish_promotion(self, proposal_id: str, result: PromotionStatus) -> ProposalDetail:
        with self.database.connect(write=True) as connection:
            connection.execute(
                "UPDATE promotions SET snapshot = ? WHERE proposal_id = ?",
                (result.model_dump_json(), proposal_id),
            )
            return _detail(self._find_proposal(connection, proposal_id))

    def incomplete_promotions(self) -> tuple[ProposalDetail, ...]:
        with self.database.connect() as connection:
            rows = connection.execute(_PROPOSAL_SELECT + " WHERE p.status = 'rejected'")
            candidates = map(_detail, rows)
            return tuple(item for item in candidates if item.promotion and item.promotion.status != "promoted")
