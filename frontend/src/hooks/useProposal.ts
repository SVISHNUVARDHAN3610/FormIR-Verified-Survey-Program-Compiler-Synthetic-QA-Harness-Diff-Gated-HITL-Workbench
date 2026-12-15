"use client";

import { useEffect, useState } from "react";
import { ApiError, api, errorMessage, type BlastRadius, type Diagnostic, type Proposal } from "@/lib/api";

type ReviewState = {
  id: string;
  proposal: Proposal | null;
  impact: BlastRadius | null;
  error: string | null;
  diagnostics: Diagnostic[];
  busy: boolean;
};

function empty(id: string): ReviewState {
  return { id, proposal: null, impact: null, error: null, diagnostics: [], busy: false };
}

export function useProposal(id: string) {
  const [record, setRecord] = useState<ReviewState | null>(null);
  const [reloadCount, setReloadCount] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const proposal = await api.proposal(id, controller.signal);
        if (controller.signal.aborted) return;
        setRecord({ ...empty(id), proposal });
        if (!proposal.proposed_ir && !proposal.original_ir) return;
        try {
          const impact = await api.blastRadius(id, controller.signal);
          if (!controller.signal.aborted) {
            setRecord((current) => current?.id === id && current.proposal?.revision === proposal.revision && !current.busy
              ? { ...current, impact } : current);
          }
        } catch (error) {
          if (!controller.signal.aborted && !(error instanceof ApiError && error.status === 404)) {
            setRecord((current) => current?.id === id && current.proposal?.revision === proposal.revision && !current.busy
              ? { ...current, error: errorMessage(error) } : current);
          }
        }
      } catch (error) {
        if (!controller.signal.aborted) setRecord({ ...empty(id), error: errorMessage(error) });
      }
    }
    void load();
    return () => controller.abort();
  }, [id, reloadCount]);

  const state = record?.id === id ? record : empty(id);

  async function mutate(operation: "verify" | "approve" | "reject", value: string) {
    if (!state.proposal || state.busy) return false;
    const revision = state.proposal.revision ?? 1;
    setRecord({ ...state, busy: true, error: null, diagnostics: [] });
    try {
      if (operation === "verify") {
        const result = await api.verify(id, revision, value);
        setRecord({
          ...state, proposal: result.proposal, impact: result.blast_radius, busy: false, error: null, diagnostics: [],
        });
      } else {
        const proposal = operation === "approve"
          ? await api.approve(id, revision, value)
          : await api.reject(id, revision, value);
        setRecord({ ...state, proposal, busy: false, error: null, diagnostics: [] });
      }
      return true;
    } catch (error) {
      setRecord({
        ...state, busy: false, error: errorMessage(error),
        diagnostics: error instanceof ApiError ? error.diagnostics : [],
      });
      return false;
    }
  }

  return { ...state, mutate, reload: () => setReloadCount((value) => value + 1) };
}
