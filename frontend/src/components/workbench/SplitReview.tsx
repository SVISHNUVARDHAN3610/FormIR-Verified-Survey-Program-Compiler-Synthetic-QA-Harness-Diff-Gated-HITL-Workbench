"use client";

import { useState } from "react";
import type { Diagnostic } from "@/lib/api";
import { useProposal } from "@/hooks/useProposal";
import { BlastRadiusPanel } from "@/components/blast-radius/BlastRadiusPanel";
import { Status } from "@/components/ui/Status";
import { DiffEditorPane } from "./DiffEditorPane";
import { SpecPane } from "./SpecPane";

export function SplitReview({
  proposalId,
  onDecision,
}: {
  proposalId: string;
  onDecision?: () => void;
}) {
  const { proposal, impact, error, diagnostics, busy, mutate, reload } = useProposal(proposalId);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draftState, setDraftState] = useState<{ key: string; value: string } | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");

  if (!proposal && error) {
    return (
      <section className="panel" aria-label="Proposal review error">
        <p className="error-banner" role="alert">
          {error} <button type="button" className="text-button" onClick={reload}>Retry</button>
        </p>
      </section>
    );
  }

  if (!proposal) {
    return (
      <section className="panel" aria-label="Loading proposal">
        <p className="form-hint">Loading review evidence…</p>
      </section>
    );
  }

  const revisionKey = `${proposal.id}:${proposal.revision ?? 1}`;
  const baselineIr = proposal.original_ir ?? "";
  const currentProposed = proposal.proposed_ir ?? baselineIr;
  const editedIr = draftState?.key === revisionKey ? draftState.value : currentProposed;
  const isPending = proposal.status === "pending";
  const dirty = editedIr !== currentProposed;
  const canApprove = Boolean(isPending && proposal.verified && !dirty && !busy && editedIr.trim());

  const handleSelectDiagnostic = (diag: Diagnostic) => {
    if (diag.node_id) {
      const anchor = proposal.node_anchors.find((item) => item.node_id === diag.node_id);
      setSelectedId(anchor?.spec_node_id ?? diag.node_id);
    }
  };

  async function handleVerify() {
    await mutate("verify", editedIr);
  }

  async function handleApprove() {
    const ok = await mutate("approve", editedIr);
    if (ok) onDecision?.();
  }

  async function handleReject() {
    if (!reason.trim()) return;
    const ok = await mutate("reject", reason.trim());
    if (ok) {
      setRejecting(false);
      onDecision?.();
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <section className="panel" aria-labelledby="review-title">
        <header className="panel-heading">
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="review-title">HITL Review</h2>
            <span className="mono text-xs text-[var(--text-muted)]">
              Proposal {proposal.id.slice(0, 8)} · Rev {proposal.revision ?? 1} · Gate {proposal.blocked_gate}
            </span>
            <Status status={proposal.status ?? "pending"} />
            {proposal.verified && <Status status="verified" />}
          </div>
          <button type="button" className="button" onClick={reload} disabled={busy}>
            Reload
          </button>
        </header>

        {error && <p className="error-banner" role="alert">{error}</p>}

        {proposal.status === "approved" && (
          <div className="success-banner" role="status">
            <strong>Approved and applied</strong> at revision {proposal.revision}.
          </div>
        )}

        {proposal.status === "rejected" && (
          <div className="warning-banner" role="status">
            <div>
              <strong>Rejected:</strong> {proposal.decision_reason}
            </div>
            {proposal.promotion && (
              <div className="mt-1 text-xs mono">
                Promotion: {proposal.promotion.status}
                {proposal.promotion.regression_path && ` · Regression: ${proposal.promotion.regression_path}`}
                {proposal.promotion.skill_patch_path && ` · Skill patch: ${proposal.promotion.skill_patch_path}`}
                {proposal.promotion.error && ` · Error: ${proposal.promotion.error}`}
              </div>
            )}
          </div>
        )}

        <div className="split-grid">
          <SpecPane
            source={proposal.source}
            anchors={proposal.anchors ?? []}
            ambiguities={proposal.ambiguities ?? []}
            selectedId={selectedId}
            onSelect={setSelectedId}
          />
          <DiffEditorPane
            originalIr={baselineIr}
            editedIr={editedIr}
            onChange={(value) => setDraftState({ key: revisionKey, value })}
            readOnly={!isPending || busy}
            dirty={dirty}
            diagnostics={diagnostics.length > 0 ? diagnostics : (proposal.diagnostics ?? [])}
            onSelectDiagnostic={handleSelectDiagnostic}
          />
        </div>

        {isPending && (
          <div className="action-bar">
            <div className="action-group">
              <button
                type="button"
                className="button danger"
                disabled={busy}
                onClick={() => setRejecting((open) => !open)}
              >
                Reject &amp; Promote
              </button>
            </div>
            <div className="action-group">
              <button
                type="button"
                className="button"
                disabled={busy || !editedIr.trim()}
                onClick={() => void handleVerify()}
              >
                {busy ? "Working…" : "Edit & Re-Verify"}
              </button>
              <button
                type="button"
                className="button primary"
                disabled={!canApprove}
                title={canApprove ? "Apply verified FormIR" : "Verify the current candidate before approving"}
                onClick={() => void handleApprove()}
              >
                Approve &amp; Apply
              </button>
            </div>
          </div>
        )}

        {isPending && rejecting && (
          <div className="border border-[var(--border)] rounded-md p-3 bg-[var(--surface-muted)] flex flex-col gap-2">
            <label className="field">
              <span>Rejection reason (creates regression &amp; skill patch proposal)</span>
              <input
                type="text"
                aria-label="Rejection reason"
                value={reason}
                placeholder="Describe why this candidate should be rejected and promoted to regressions"
                onChange={(event) => setReason(event.target.value)}
                disabled={busy}
              />
            </label>
            <div className="action-group">
              <button
                type="button"
                className="button danger"
                disabled={busy || !reason.trim()}
                onClick={() => void handleReject()}
              >
                Confirm rejection
              </button>
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => setRejecting(false)}
              >
                Cancel
              </button>
            </div>
          </div>
        )}
      </section>

      <BlastRadiusPanel impact={isPending ? (dirty ? null : impact) : impact} />
    </div>
  );
}
