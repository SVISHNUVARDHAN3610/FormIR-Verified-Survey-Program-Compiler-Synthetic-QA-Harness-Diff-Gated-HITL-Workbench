# Contributing to FormIR

Thank you for contributing to FormIR. Every change should uphold the project's core principle: **LLMs propose interpretations, programs, repairs, and findings; deterministic software verifies their correctness and controls whether they can advance.**

---

## Development Setup

### Prerequisites

- Python 3.11+ (CI tests on Python 3.13)
- Node.js 22+ and npm

### Backend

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

> Note: Install `./backend` in editable mode (`-e`) during local development so `formir.paths.project_root()` resolves to the repository checkout rather than `site-packages`.

### Frontend

```bash
cd frontend
npm ci
npx playwright install chromium   # Required once for browser E2E tests (Linux/macOS/CI)
```

---

## Architecture & Code Boundaries

Keep module boundaries clean:

- **Compiler & Execution Core (`backend/formir/dsl`, `backend/formir/linter`, `backend/formir/vm`):** Must remain independent of FastAPI, LLM provider SDKs, Langfuse, and the frontend. Both the CLI and the API call the same Python services.
- **Verification Harness (`backend/formir/harness`):** Gates (`H01`–`H07`) and bounded AST patching (`<= 3` iterations) must remain deterministic; never bypass failed gates or report solver `unknown`/timeout results as proofs.
- **API & Generated Types (`backend/formir/api`, `frontend/src/types/api.generated.ts`):** When you modify Pydantic request/response schemas or routes, regenerate TypeScript contracts before committing:

```bash
python scripts/generate_api_types.py
```

- **Evaluation & Schema Contracts (`evals/schemas/`):** When you modify golden, human-label, or report models, regenerate JSON Schemas:

```bash
python scripts/generate_schemas.py
```

---

## Evaluations, Skills & Calibration Rules

- **Offline-first tests:** All unit, integration, API, smoke, evaluation dry-run, and Playwright E2E tests must pass offline without `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or `LANGFUSE_*` credentials.
- **Skills (`skills/*.md`):** Treat skill instructions as versioned compiler inputs. Use `formir promote-failure <trace_id>` (or HITL rejection) to draft regression cases (`evals/regressions/`) and candidate skill patches (`evals/skill_patches/`) for review rather than silently mutating active skills.
- **Calibration labels (`evals/human_labels.jsonl`):** Existing synthetic seed records are tagged `label_source: synthetic_fixture`. Never re-label synthetic fixtures as authentic human evaluations.
- **No fabricated benchmarks:** Never hand-edit live benchmark results inside `README.md`. Use `python scripts/update_readme_results.py` only with validated live evaluation reports.

---

## Secrets & Ignored Files

Never commit credentials or runtime state:

- Keep secrets strictly in `local.env` (gitignored) or deployment environment variables. Use `.env.example` and `frontend/.env.example` only for empty/non-secret placeholders.
- Keep `data/`, `traces/`, `evals/results/*`, `.venv/`, and `frontend/node_modules/` untracked.

---

## Pre-PR Verification Checklist

Run the same checks enforced by `.github/workflows/ci.yml` before opening or updating a pull request:

```bash
# 1. Backend tests (DSL, linter/Z3, VM, harness, evals, API, smoke)
pytest backend/tests -q

# 2. Offline evaluation dry-run (also seeds evals/results/ for the frontend E2E dashboard check)
python scripts/run_evals.py --dry-run

# 3. End-to-end offline API & persistence smoke test
python scripts/smoke_test.py
```

From `frontend/`:

```bash
npm run lint
npm run typecheck
npm run build
npm run test:e2e
```

---

## Pull Request Process

1. Branch from `main` using a descriptive branch name.
2. Keep commits focused with clear, imperative commit messages (e.g., `docs: add CONTRIBUTING.md and README note`).
3. Verify no secrets or local state files appear in `git status` or `git diff`.
4. Open a pull request against `main` summarizing what changed, why, and the verification commands run. Ensure all CI checks (`backend-and-evals` and `frontend-and-e2e`) pass before merging.

---

## License

By contributing to this repository, you agree that your contributions will be licensed under the [Apache License 2.0](LICENSE).
