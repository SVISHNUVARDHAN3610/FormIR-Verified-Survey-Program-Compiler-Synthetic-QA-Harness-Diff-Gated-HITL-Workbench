"use client";

import { useEffect, useState } from "react";
import { api, apiUrl, errorMessage, type CompileResult, type Run, type TraceEvent } from "@/lib/api";

type Connection = "connecting" | "live" | "reconnecting" | "finished";
type RunState = {
  id: string;
  snapshot: Run | null;
  steps: TraceEvent[];
  connection: Connection;
  error: string | null;
};

function terminal(status: string) {
  return ["verified", "quarantined", "failed"].includes(status);
}

export function useRunEvents(submission: CompileResult | null) {
  const [state, setState] = useState<RunState | null>(null);
  const id = submission?.run_id;
  const eventPath = submission?.events_url;

  useEffect(() => {
    if (!id || !eventPath) return;
    const controller = new AbortController();
    const stream = new EventSource(apiUrl(eventPath));
    let lastSequence = -1;
    let finished = false;
    let fetching = false;
    let initial: RunState = { id, snapshot: null, steps: [], connection: "connecting", error: null };

    function update(change: Partial<RunState>) {
      if (controller.signal.aborted) return;
      initial = { ...initial, ...change };
      setState(initial);
    }

    async function refresh() {
      if (fetching) return;
      fetching = true;
      try {
        const snapshot = await api.run(id!, controller.signal);
        finished = terminal(snapshot.status);
        update({ snapshot, error: null, ...(finished && { connection: "finished" }) });
        if (finished) stream.close();
      } catch (error) {
        update({ error: errorMessage(error) });
      } finally {
        fetching = false;
        if (initial.steps.some((step) => step.event === "run_finished") && !finished) {
          // The terminal commit may have arrived while the initial read was in flight.
          stream.close();
        }
      }
    }

    stream.onopen = () => update({ connection: "live" });
    stream.onerror = () => { if (!finished) update({ connection: "reconnecting" }); };
    stream.addEventListener("pipeline", (message: MessageEvent<string>) => {
      if (finished) return;
      const sequence = Number(message.lastEventId);
      if (Number.isFinite(sequence) && sequence > 0 && sequence <= lastSequence) return;
      try {
        const event = JSON.parse(message.data) as TraceEvent;
        if (event.run_id !== id) return;
        lastSequence = sequence;
        const steps = [...initial.steps, event].slice(-100);
        update({ steps, connection: "live" });
        if (event.event === "run_finished") void refresh();
      } catch {
        void refresh();
      }
    });

    void refresh();
    // Readers continue to receive status if EventSource is blocked by a reverse proxy.
    const poll = window.setInterval(() => { if (!finished) void refresh(); }, 3000);
    return () => {
      controller.abort();
      stream.close();
      window.clearInterval(poll);
    };
  }, [id, eventPath]);

  return id && state?.id === id ? state : null;
}
