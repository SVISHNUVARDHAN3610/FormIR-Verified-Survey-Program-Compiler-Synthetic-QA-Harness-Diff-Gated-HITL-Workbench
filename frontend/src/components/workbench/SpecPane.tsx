"use client";

import type { ReactNode } from "react";
import type { Ambiguity, SpecNode } from "@/lib/api";
import { sourceRanges, type SourceRange } from "@/lib/spans";

function renderLineWithRanges(
  lineText: string,
  lineStart: number,
  ranges: readonly SourceRange[],
  selectedId: string | null,
  onSelect: (id: string) => void,
): ReactNode {
  const lineEnd = lineStart + lineText.length;
  const overlapping = ranges.filter((r) => r.end > lineStart && r.start < lineEnd);
  if (overlapping.length === 0) return lineText || " ";
  const parts: ReactNode[] = [];
  let cursor = lineStart;
  for (const [idx, range] of overlapping.entries()) {
    const start = Math.max(range.start, cursor);
    const end = Math.min(range.end, lineEnd);
    if (end <= start) continue;
    if (start > cursor) {
      parts.push(lineText.slice(cursor - lineStart, start - lineStart));
    }
    const active = selectedId === range.id;
    const isAmbiguous = overlapping.some((other) => other.kind === "ambiguity" && other.start < end && other.end > start);
    const cls = isAmbiguous ? "span-ambiguity" : "span-highlight";
    parts.push(
      <mark
        key={`${range.kind}-${range.id}-${start}-${idx}`}
        className={`${cls} ${active ? "ring-2 ring-[var(--accent)]" : ""}`}
        onClick={() => onSelect(range.id)}
        title={`${range.kind}: ${range.id}`}
      >
        {lineText.slice(start - lineStart, end - lineStart)}
      </mark>,
    );
    cursor = end;
  }
  if (cursor < lineEnd) {
    parts.push(lineText.slice(cursor - lineStart));
  }
  return parts;
}

function splitLinesWithOffsets(source: string): Array<{ text: string; start: number }> {
  const result: Array<{ text: string; start: number }> = [];
  let offset = 0;
  for (const text of source.split(/\r?\n/)) {
    result.push({ text, start: offset });
    const nextNewline = source.indexOf("\n", offset);
    offset = nextNewline === -1 ? source.length : nextNewline + 1;
  }
  return result;
}

export function SpecPane({
  source,
  anchors,
  ambiguities,
  selectedId,
  onSelect,
}: {
  source: string;
  anchors: readonly SpecNode[];
  ambiguities: readonly Ambiguity[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const ranges = sourceRanges(source, anchors, ambiguities);
  const lines = splitLinesWithOffsets(source);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="m-0 text-sm font-semibold uppercase tracking-wide text-[var(--text-muted)]">
          Raw specification
        </h3>
        <span className="text-xs text-[var(--text-muted)]">{anchors.length} source anchors</span>
      </div>
      <div className="code-lines" role="region" aria-label="Line-numbered raw specification">
        {lines.map((entry, index) => (
          <div key={index} className="code-line">
            <span className="line-num">{index + 1}</span>
            <span>{renderLineWithRanges(entry.text, entry.start, ranges, selectedId, onSelect)}</span>
          </div>
        ))}
      </div>
      {ambiguities.length > 0 && (
        <div className="flex flex-col gap-2" aria-label="Ambiguity annotations">
          <h4 className="m-0 text-xs font-semibold uppercase tracking-wide text-[var(--warning)]">
            Ambiguity annotations ({ambiguities.length})
          </h4>
          {ambiguities.map((item) => (
            <div
              key={item.node_id}
              className={`border rounded-md p-2.5 bg-[#fffbeb] border-[#fcd34d] ${selectedId === item.node_id ? "ring-2 ring-[var(--accent)]" : ""}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="mono text-xs font-semibold text-[var(--warning)]">{item.node_id}</span>
                <button type="button" className="text-button text-xs" onClick={() => onSelect(item.node_id)}>
                  Highlight source
                </button>
              </div>
              <p className="m-0 mt-1 text-sm font-medium">{item.message}</p>
              <ul className="m-0 mt-1.5 pl-4 text-xs text-[var(--text-muted)]">
                {item.interpretations.map((interp) => (
                  <li key={interp}>{interp}</li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
