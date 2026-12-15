import type { components } from "@/types/api.generated";

type Models = components["schemas"];
export type Demo = Models["DemoResponse"];
export type Run = Models["Run"];
export type TraceEvent = Models["TraceEvent"];
export type Diagnostic = Models["Diagnostic"];
export type SpecNode = Models["SpecNode"];
export type Ambiguity = Models["Ambiguity"];
export type SourceSpan = Models["SourceSpan"];
export type Proposal = Models["ProposalDetail"];
export type BlastRadius = Models["BlastRadiusReport"];
export type CompileInput = Models["CompileRequest"];
export type CompileResult = Models["CompileResponse"];
export type EvalReport = Models["EvalReport"];
export type Rate = Models["Rate"];
export type Health = Models["HealthResponse"];

const API_BASE = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly diagnostics: Diagnostic[] = [],
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export function apiUrl(path: string): string {
  return API_BASE + path;
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(apiUrl(path), { cache: "no-store", ...options });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as Models["ErrorResponse"] | null;
    throw new ApiError(
      typeof body?.detail === "string" ? body.detail : `API request failed (HTTP ${response.status})`,
      response.status,
      body?.diagnostics ?? [],
    );
  }
  return response.json() as Promise<T>;
}

function post<T>(path: string, body: object): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function proposalPath(id: string) {
  return `/proposals/${encodeURIComponent(id)}`;
}

export const api = {
  health: (signal?: AbortSignal) => request<Health>("/health", { signal }),
  demos: (signal?: AbortSignal) => request<Demo[]>("/demos", { signal }),
  compile: (input: CompileInput) => post<CompileResult>("/compile", input),
  run: (id: string, signal?: AbortSignal) => request<Run>(`/runs/${encodeURIComponent(id)}`, { signal }),
  proposals: (signal?: AbortSignal) => request<Models["ProposalPage"]>("/proposals", { signal }),
  proposal: (id: string, signal?: AbortSignal) => request<Proposal>(proposalPath(id), { signal }),
  blastRadius: (id: string, signal?: AbortSignal) => request<BlastRadius>(`${proposalPath(id)}/blast-radius`, { signal }),
  verify: (id: string, revision: number, editedIr: string) =>
    post<Models["VerifyResponse"]>(`${proposalPath(id)}/verify`, {
      expected_revision: revision, edited_ir: editedIr,
    }),
  approve: (id: string, revision: number, editedIr: string) =>
    post<Proposal>(`${proposalPath(id)}/approve`, {
      expected_revision: revision, edited_ir: editedIr,
    }),
  reject: (id: string, revision: number, reason: string) =>
    post<Proposal>(`${proposalPath(id)}/reject`, { expected_revision: revision, reason }),
  latestEval: (signal?: AbortSignal) => request<Models["EvalResponse"]>("/evals/latest", { signal }),
};

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.status === 409
      ? `${error.message} Reload the proposal for its current revision.`
      : error.message;
  }
  return "Could not reach the FormIR API. Check the backend and try again.";
}
