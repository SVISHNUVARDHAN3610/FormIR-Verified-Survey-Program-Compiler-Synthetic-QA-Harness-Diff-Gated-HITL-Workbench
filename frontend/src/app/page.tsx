"use client";

import { useCallback, useEffect, useState } from "react";
import {
  api, errorMessage, type CompileInput, type Demo, type Health, type Proposal, type Run,
} from "@/lib/api";
import { useCompile } from "@/hooks/useCompile";
import { useRunEvents } from "@/hooks/useRunEvents";
import { DiagnosticList } from "@/components/diagnostics/DiagnosticList";
import { CompileForm } from "@/components/pipeline/CompileForm";
import { PipelineMonitor } from "@/components/pipeline/PipelineMonitor";
import { Status } from "@/components/ui/Status";
import { SplitReview } from "@/components/workbench/SplitReview";
import { VerifiedRunPanel } from "@/components/workbench/VerifiedRunPanel";

export default function WorkbenchPage() {
  const [health, setHealth] = useState<Health | null>(null);
  const [demos, setDemos] = useState<Demo[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [restoredRun, setRestoredRun] = useState<Run | null>(null);
  const [selectedProposalId, setSelectedProposalId] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  const { submission, submitting, error: compileError, compile } = useCompile();
  const liveRun = useRunEvents(submission);

  const refreshMetadata = useCallback(() => {
    setReloadNonce((value) => value + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    async function bootstrap() {
      try {
        const [healthRes, demosRes, proposalRes] = await Promise.all([
          api.health(controller.signal),
          api.demos(controller.signal),
          api.proposals(controller.signal),
        ]);
        if (controller.signal.aborted) return;
        setHealth(healthRes);
        setDemos(demosRes);
        setProposals(proposalRes.items);
        setLoadError(null);

        const params = new URLSearchParams(window.location.search);
        const runParam = params.get("run");
        if (runParam) {
          try {
            const runData = await api.run(runParam, controller.signal);
            if (!controller.signal.aborted) setRestoredRun(runData);
          } catch {
            // Ignore stale URL run identifiers.
          }
        }
      } catch (err) {
        if (!controller.signal.aborted) setLoadError(errorMessage(err));
      }
    }
    void bootstrap();
    return () => controller.abort();
  }, [reloadNonce]);

  const activeRun = liveRun?.snapshot ?? restoredRun;
  const activeRunId = submission?.run_id ?? activeRun?.id;

  useEffect(() => {
    if (!activeRunId) return;
    const url = new URL(window.location.href);
    if (url.searchParams.get("run") !== activeRunId) {
      url.searchParams.set("run", activeRunId);
      window.history.replaceState(null, "", url.toString());
    }
  }, [activeRunId]);

  const activeRunStatus = liveRun?.snapshot?.status;
  useEffect(() => {
    if (!activeRunStatus || !["verified", "quarantined", "failed"].includes(activeRunStatus)) return;
    const controller = new AbortController();
    api.proposals(controller.signal)
      .then((page) => { if (!controller.signal.aborted) setProposals(page.items); })
      .catch(() => undefined);
    return () => controller.abort();
  }, [activeRunStatus]);

  async function handleCompile(input: CompileInput) {
    setSelectedProposalId(null);
    setRestoredRun(null);
    await compile(input);
  }

  async function handleDecision() {
    refreshMetadata();
    if (activeRunId) {
      try {
        const refreshed = await api.run(activeRunId);
        setRestoredRun(refreshed);
      } catch {
        // Metadata refresh already handles proposal list.
      }
    }
  }

  const effectiveProposalId = selectedProposalId ?? activeRun?.proposal?.id ?? null;
  const displayedRun = liveRun?.snapshot && (!restoredRun || liveRun.snapshot.id === restoredRun.id)
    ? (restoredRun && restoredRun.status === "verified" && liveRun.snapshot.status !== "verified"
        ? restoredRun
        : liveRun.snapshot)
    : restoredRun;

  return (
    <div className="flex flex-col gap-4">
      <CompileForm
        demos={demos}
        health={health}
        loadError={loadError}
        onReload={refreshMetadata}
        onCompile={(input) => void handleCompile(input)}
        compiling={submitting}
      />

      {(submission || displayedRun || compileError) && (
        <PipelineMonitor
          run={displayedRun}
          events={liveRun?.steps ?? []}
          connection={liveRun?.connection}
          traceId={submission?.trace_id ?? displayedRun?.trace_id}
          queued={Boolean(submission && !displayedRun)}
          error={compileError ?? liveRun?.error}
        />
      )}

      {displayedRun?.status === "failed" && displayedRun.diagnostics.length > 0 && (
        <section className="panel" aria-label="Compilation failure details">
          <DiagnosticList diagnostics={displayedRun.diagnostics} title="Failure diagnostics" />
        </section>
      )}

      {effectiveProposalId && (
        <SplitReview
          proposalId={effectiveProposalId}
          onDecision={() => void handleDecision()}
        />
      )}

      {displayedRun && displayedRun.status === "verified" && (
        <VerifiedRunPanel run={displayedRun} />
      )}

      {proposals.length > 0 && (
        <section className="panel" aria-labelledby="history-title">
          <header className="panel-heading">
            <h2 id="history-title">Review history ({proposals.length})</h2>
          </header>
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Proposal</th>
                  <th>Revision</th>
                  <th>Gate</th>
                  <th>Status</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {proposals.map((item) => (
                  <tr key={item.id}>
                    <td className="mono text-xs">{item.id.slice(0, 8)}</td>
                    <td className="mono text-xs">{item.revision ?? 1}</td>
                    <td className="mono text-xs">Gate {item.blocked_gate}</td>
                    <td><Status status={item.status ?? "pending"} /></td>
                    <td>
                      <button
                        type="button"
                        className="text-button text-xs"
                        onClick={() => setSelectedProposalId(item.id)}
                      >
                        {effectiveProposalId === item.id ? "Viewing" : "Inspect"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
