"use client";

import type { Diagnostic } from "@/lib/api";
import { Status } from "@/components/ui/Status";

export function DiagnosticList({
  diagnostics,
  title = "Diagnostics",
  onSelect,
}: {
  diagnostics: readonly Diagnostic[];
  title?: string;
  onSelect?: (diagnostic: Diagnostic) => void;
}) {
  if (diagnostics.length === 0) return null;
  return (
    <div className="flex flex-col gap-2" aria-label={title}>
      <h3 className="text-sm font-semibold m-0">{title} ({diagnostics.length})</h3>
      <ul className="list-none m-0 p-0 flex flex-col gap-2">
        {diagnostics.map((item, idx) => (
          <li
            key={`${item.code}-${item.node_id ?? "global"}-${idx}`}
            className="border border-[var(--border)] rounded-md p-2.5 bg-[var(--surface-muted)] flex flex-col gap-1.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <Status status={item.severity} />
                <span className="mono text-xs font-semibold">{item.code}</span>
                {item.node_id && <span className="mono text-xs text-[var(--text-muted)]">node {item.node_id}</span>}
                <span className="mono text-xs text-[var(--text-muted)]">L{item.line}:{item.col}</span>
              </div>
              {onSelect && (
                <button
                  type="button"
                  className="text-button text-xs"
                  onClick={() => onSelect(item)}
                >
                  Focus
                </button>
              )}
            </div>
            <p className="m-0 text-sm">{item.message}</p>
            {item.counterexample !== null && item.counterexample !== undefined && (
              <details className="text-xs">
                <summary className="cursor-pointer font-medium text-[var(--text-muted)]">
                  Solver &amp; verification evidence
                </summary>
                <pre className="mono mt-1.5 p-2 rounded bg-white border border-[var(--border)] overflow-x-auto m-0">
                  {JSON.stringify(item.counterexample, null, 2)}
                </pre>
              </details>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
