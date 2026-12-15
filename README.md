# FormIR — Verified Survey Program Compiler, Synthetic QA Harness & Diff-Gated HITL Workbench

FormIR compiles natural-language survey specifications into a typed, verifiable intermediate representation (`FormIR`), checks structural and logical invariants with a CFG + Z3 SMT verifier, executes deterministic seeded synthetic respondent populations, grounds quantitative findings in verified crosstab cells, and routes ambiguous or unrepairable programs through a diff-gated Human-in-the-Loop (HITL) review workbench.

**Architectural principle:** LLMs propose interpretations, programs, repairs, and findings. Deterministic software verifies their correctness and controls whether they can advance.

---

## Architecture & Pipeline

```text
Raw questionnaire
        │
        ▼
Stage 1 ── Spec Decomposer
        │
     Gate 1 ── Source anchoring and completeness (H01–H02)
        │
        ▼
Stage 2 ── FormIR Compiler ◄── Skills + bounded repair (<= 3 iterations)
        │
     Gate 2 ── AST + CFG + Z3 + Linter (E01–E10, H03–H04)
        │                      │
        │                      └── HITL quarantine (SQLite proposal + blast radius)
        ▼
Stage 3 ── Synthetic VM + Cross-tabs
        │
     Gate 3 ── Base conservation + pipe verification (H05)
        │                      │
        │                      └── HITL quarantine
        ▼
Stage 4 ── Grounded Findings
        │
        ▼
Deterministic numeric verification (H07)
        │
        ▼
Verified run + evidence + review history
```

The DSL parser, linter, Z3 solver, and synthetic VM (`backend/formir/dsl`, `linter`, `vm`) have no dependency on FastAPI, LLM SDKs, Langfuse, or the Next.js frontend. Both the CLI and the HTTP API invoke the same underlying Python modules.

---

## Local Setup

### Prerequisites

- Python 3.11+ (tested on Python 3.13)
- Node.js 22+ and npm

### 1. Backend

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.lock
pip install --no-deps -e .\backend
```

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.lock
pip install --no-deps -e ./backend
```

### 2. Frontend

```bash
cd frontend
npm ci
```

Copy `frontend/.env.example` to `frontend/.env.local` if you need a non-default backend URL (defaults to `http://127.0.0.1:8000`).

### 3. Run Locally

Terminal 1 (FastAPI backend):

```bash
uvicorn formir.api.main:app --host 127.0.0.1 --port 8000
```

Terminal 2 (Next.js workbench):

```bash
cd frontend
npm run dev
```

Open `http://127.0.0.1:3000` for the HITL Workbench and `http://127.0.0.1:3000/evals` for the Evaluation Dashboard.

---

## Environment Variables & Execution Modes

Configuration is loaded from process environment variables with fallback to `local.env` (never tracked in Git). Process environment variables always take precedence. See `.env.example` for the template.

| Variable | Purpose |
|---|---|
| `LLM_PROVIDER` | `openai`, `anthropic`, or `openai_compatible` for live free-text compilation |
| `LLM_MODEL` | Model identifier for the configured provider |
| `LLM_BASE_URL` | Base URL for `openai_compatible` (or optional custom gateway/proxy for `openai`/`anthropic`), starting with `http://` or `https://` |
| `LLM_API_KEY` | API key for `openai_compatible` (falls back to `OPENAI_API_KEY`; use e.g. `local` or `ollama` for unauthenticated local servers) |
| `OPENAI_API_KEY` | OpenAI API key (backend only) |
| `ANTHROPIC_API_KEY` | Anthropic API key (backend only) |
| `LANGFUSE_PUBLIC_KEY` | Optional Langfuse public key |
| `LANGFUSE_SECRET_KEY` | Optional Langfuse secret key |
| `LANGFUSE_HOST` | Optional Langfuse base URL |
| `FORMIR_CORS_ORIGINS` | Comma-separated allowed browser origins (defaults to `http://127.0.0.1:3000,http://localhost:3000`) |
| `FORMIR_STATE_DIR` | Override runtime directory for SQLite DB, traces, and promoted regressions |

### Offline vs. Live Modes

- **Offline mode (no API keys required):** Direct `FormIR` compilation, the three deterministic demos (`clean`, `lint_repaired`, `ambiguous_quarantined`), CLI linting/formatting/simulation, SQLite HITL review/blast-radius verification, and `--dry-run` evaluations all run without network calls or provider credentials.
- **Live mode:** Submitting free-text `raw_spec` questionnaires uses `OpenAIProvider`, `AnthropicProvider`, or `OpenAICompatibleProvider` with strict Pydantic structured outputs (falling back to Chat Completions JSON mode when an OpenAI-compatible server rejects schema `response_format`). Missing credentials produce a sanitized configuration error (`H06_PROVIDER`) without exposing environment secrets.
- **Observability:** When Langfuse credentials are configured, stage metadata is exported to Langfuse while source text and outputs remain local. Missing credentials or Langfuse export failures automatically fall back to redacted local JSONL artifacts under `traces/`.

Example `openai_compatible` configurations in `local.env`:

```env
# OpenRouter
LLM_PROVIDER=openai_compatible
LLM_MODEL=anthropic/claude-3.5-sonnet
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_API_KEY=your-openrouter-key

# Google Gemini (OpenAI-compatible endpoint)
LLM_PROVIDER=openai_compatible
LLM_MODEL=gemini-2.5-flash
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
LLM_API_KEY=your-gemini-api-key

# Local Ollama
LLM_PROVIDER=openai_compatible
LLM_MODEL=llama3.1
LLM_BASE_URL=http://127.0.0.1:11434/v1
LLM_API_KEY=ollama
```

---

## FormIR Language Example

```formir
survey "Brand Awareness Study" {
  q Q1 single "What is your age group?" {
    1 "Under 18"
    2 "18–34"
    3 "35–54"
    4 "55+"
  }

  terminate_if Q1 == 1

  q Q2 multi(1, 3) "Which brands do you use?" {
    1 "Alpha"
    2 "Beta"
    3 "Gamma"
    99 "None of the above" @exclusive
  }

  q Q3 single "Which selected brand is your favorite?" {
    options_from Q2.selected
  }
  show_if not (Q2 contains 99)

  loop b over top(2, Q2.selected) {
    q Q4 numeric(1..10) "Rate ${b.label}"
  }

  quota Adults {
    match Q1 in [2, 3, 4]
    target 500
    on_full terminate
  }

  banner AgeGroup {
    cut Younger when Q1 == 2
    cut Older when Q1 in [3, 4]
  }
}
```

Round-trip canonicalization invariant: `parse(serialize(parse(source))) ≡ parse(source)` (semantic equality excluding regenerated spans).

---

## Static & Z3 Lint Rules (`E01`–`E10`)

| Code | Description |
|---|---|
| `E01_SYNTAX` | Converts Lark grammar/tokenization failures into located diagnostics |
| `E02_UNDEF_REF` | Detects undefined question IDs, option codes, and grid references |
| `E03_FORWARD_PIPE` | Flags pipes, `options_from`, or conditions referencing questions not guaranteed to precede use |
| `E04_UNREACHABLE_NODE` | Uses Z3 satisfiability over accumulated path and `show_if` predicates to prove unreachability |
| `E05_PIPE_EMPTY_RISK` | Finds a reachable Z3 witness where a piped or masked source selection can be empty or unanswered |
| `E06_LOOP_SCOPE_LEAK` | Enforces lexical scoping for loop iteration variables |
| `E07_UNBOUNDED_LOOP` | Requires an explicit finite bound (`top(k, ...)` or `max_iter`) on selection loops |
| `E08_QUOTA_UNSAT` | Proves quota eligibility contradicts answer domains or upstream termination/skip constraints |
| `E09_EXCLUSIVE_CONFLICT` | Validates `@exclusive` annotations, recognized none-options, and multi-select minimum bounds |
| `E10_BASE_DRIFT` | Verifies each reporting banner cut has a reachable, quota-admissible completion path |

Additional harness diagnostics cover Gate 1–3 and numeric verification (`H01_SOURCE_MISSING`, `H02_SOURCE_ANCHOR`, `H03_COMPILER_ANCHOR`, `H04_AMBIGUOUS`, `H05_CONSERVATION`, `H06_PROVIDER`, `H07_NUMERIC_GROUNDING`). Solver timeouts or `unknown` results remain inconclusive and block verification rather than claiming a proof.

---

## Synthetic QA & Conservation Semantics

- Seeded execution defaults to `n = 1000` respondent attempts (`seed = 42`), combining Z3-generated branch/boundary witnesses with deterministic pseudo-random sampling.
- **Reporting bases:** Crosstab denominators include **completed respondents only**, while attempt outcomes (`completed`, `screened_out`, `quota_full`) are audited separately.
- **Quota accounting:** Reservations commit deterministically for completed respondents; matching respondents arriving after target saturation exit as `quota_full`.
- **Loop & multi-select bases:** Question-level bases are tracked separately from loop-iteration bases, and multi-select option percentages use eligible respondent bases without forcing sums to 100%.
- **Blast radius:** Compares baseline and candidate FormIR on the same seeded cohort to report CFG edge diffs, quota SAT/UNSAT transitions, and exact synthetic base/count deltas (or explicit `unavailable` reasons when a side is invalid).

---

## HITL Approval Workflow

1. Runs blocked at Gate 1, Gate 2 (e.g., `H04_AMBIGUOUS`), or Gate 3 enter `quarantined` status and persist a `pending` proposal in SQLite (`data/formir.db` with WAL and foreign keys).
2. Reviewers inspect line-numbered raw specs with verbatim span highlighting, ambiguity callouts, split/unified FormIR diffs, inline diagnostics, Z3 counterexamples, and blast-radius deltas.
3. **Edit & Re-Verify** (`POST /proposals/{id}/verify`) runs full lint, Z3, VM simulation, and Gate 3 conservation on the edited candidate, storing an immutable revision. Editing invalidates prior verification and disables **Approve & Apply**.
4. **Approve & Apply** (`POST /proposals/{id}/approve`) enforces optimistic concurrency (`expected_revision`, returning `409` on stale revisions) and re-verifies server-side before atomically committing the decision and updating the run to `verified` (`422` if invalid).
5. **Reject & Promote** (`POST /proposals/{id}/reject`) records the rejection reason and promotes a reduced, redacted regression case (`evals/regressions/REG_*.yaml`) plus a reviewable Markdown skill patch draft (`evals/skill_patches/REG_*.md`).

---

## Evaluation Methodology, CECR & Calibration

- **Golden Dataset (`evals/golden/`):** 40 YAML cases (10 per tier across basic skips, piping/loops/grids, interacting quotas/base traps, and genuine ambiguities).
- **Four-Way Ablation:** `raw_llm` → `+skills` → `+lint_repair` → `+stage_gates`, measuring parse rate, semantic verification, invariant pass rate, crosstab accuracy, ambiguity precision/recall, repair minimality, and numeric grounding.
- **Cascading Error Containment Rate (CECR):** Injects 4 controlled faults (`dropped_screener`, `wrong_option_code`, `empty_pipe`, `contradictory_quota`):

```text
       Detected and contained injected faults
CECR = ───────────────────────────────────────
       Successfully injected applicable faults
```

- **Judge Calibration (`evals/human_labels.jsonl`):** Computes Cohen's κ across `spec_fidelity`, `ambiguity_escalation`, `patch_minimality`, and `numeric_grounding`. The 20 seed records in `evals/human_labels.jsonl` are explicitly tagged `label_source: synthetic_fixture` to exercise calibration code and are strictly excluded from authentic human-agreement reporting.

<!-- FORMIR_EVAL_RESULTS_START -->
No live evaluation results have been generated yet.
<!-- FORMIR_EVAL_RESULTS_END -->

---

## CLI Reference

```bash
formir lint path/to/survey.formir          # Emit JSON diagnostics (exit 1 on error)
formir-lint path/to/survey.formir          # Standalone lint entry point
formir format path/to/survey.formir        # Canonicalize FormIR
formir simulate path/to/survey.formir --seed 42 --n 1000
formir promote-failure <trace_id>          # Reduce & promote a failed/quarantined trace
```

Helper scripts:

```bash
python scripts/generate_schemas.py         # Regenerate evals/schemas/*.json
python scripts/generate_api_types.py       # Export OpenAPI & generate frontend/src/types/api.generated.ts
python scripts/run_evals.py --dry-run      # Run offline fixture evaluation & publish evals/results/<run_id>/
python scripts/update_readme_results.py    # Update live benchmark section after provenance validation
python scripts/smoke_test.py               # Run end-to-end offline API & persistence smoke test
```

---

## Testing & Deployment

### Verification Commands

```bash
# Backend suite (DSL, linter/Z3, VM, harness, tracing, evals, API, smoke)
pytest backend/tests -q

# Offline evaluation dry-run
python scripts/run_evals.py --dry-run

# End-to-end offline API smoke test
python scripts/smoke_test.py

# Frontend checks & Playwright E2E
cd frontend
npm run lint
npm run typecheck
npm run build
npm run test:e2e
```

### Container & Cloud Deployment

- **Local Docker Compose:** `docker compose config && docker compose build && docker compose up` starts the FastAPI backend (`:8000`) and Next.js frontend (`:3000`) with a persistent volume for SQLite state and traces.
- **Render (Backend):** Configured via `render.yaml` using `Dockerfile` with a single instance, `/health` probe, and persistent disk at `/var/lib/formir`. Supply provider keys and `FORMIR_CORS_ORIGINS` as Render environment variables.
- **Vercel (Frontend):** Configured via `frontend/vercel.json`. Set `NEXT_PUBLIC_API_URL` in Vercel project settings to the deployed Render backend URL.

---

## Known Limitations

- Live provider evaluation tables are empty until real `OpenAI` or `Anthropic` credentials are supplied; offline runs use deterministic fixtures (`mode: "fixture"`).
- Authentic human judge calibration (`kappa` against `label_source: "human"`) reports `Unavailable` until human-scored labels are added to `evals/human_labels.jsonl`.
- SQLite persistence targets a single backend instance (`numInstances: 1` in `render.yaml`).

---

## Contributing

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request for local setup instructions, architecture boundaries, schema/API type generation (`scripts/generate_schemas.py` and `scripts/generate_api_types.py`), evaluation/calibration rules, and the pre-PR verification checklist.
