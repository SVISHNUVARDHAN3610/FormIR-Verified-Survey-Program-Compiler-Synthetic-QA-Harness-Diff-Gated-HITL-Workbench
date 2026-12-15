import type { Ambiguity, SpecNode } from "./api";

export interface SourceRange {
  id: string;
  start: number;
  end: number;
  kind: string;
}

/** Python offsets count Unicode code points. JS slices count UTF-16 code units. */
export function sourceRanges(
  text: string, nodes: readonly SpecNode[], ambiguities: readonly Ambiguity[],
): SourceRange[] {
  const offsets = [0];
  let cursor = 0;
  for (const point of text) {
    cursor += point.length;
    offsets.push(cursor);
  }
  const ranges: SourceRange[] = [];
  const attach = (id: string, kind: string, start?: number, end?: number) => {
    if (start === undefined || end === undefined || start < 0 || start >= end || end >= offsets.length) return;
    ranges.push({ id, kind, start: offsets[start], end: offsets[end] });
  };
  for (const node of nodes) {
    attach(node.id, node.kind, node.span?.start_offset, node.span?.end_offset);
  }
  for (const ambiguity of ambiguities) {
    attach(ambiguity.node_id, "ambiguity", ambiguity.span?.start_offset, ambiguity.span?.end_offset);
  }
  return ranges.sort((a, b) => a.start - b.start || a.end - b.end);
}
