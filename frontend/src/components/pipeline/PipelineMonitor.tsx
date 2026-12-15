import { type Run, type TraceEvent } from "@/lib/api";
import { Status } from "../ui/Status";

const STEPS = [
  ["decompose", "Decompose", 1],
  ["compile", "Compile & repair", 2],
  ["simulate", "Synthetic QA", 3],
  ["synthesize", "Ground findings", null],
] as const;

export function PipelineMonitor({
  run, events, connection, traceId, queued, error,
}: {
  run: Run | null;
  events: TraceEvent[];
  connection?: string;
  traceId?: string;
  queued: boolean;
  error?: string | null;
}) {
  const active = !run || ["queued", "running"].includes(run.status);
  const currentStatus = run?.status ?? (queued ? "queued" : "idle");
  return (
    <section className="panel pipeline" aria-labelledby="pipeline-title">
      <header className="panel-heading">
        <h2 id="pipeline-title">Pipeline</h2>
        <div className="heading-meta">
          {run && <span>{run.mode === "live" ? "Live provider" : "Offline"}</span>}
          {traceId && <span title={traceId} className="mono">Trace {traceId.slice(0, 8)}</span>}
          <span aria-live="polite"><Status status={currentStatus} /></span>
        </div>
      </header>
      <ol className="pipeline-steps" aria-label="Pipeline stages and gates" aria-live="polite">
        {STEPS.map(([id, title, gate], index) => {
          const stageEvent = active
            ? events.findLast((event) => event.stage === id && (event.event === "stage_started" || event.event === "stage_finished"))
            : undefined;
          const gateEvent = active
            ? events.findLast((event) => event.gate === gate && event.event === "gate_finished")
            : undefined;
          const stage = run?.stages.find((step) => step.id === id);
          const verdict = run?.gates.find((step) => step.id === gate);
          const status = stageEvent?.status ?? stage?.status ?? "pending";
          const gateStatus = gateEvent?.status ?? verdict?.status ?? "pending";
          return (
            <li key={id} className="pipeline-step" data-status={status}>
              <div className="step-title">
                <span className="step-index mono" aria-hidden="true">0{index + 1}</span>
                <h3>{title}</h3>
                <Status status={status} />
              </div>
              <div className="step-meta mono">
                {gate && <span>Gate {gate} <Status status={gateStatus} /></span>}
                {stage?.duration_ms !== null && stage?.duration_ms !== undefined && <span>{stage.duration_ms} ms</span>}
                {!gate && <span>Cell evidence</span>}
              </div>
            </li>
          );
        })}
      </ol>
      {connection === "reconnecting" && active && <p className="connection-note">Reconnecting to pipeline events. Run status still refreshes.</p>}
      {error && <p role="alert" className="error-banner">{error}</p>}
    </section>
  );
}
