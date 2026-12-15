"use client";

import { useState } from "react";
import type { Diagnostic } from "@/lib/api";
import { lineDiff } from "@/lib/diff";
import { DiagnosticList } from "@/components/diagnostics/DiagnosticList";

export function DiffEditorPane({
  originalIr,
  editedIr,
  onChange,
  readOnly,
  dirty,
  diagnostics,
  onSelectDiagnostic,
}: {
  originalIr: string;
  editedIr: string;
  onChange: (value: string) => void;
  readOnly: boolean;
  dirty: boolean;
  diagnostics: readonly Diagnostic[];
  onSelectDiagnostic: (diagnostic: Diagnostic) => void;
}) {
  const [mode, setMode] = useState<"split" | "unified">("split");
  const rows = lineDiff(originalIr, editedIr);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h3 className="m-0 text-sm font-semibold uppercase tracking-wide text-[var(--text-muted)]">
            FormIR diff &amp; candidate
          </h3>
          {dirty && <span className="status status-warning">Edited — re-verification required</span>}
        </div>
        <div className="tab-row" role="group" aria-label="Diff layout">
          <button
            type="button"
            className="tab-button"
            aria-pressed={mode === "split"}
            onClick={() => setMode("split")}
          >
            Split
          </button>
          <button
            type="button"
            className="tab-button"
            aria-pressed={mode === "unified"}
            onClick={() => setMode("unified")}
          >
            Unified
          </button>
        </div>
      </div>

      <div className="border border-[var(--border)] rounded-md overflow-x-auto max-h-64 overflow-y-auto bg-white">
        {mode === "split" ? (
          <table className="diff-table" aria-label="Split FormIR diff">
            <thead>
              <tr className="bg-[var(--surface-muted)] text-[var(--text-muted)] text-xs">
                <th className="p-1 text-right w-10">#</th>
                <th className="p-1 text-left">Original</th>
                <th className="p-1 text-right w-10">#</th>
                <th className="p-1 text-left">Candidate</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr key={index}>
                  <td className="diff-num">{row.before?.number ?? ""}</td>
                  <td className={row.before?.kind === "removed" ? "diff-removed" : ""}>
                    {row.before?.text ?? ""}
                  </td>
                  <td className="diff-num">{row.after?.number ?? ""}</td>
                  <td className={row.after?.kind === "added" ? "diff-added" : ""}>
                    {row.after?.text ?? ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <table className="diff-table" aria-label="Unified FormIR diff">
            <tbody>
              {rows.flatMap((row, index) => {
                const items = [];
                if (row.before && row.before.kind === "removed") {
                  items.push(
                    <tr key={`${index}-b`} className="diff-removed">
                      <td className="diff-num">{row.before.number}</td>
                      <td className="diff-num">-</td>
                      <td>{row.before.text}</td>
                    </tr>,
                  );
                }
                if (row.after && row.after.kind === "added") {
                  items.push(
                    <tr key={`${index}-a`} className="diff-added">
                      <td className="diff-num">+</td>
                      <td className="diff-num">{row.after.number}</td>
                      <td>{row.after.text}</td>
                    </tr>,
                  );
                }
                if (row.before?.kind === "same" && row.after?.kind === "same") {
                  items.push(
                    <tr key={`${index}-s`}>
                      <td className="diff-num">{row.before.number}</td>
                      <td className="diff-num">{row.after.number}</td>
                      <td>{row.after.text}</td>
                    </tr>,
                  );
                }
                return items;
              })}
            </tbody>
          </table>
        )}
      </div>

      <label className="field">
        <span>Edit FormIR candidate</span>
        <textarea
          aria-label="Edit FormIR candidate"
          className="source-input mono"
          rows={11}
          spellCheck={false}
          readOnly={readOnly}
          value={editedIr}
          onChange={(event) => onChange(event.target.value)}
        />
      </label>

      <DiagnosticList
        diagnostics={diagnostics}
        title="Lint &amp; Z3 diagnostics"
        onSelect={onSelectDiagnostic}
      />
    </div>
  );
}
