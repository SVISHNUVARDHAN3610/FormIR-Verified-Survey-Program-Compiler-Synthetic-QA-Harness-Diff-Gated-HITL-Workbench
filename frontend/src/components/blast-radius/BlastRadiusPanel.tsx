"use client";

import { useState } from "react";
import type { BlastRadius } from "@/lib/api";
import { cellLabel, number, signed } from "@/lib/formatting";

function pctDelta(before: number, after: number): string {
  if (before === 0) return after === 0 ? "0%" : "—";
  return `${signed(((after - before) / before) * 100)}%`;
}

export function BlastRadiusPanel({ impact }: { impact: BlastRadius | null }) {
  const [tab, setTab] = useState<"bases" | "cfg" | "quotas">("bases");

  return (
    <section className="panel" aria-labelledby="blast-radius-title">
      <header className="panel-heading">
        <div>
          <h2 id="blast-radius-title">Blast radius</h2>
          {impact && (
            <span className="text-xs text-[var(--text-muted)] mono">
              Seed {impact.config.seed} · {number(impact.config.n)} attempts
            </span>
          )}
        </div>
        <div className="tab-row" role="group" aria-label="Blast radius views">
          <button type="button" className="tab-button" aria-pressed={tab === "bases"} onClick={() => setTab("bases")}>
            Synthetic bases
          </button>
          <button type="button" className="tab-button" aria-pressed={tab === "cfg"} onClick={() => setTab("cfg")}>
            CFG changes
          </button>
          <button type="button" className="tab-button" aria-pressed={tab === "quotas"} onClick={() => setTab("quotas")}>
            Quotas
          </button>
        </div>
      </header>

      {!impact && (
        <p className="form-hint">Verify a candidate revision to compute structural, quota, and base-size deltas.</p>
      )}

      {impact && impact.unavailable.length > 0 && (
        <div className="warning-banner" role="status">
          <strong>VM comparison unavailable:</strong> {impact.unavailable.join(" · ")}
        </div>
      )}

      {impact && tab === "bases" && (
        <div className="flex flex-col gap-3">
          {impact.question_bases === null && impact.cell_bases === null ? (
            <p className="form-hint">Synthetic base deltas will appear once both baseline and candidate pass verification.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Question / Cell</th>
                    <th>Before</th>
                    <th>After</th>
                    <th>Delta</th>
                    <th>% Delta</th>
                  </tr>
                </thead>
                <tbody>
                  {(impact.question_bases ?? []).map((row) => (
                    <tr key={`q-${row.id}`}>
                      <td className="mono">{row.id} (question base)</td>
                      <td className="mono">{number(row.before)}</td>
                      <td className="mono">{number(row.after)}</td>
                      <td className="mono">{signed(row.delta)}</td>
                      <td className="mono">{pctDelta(row.before, row.after)}</td>
                    </tr>
                  ))}
                  {(impact.cell_bases ?? []).map((row) => (
                    <tr key={`cb-${row.id}`}>
                      <td className="mono">{cellLabel(row.id)} (base)</td>
                      <td className="mono">{number(row.before)}</td>
                      <td className="mono">{number(row.after)}</td>
                      <td className="mono">{signed(row.delta)}</td>
                      <td className="mono">{pctDelta(row.before, row.after)}</td>
                    </tr>
                  ))}
                  {(impact.cell_counts ?? []).map((row) => (
                    <tr key={`cc-${row.id}`}>
                      <td className="mono">{cellLabel(row.id)} (count)</td>
                      <td className="mono">{number(row.before)}</td>
                      <td className="mono">{number(row.after)}</td>
                      <td className="mono">{signed(row.delta)}</td>
                      <td className="mono">{pctDelta(row.before, row.after)}</td>
                    </tr>
                  ))}
                  {(impact.question_bases ?? []).length === 0
                    && (impact.cell_bases ?? []).length === 0
                    && (impact.cell_counts ?? []).length === 0 && (
                      <tr>
                        <td colSpan={5} className="text-[var(--text-muted)]">
                          No synthetic base or count differences between baseline and candidate.
                        </td>
                      </tr>
                    )}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {impact && tab === "cfg" && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-sm">
          <div className="border border-[var(--border)] rounded-md p-3">
            <h3 className="m-0 text-xs font-semibold uppercase text-[var(--success)]">Added edges ({impact.cfg_added.length})</h3>
            {impact.cfg_added.length === 0 ? (
              <p className="form-hint mt-1">None</p>
            ) : (
              <ul className="mono text-xs mt-1.5 pl-4">
                {impact.cfg_added.map(([src, dst, label]) => (
                  <li key={`${src}-${dst}-${label}`}>{src} → {dst} ({label})</li>
                ))}
              </ul>
            )}
          </div>
          <div className="border border-[var(--border)] rounded-md p-3">
            <h3 className="m-0 text-xs font-semibold uppercase text-[var(--error)]">Removed edges ({impact.cfg_removed.length})</h3>
            {impact.cfg_removed.length === 0 ? (
              <p className="form-hint mt-1">None</p>
            ) : (
              <ul className="mono text-xs mt-1.5 pl-4">
                {impact.cfg_removed.map(([src, dst, label]) => (
                  <li key={`${src}-${dst}-${label}`}>{src} → {dst} ({label})</li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      {impact && tab === "quotas" && (
        <div>
          {impact.quota_changes.length === 0 ? (
            <p className="form-hint">No quota satisfiability transitions.</p>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th>Quota</th>
                  <th>Before</th>
                  <th>After</th>
                </tr>
              </thead>
              <tbody>
                {impact.quota_changes.map((q) => (
                  <tr key={q.quota_id}>
                    <td className="mono">{q.quota_id}</td>
                    <td className="mono">{q.before ?? "absent"}</td>
                    <td className="mono">{q.after ?? "absent"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </section>
  );
}
