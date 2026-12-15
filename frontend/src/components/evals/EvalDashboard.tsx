"use client";

import type { EvalReport, Rate } from "@/lib/api";
import { label, number } from "@/lib/formatting";
import { Status } from "@/components/ui/Status";

function formatRate(rate: Rate | undefined) {
  if (!rate) return "Unavailable";
  if (rate.value === null || rate.value === undefined) {
    return `Unavailable (${rate.numerator}/${rate.denominator})`;
  }
  return `${(rate.value * 100).toFixed(1)}% (${rate.numerator}/${rate.denominator})`;
}

export function EvalDashboard({
  status,
  report,
  error,
  onReload,
}: {
  status: "loading" | "ready" | "unavailable" | "error";
  report: EvalReport | null;
  error: string | null;
  onReload: () => void;
}) {
  if (status === "loading") {
    return (
      <section className="panel">
        <p className="form-hint">Loading evaluation report…</p>
      </section>
    );
  }

  if (status === "error") {
    return (
      <section className="panel">
        <p className="error-banner" role="alert">
          {error} <button type="button" className="text-button" onClick={onReload}>Retry</button>
        </p>
      </section>
    );
  }

  if (status === "unavailable" || !report) {
    return (
      <section className="panel" aria-labelledby="evals-empty-title">
        <header className="panel-heading">
          <h1 id="evals-empty-title">Evaluations</h1>
          <Status status="unavailable" />
        </header>
        <p className="form-hint">
          No published evaluation report was found in <code className="mono">evals/results/</code>. Run{" "}
          <code className="mono">python scripts/run_evals.py --dry-run</code> to generate a validated offline report.
        </p>
      </section>
    );
  }

  const { manifest, ablations, fault_injection, calibration } = report;
  const metrics = Array.from(new Set(ablations.flatMap((row) => Object.keys(row.metrics))));

  return (
    <div className="flex flex-col gap-4">
      <section className="panel" aria-labelledby="evals-provenance-title">
        <header className="panel-heading">
          <div className="flex flex-wrap items-center gap-2">
            <h1 id="evals-provenance-title">Evaluations</h1>
            <Status status={manifest.mode === "live" ? "verified" : "warning"} />
            <span className="text-xs font-medium">
              {manifest.mode === "fixture"
                ? "Synthetic fixture dry-run (offline validation)"
                : "Live provider evaluation"}
            </span>
          </div>
          <button type="button" className="button" onClick={onReload}>Refresh</button>
        </header>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
          <div>
            <span className="text-[var(--text-muted)]">Run ID: </span>
            <span className="mono">{manifest.run_id}</span>
          </div>
          <div>
            <span className="text-[var(--text-muted)]">Provider / Model: </span>
            <span className="mono">{manifest.provider} / {manifest.model}</span>
          </div>
          <div>
            <span className="text-[var(--text-muted)]">Golden cases: </span>
            <span className="mono">{number(manifest.cases)}</span>
          </div>
          <div>
            <span className="text-[var(--text-muted)]">Finished: </span>
            <span className="mono">{manifest.finished_at}</span>
          </div>
          <div className="md:col-span-2">
            <span className="text-[var(--text-muted)]">Dataset SHA-256: </span>
            <span className="mono">{manifest.dataset_sha256}</span>
          </div>
        </div>
      </section>

      <section className="panel" aria-labelledby="ablation-title">
        <header className="panel-heading">
          <h2 id="ablation-title">Four-way ablation</h2>
        </header>
        <div className="overflow-x-auto">
          <table className="data-table">
            <thead>
              <tr>
                <th>Metric</th>
                {ablations.map((row) => (
                  <th key={row.name} className="mono">{row.name}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {metrics.map((metric) => (
                <tr key={metric}>
                  <td>{label(metric)}</td>
                  {ablations.map((row) => (
                    <td key={`${row.name}-${metric}`} className="mono">
                      {formatRate(row.metrics[metric])}
                    </td>
                  ))}
                </tr>
              ))}
              <tr>
                <td>Mean latency (ms)</td>
                {ablations.map((row) => (
                  <td key={`${row.name}-lat`} className="mono">{row.mean_latency_ms.toFixed(2)}</td>
                ))}
              </tr>
              <tr>
                <td>Tokens</td>
                {ablations.map((row) => (
                  <td key={`${row.name}-tok`} className="mono">
                    {row.tokens !== null && row.tokens !== undefined ? number(row.tokens) : "Unavailable"}
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel" aria-labelledby="cecr-title">
        <header className="panel-heading">
          <h2 id="cecr-title">Cascading error containment (CECR)</h2>
          <span className="mono text-sm font-semibold">
            Overall CECR: {formatRate(fault_injection.overall_cecr)}
          </span>
        </header>
        <div className="overflow-x-auto">
          <table className="data-table">
            <thead>
              <tr>
                <th>Fault class</th>
                <th>Repaired</th>
                <th>Quarantined</th>
                <th>Escaped</th>
                <th>Inconclusive</th>
                <th>Inapplicable</th>
                <th>CECR</th>
              </tr>
            </thead>
            <tbody>
              {fault_injection.classes.map((row) => (
                <tr key={row.fault}>
                  <td className="mono">{row.fault}</td>
                  <td className="mono">{row.repaired}</td>
                  <td className="mono">{row.quarantined}</td>
                  <td className="mono">{row.escaped}</td>
                  <td className="mono">{row.inconclusive}</td>
                  <td className="mono">{row.inapplicable}</td>
                  <td className="mono">{formatRate(row.cecr)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel" aria-labelledby="calibration-title">
        <header className="panel-heading">
          <h2 id="calibration-title">Judge calibration</h2>
          <span className="text-xs text-[var(--text-muted)]">
            Synthetic fixtures are reported separately from authentic human labels
          </span>
        </header>
        <div className="overflow-x-auto">
          <table className="data-table">
            <thead>
              <tr>
                <th>Dimension</th>
                <th>Human labels (Cohen&apos;s κ)</th>
                <th>Synthetic calibration fixtures (Cohen&apos;s κ)</th>
              </tr>
            </thead>
            <tbody>
              {calibration.dimensions.map((row) => (
                <tr key={row.dimension}>
                  <td className="mono">{row.dimension}</td>
                  <td className="mono">
                    {row.human.kappa !== null && row.human.kappa !== undefined
                      ? `${row.human.kappa.toFixed(3)} (${row.human.pairs} pairs)`
                      : row.human.reason ?? "Unavailable"}
                  </td>
                  <td className="mono">
                    {row.synthetic_fixture.kappa !== null && row.synthetic_fixture.kappa !== undefined
                      ? `${row.synthetic_fixture.kappa.toFixed(3)} (${row.synthetic_fixture.pairs} pairs)`
                      : row.synthetic_fixture.reason ?? "Unavailable"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
