"use client";

import type { Run } from "@/lib/api";
import { cellLabel, number } from "@/lib/formatting";
import { Status } from "@/components/ui/Status";

export function VerifiedRunPanel({ run }: { run: Run }) {
  const simulation = run.simulation;
  const patches = run.patches ?? [];
  const findings = run.findings ?? [];

  return (
    <div className="flex flex-col gap-4">
      {patches.length > 0 && (
        <section className="panel" aria-labelledby="repair-history-title">
          <header className="panel-heading">
            <h2 id="repair-history-title">Bounded repair history ({patches.length})</h2>
          </header>
          <ul className="list-none m-0 p-0 flex flex-col gap-2">
            {patches.map((attempt) => (
              <li
                key={attempt.iteration}
                className="border border-[var(--border)] rounded-md p-3 bg-[var(--surface-muted)] text-sm"
              >
                <div className="flex items-center gap-2">
                  <span className="mono text-xs font-semibold">Attempt {attempt.iteration}</span>
                  <Status status={attempt.status} />
                </div>
                {attempt.patch && (
                  <p className="m-0 mt-1 text-sm">{attempt.patch.rationale}</p>
                )}
                {attempt.reason && <p className="m-0 mt-1 text-xs text-[var(--error)]">{attempt.reason}</p>}
              </li>
            ))}
          </ul>
        </section>
      )}

      {findings.length > 0 && (
        <section className="panel" aria-labelledby="findings-title">
          <header className="panel-heading">
            <h2 id="findings-title">Verified findings ({findings.length})</h2>
            <span className="text-xs text-[var(--text-muted)]">Numerically grounded against completed respondent cells</span>
          </header>
          <ul className="list-none m-0 p-0 flex flex-col gap-2">
            {findings.map((finding, index) => (
              <li
                key={index}
                className="border border-[var(--border)] rounded-md p-3 bg-[var(--surface-muted)] flex flex-col gap-1"
              >
                <p className="m-0 text-sm font-medium">{finding.text}</p>
                <div className="flex flex-wrap gap-2 text-xs mono text-[var(--text-muted)]">
                  <span>{finding.claim.metric}: {finding.claim.value}</span>
                  {finding.cell_ids.map((id) => (
                    <span key={id} className="px-1.5 py-0.5 rounded bg-white border border-[var(--border)]">
                      {cellLabel(id)}
                    </span>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {simulation && (
        <section className="panel" aria-labelledby="simulation-title">
          <header className="panel-heading">
            <h2 id="simulation-title">Synthetic QA summary</h2>
            <span className="mono text-xs text-[var(--text-muted)]">
              Seed {simulation.config.seed} · {number(simulation.config.n)} attempts ·{" "}
              {simulation.conservation.ok ? "Conservation passed" : "Conservation violation"}
            </span>
          </header>
          <div className="flex flex-wrap gap-3 text-sm">
            {Object.entries(simulation.outcomes).map(([outcome, count]) => (
              <div key={outcome} className="border border-[var(--border)] rounded-md px-3 py-2 bg-[var(--surface-muted)]">
                <div className="text-xs text-[var(--text-muted)]">{outcome.replaceAll("_", " ")}</div>
                <div className="mono font-semibold text-base">{number(count)}</div>
              </div>
            ))}
            <div className="border border-[var(--border)] rounded-md px-3 py-2 bg-[var(--surface-muted)]">
              <div className="text-xs text-[var(--text-muted)]">Branch coverage</div>
              <div className="mono font-semibold text-base">
                {simulation.coverage.observed.length}/{simulation.coverage.reachable.length}
              </div>
            </div>
          </div>
          {simulation.quotas.length > 0 && (
            <table className="data-table">
              <thead>
                <tr>
                  <th>Quota</th>
                  <th>Target</th>
                  <th>Filled</th>
                  <th>Excluded (full)</th>
                </tr>
              </thead>
              <tbody>
                {simulation.quotas.map((q) => (
                  <tr key={q.quota_id}>
                    <td className="mono">{q.quota_id}</td>
                    <td className="mono">{number(q.target)}</td>
                    <td className="mono">{number(q.occupied)}</td>
                    <td className="mono">{number(q.excluded)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {run.formir && (
        <section className="panel" aria-labelledby="verified-formir-title">
          <header className="panel-heading">
            <h2 id="verified-formir-title">Verified FormIR</h2>
          </header>
          <pre className="mono text-xs p-3 rounded-md border border-[var(--border)] bg-[#fbfcfd] overflow-x-auto m-0">
            {run.formir}
          </pre>
        </section>
      )}
    </div>
  );
}
