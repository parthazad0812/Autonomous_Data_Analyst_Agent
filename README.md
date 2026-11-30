# Autonomous Data Analyst Agent 🧠📊

An end-to-end, multi-agent AI platform that automates the entire data science lifecycle. Upload any dataset, and watch as a team of specialized AI agents collaborate to profile your data, generate hypotheses, run rigorous statistical tests, create visualizations, and synthesize a comprehensive analytical report.

## 🚀 Features

* **Multi-Agent Orchestration (LangGraph):** A robust state-machine backend featuring specialized agents (Orchestrator, Profiler, EDA, Statistician, Visualizer, and Reporter).
* **Automated Python Sandbox:** Agents write and execute Pandas, NumPy, and SciPy code in a secure environment to perform actual data analysis—not just LLM guesswork.
* **Premium Dark UI:** A stunning Next.js frontend featuring glassmorphism, dynamic animations, real-time WebSocket streaming, and a responsive dashboard.
* **Scalable Infrastructure:** Powered by FastAPI, PostgreSQL (metadata), Redis (caching), and MinIO (S3-compatible object storage for datasets and charts).
* **One-Click PDF Reports:** Instantly export generated markdown reports into beautifully styled PDFs using ReportLab.

## 🛠️ Tech Stack

* **Frontend:** Next.js (React), Tailwind CSS, Framer Motion, Lucide Icons
* **Backend:** Python, FastAPI, LangGraph, LangChain (Google Gemini Flash/Pro)
* **Infrastructure:** Docker, PostgreSQL, Redis, MinIO

## 🏁 Getting Started

### Prerequisites
* Docker & Docker Compose
* Node.js 18+
* Python 3.12+

### 1. Start Infrastructure
Run the following command to start PostgreSQL, Redis, and MinIO:
```bash
make up
```

### 2. Backend Setup
Create a `.env` file from the example and add your Gemini API key.
```bash
make install
make backend
```
*(The backend runs on http://localhost:8000)*

### 3. Frontend Setup
In a new terminal window:
```bash
make frontend
```
*(The frontend runs on http://localhost:3000)*

## 💡 How it Works
1. **Upload** a CSV dataset.
2. The **Orchestrator** plans the analysis.
3. The **Profiler** identifies schema, data quality, and distributions.
4. The **EDA** agent formulates hypotheses.
5. The **Statistician** validates hypotheses with rigorous statistical tests.
6. The **Visualizer** generates matplotlib/seaborn charts and saves them to MinIO.
7. The **Reporter** synthesizes all findings into a final, readable markdown report.

## 🎯 Directing the Analysis (requested methods)

You can name the exact charts, statistical tests and EDA techniques you want — in the goal text
("show a violin plot of salary by department and run a Mann-Whitney U test of salary by gender at 1%")
or in the optional **Charts / Statistical tests / EDA techniques** fields on the upload panel.

1. **Interpret** — at upload, a light LLM call (with a keyword fallback) turns each request into a structured
   *directive*: method, columns, grouping, target and parameters, from a fixed catalog of ~45 methods.
2. **Validate against your data** — column names are matched to real columns; column types, group counts and
   parameter ranges are checked. Invalid requests are rejected with a reason and, where possible, an alternative
   (e.g. *"a t-test compares exactly 2 groups, but `department` has 4 — use One-way ANOVA instead"*).
   Model-training requests (random forest, XGBoost, …) are out of scope and rejected.
3. **Review** — before *Start Pipeline*, the analysis page shows "Your requests, as understood"; you can edit
   and re-check them.
4. **Execute** — each agent receives only its own requests as a binding *REQUIRED ANALYSES* block and must tag
   each result with the request id, or explain why it could not be done. Scope is either *requested + standard
   analysis* (default) or *only what I requested* (agents without a request are skipped).
5. **Verify** — the executed code is inspected (method call, columns, parameter values) together with the output
   (tagged finding with the expected statistics, or a saved chart). A missing item gets exactly one repair attempt.
6. **Report** — a code-generated **Requested Analyses** table (fulfilled / partially fulfilled / unverified /
   not performed / failed / rejected, with results and reasons) is added to the report and PDF, and the report
   writer is told never to claim an unfulfilled request.

Uploads without method requests behave exactly as before: identical agent prompts and no extra LLM calls.

| Method | Path (prefix `/api/v1`) | Purpose |
|---|---|---|
| POST | `/upload` | optional `eda_methods`, `stat_tests`, `charts` (≤ 2000 chars each), `directive_scope` = `augment` \| `only` |
| GET | `/analysis/{id}/directives` | interpreted requests, validation and (after the run) verified outcomes |
| PUT | `/analysis/{id}/directives` | edit and re-interpret before the run (409 once it has started) |

## 🧪 Code Improvement Studio

A separate feature (sidebar → **Code Studio**, route `/code-studio`) that improves a single uploaded source file
(`.py`, `.js`, `.mjs`, `.cjs`, `.ts`, ≤ 512 KB / 4000 lines) through **exactly three automatic iterations**, guided by
your task prompt plus optional **technical** and **analytical methodology** constraints. It has its own LangGraph
workflow, state, tables, API and WebSocket stream; the six-agent analysis pipeline is not invoked or modified.

**Workflow:** validate input → inspect environment → select capabilities → assess original (baseline run) →
iteration 1 → 2 → 3 → final comparative assessment → adaptive report → finalize.

* **Self-healing validation:** every generated version gets up to 3 sandbox attempts (max 9 per session). Code
  defects (syntax, runtime error, failing tests, type-check regression, unusable model output) are diagnosed and sent
  back to the model; unresolved errors are carried into the next iteration as a priority. Environment problems
  (missing dependency, missing input file, network/filesystem restriction, resource limit) are reported as such and
  do not consume repair attempts.
* **Six separate check categories:** syntax · static type check (pyright / `tsc --strict`) · lint (ruff / ESLint) ·
  the file's own tests (pytest / `node:test`) · runtime execution · analytical correctness (qualitative). A version
  is "passed" only when syntax, runtime and tests pass and type errors did not increase.
* **Measured history:** original + 3 versions, per-iteration and overall diffs, measured vs model-described change
  records, every attempt with stdout/stderr, and a measured metrics table (complexity, lint, type errors, duplication,
  runtime, peak memory). Unmeasurable values are shown as *unavailable*, never estimated.
* **Report:** 13-section PDF/Markdown report adapted to the code's domain (data analysis, ML, backend, algorithm,
  general), with charts drawn from measured data and future recommendations kept separate from implemented changes.

### Sandbox (required for runtime validation)

Uploaded and generated code is untrusted and **only ever executes inside a disposable Docker container**:
no network, read-only root filesystem, 256 MB `/tmp`, non-root user, all capabilities dropped,
`no-new-privileges`, CPU / memory / PID limits, and a fixed pre-installed library allowlist (no installs at runtime).

```bash
# from autonomous_data_analyst_agent/backend — build once (≈1.4 GB)
docker build -t ada-code-sandbox:1.0 code_sandbox
alembic upgrade head          # creates the code_improvement_* tables
```

If Docker or the image is unavailable, sessions still run, but runtime/type checks are reported as
**unavailable** and the final status is `execution_unavailable` — code is never run on the host.

### API

| Method | Path (prefix `/api/v1/code-improvement`) | Purpose |
|---|---|---|
| POST | `/upload` | multipart `file`, `task_prompt`, `technical_methodology`, `analytical_methodology` |
| GET | `/sessions`, `/{id}` | list / detail (status, environment, capabilities, metrics) |
| POST | `/{id}/start` | run the three iterations in the background |
| GET | `/{id}/iterations`, `/{id}/versions`, `/{id}/history` | attempts & checks, sources, diffs & change records |
| GET | `/{id}/report`, `/{id}/report/pdf` | report content / PDF download |
| POST | `/{id}/report/regenerate` | rebuild the report from stored records |
| GET | `/{id}/download/{original\|v1\|v2\|v3\|final}` | download a version |
| DELETE | `/{id}` | delete session and artifacts |
| WS | `/ws/code-improvement/{id}?token=<JWT>` | live events (owner only) |

### Tests

```bash
cd backend && pytest tests/ -v          # Docker-dependent tests skip automatically without the sandbox image
cd frontend && npm test                 # Vitest + Testing Library
```
