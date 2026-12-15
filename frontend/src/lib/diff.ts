import { diffLines } from "diff";

type Kind = "same" | "added" | "removed";
export type DiffLine = { text: string; number: number; kind: Kind };
export type DiffRow = { before: DiffLine | null; after: DiffLine | null };

export function lineDiff(before: string, after: string): DiffRow[] {
  const rows: DiffRow[] = [];
  let left: DiffLine[] = [];
  let right: DiffLine[] = [];
  let firstLine = 1;
  let secondLine = 1;
  const flush = () => {
    for (let i = 0; i < Math.max(left.length, right.length); i++) {
      rows.push({ before: left[i] ?? null, after: right[i] ?? null });
    }
    left = [];
    right = [];
  };
  // The timeout bounds interactive work when both programs change extensively.
  const changes = diffLines(before, after, { ignoreNewlineAtEof: true, timeout: 125 }) ?? [
    { value: before, removed: true, added: false },
    { value: after, removed: false, added: true },
  ];
  for (const chunk of changes) {
    if (!chunk.added && !chunk.removed) flush();
    const lines = chunk.value.replace(/\r?\n$/, "").split(/\r?\n/);
    if (!chunk.value) continue;
    for (const text of lines) {
      if (chunk.removed) left.push({ text, number: firstLine++, kind: "removed" });
      else if (chunk.added) right.push({ text, number: secondLine++, kind: "added" });
      else {
        rows.push({
          before: { text, number: firstLine++, kind: "same" },
          after: { text, number: secondLine++, kind: "same" },
        });
      }
    }
  }
  flush();
  return rows;
}
