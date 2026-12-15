import { label } from "@/lib/formatting";

const tones: Record<string, string> = {
  running: "active",
  live: "active",
  verified: "success",
  passed: "success",
  approved: "success",
  ok: "success",
  promoted: "success",
  quarantined: "warning",
  reconnecting: "warning",
  warning: "warning",
  failed: "error",
  rejected: "error",
  error: "error",
  unavailable: "error",
};

export function Status({ status }: { status: string }) {
  return <span className={`status status-${tones[status] ?? "neutral"}`}>{label(status)}</span>;
}
