"""
Graph nodes of the Code Improvement Studio workflow.

    validate_input → inspect_environment → select_capabilities → assess_original
    → improve_iteration ×3 → final_assessment → generate_report → finalize

Each node persists its results immediately through the injected store, so a crash
later in the run never loses completed work.
"""

from __future__ import annotations

import functools
import json
import logging
import traceback
from datetime import datetime, timezone

from app.agents.code_improvement import capabilities as caps
from app.agents.code_improvement import environment as env
from app.agents.code_improvement import prompts as P
from app.agents.code_improvement.classification import CATEGORY_LABELS, ENVIRONMENT_CATEGORIES
from app.agents.code_improvement.context import StudioContext
from app.agents.code_improvement.diffing import compact_diff_summary, compute_diff, hunks_overlapping, parse_line_range
from app.agents.code_improvement.llm_io import LLMUnavailable, as_list, parse_generation, parse_json_object
from app.agents.code_improvement.metrics import HIGHER_IS_BETTER, LOWER_IS_BETTER, METRIC_LABELS
from app.agents.code_improvement.state import CodeImprovementState
from app.agents.code_improvement.validator import type_error_count, validate_source

logger = logging.getLogger(__name__)

MAX_ITERATIONS = 3
MAX_ATTEMPTS = 3
ALLOWED_PY_LIBS = ["numpy", "pandas", "scipy", "statsmodels", "scikit-learn", "matplotlib", "seaborn",
                   "openpyxl", "requests", "pytest"]
VERSION_LABELS = {0: "Original", 1: "Iteration 1", 2: "Iteration 2", 3: "Iteration 3"}
# Runtime measurements are single sandbox runs; relative differences below this are not reported as changes.
NOISY_METRICS = {"runtime_seconds", "peak_memory_mb"}
NOISE_THRESHOLD = 0.15


def _now() -> datetime:
    return datetime.now(timezone.utc)


def guarded(fallback):
    """Catch unexpected node failures: record them and continue with a fallback update."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(state: CodeImprovementState, ctx: StudioContext):
            try:
                return fn(state, ctx)
            except Exception as e:
                logger.error("code-improvement node %s failed: %s\n%s", fn.__name__, e, traceback.format_exc())
                msg = f"{fn.__name__} failed: {type(e).__name__}: {e}"
                ctx.emit("warning", msg, status="warning", data={"node": fn.__name__})
                update = fallback(state, ctx, e) or {}
                update["errors"] = list(state.get("errors", [])) + [msg]
                return update
        return wrapper
    return deco


# ── Helpers ──────────────────────────────────────────────────────────────────

def _sandbox_facts(state: CodeImprovementState) -> str:
    e = state.get("environment") or {}
    if not e.get("sandbox_available"):
        return ("Execution sandbox is UNAVAILABLE for this run — code is checked statically only. "
                "Available libraries cannot be verified.")
    libs = ", ".join(e.get("allowed_python_libraries") or ALLOWED_PY_LIBS)
    return (f"Python {e.get('python_version', '3.12')} with only these third-party libraries: {libs}; "
            f"Node.js {e.get('node_version', '22')} with built-in modules only (no npm packages); "
            "NO network access; files may be written only under /tmp; no input data files are provided; "
            f"runtime limit {e.get('runtime_limit_seconds', 60)}s; memory limit {e.get('memory_limit_mb', 768)} MB; "
            "matplotlib uses the non-interactive Agg backend.")


def _system(state: CodeImprovementState) -> str:
    return P.SYSTEM_BASE.format(sandbox_facts=_sandbox_facts(state))


def _validation_brief(v: dict | None, max_issues: int = 15) -> str:
    if not v:
        return "No validation results."
    head = f"Overall: {v.get('status')}"
    if v.get("error_category"):
        head += f" — {CATEGORY_LABELS.get(v['error_category'], v['error_category'])}: {v.get('error_message')}"
    lines = [head]
    for name, c in (v.get("checks") or {}).items():
        lines.append(f"- {name}: {c.get('status')} — {c.get('summary')}")
        for issue in ((c.get("details") or {}).get("issues") or [])[:max_issues]:
            lines.append(f"    line {issue.get('line')}: [{issue.get('rule') or issue.get('code') or ''}] "
                         f"{str(issue.get('message'))[:200]}")
    rt = v.get("runtime") or {}
    if (v.get("checks") or {}).get("runtime", {}).get("status") == "failed" and rt.get("stderr"):
        lines.append("Runtime stderr (tail):\n" + rt["stderr"][-1500:])
    return "\n".join(lines)


def _validate(state: CodeImprovementState, ctx: StudioContext, source: str, input_validation: dict | None) -> dict:
    baseline = state.get("baseline") or {}
    return validate_source(
        source,
        language=state["language"],
        filename=state["filename"],
        module_type=state.get("module_type", "script"),
        sandbox=ctx.sandbox,
        input_type_errors=type_error_count(input_validation),
        input_imports=set(env.imports_for(state["language"], (state.get("versions") or [{}])[-1].get("source", "")))
        if state.get("versions") else set(env.imports_for(state["language"], state["original_source"])),
        baseline_env_categories=set(baseline.get("env_categories") or []),
        runtime_timeout=ctx.runtime_timeout,
    )


def _attempt_record(number: int, source: str, v: dict, diagnosis: str | None = None) -> dict:
    return {
        "attempt_number": number,
        "source": source,
        "status": v["status"],
        "error_category": v.get("error_category"),
        "error_message": v.get("error_message"),
        "repairable": v.get("repairable", False),
        "checks": v.get("checks", {}),
        "runtime": v.get("runtime", {}),
        "environment": v.get("environment", {}),
        "metrics": v.get("metrics", {}),
        "repair_diagnosis": diagnosis,
        "duration_seconds": v.get("duration_seconds", 0.0),
    }


def _invalid_output_validation(reason: str) -> dict:
    return {"status": "failed", "error_category": "llm_output_invalid", "error_message": reason,
            "repairable": True, "checks": {}, "metrics": {}, "runtime": {}, "environment": {},
            "duration_seconds": 0.0, "detail": {}}


# ── Nodes ────────────────────────────────────────────────────────────────────

def _fail_input(state, ctx, e):
    ctx.store.update_session(status="failed", error_message=str(e), stage="validate_input")
    return {"status": "failed"}


@guarded(_fail_input)
def validate_input(state: CodeImprovementState, ctx: StudioContext) -> dict:
    src = state.get("original_source") or ""
    if not src.strip():
        raise ValueError("The original source is empty.")
    if state.get("language") not in ("python", "javascript", "typescript"):
        raise ValueError(f"Unsupported language: {state.get('language')}")
    ctx.store.update_session(status="running", stage="validate_input", started_at=_now(), error_message=None)
    ctx.emit("session_started", f"Improvement session started for {state['filename']} ({state['language']}).",
             data={"filename": state["filename"], "language": state["language"]})
    return {"status": "running", "current_iteration": 0, "versions": [], "iterations": [],
            "change_history": [], "unresolved_errors": [], "errors": state.get("errors", []), "llm_calls": 0}


@guarded(lambda s, c, e: {"environment": {"error": str(e), "sandbox_available": False}})
def inspect_environment(state: CodeImprovementState, ctx: StudioContext) -> dict:
    ctx.store.update_session(stage="environment_inspection")
    ctx.emit("environment_inspection", "Inspecting runtime, dependencies and sandbox availability...")
    language, source = state["language"], state["original_source"]
    available, reason = ctx.sandbox.availability()
    manifest = ctx.sandbox.manifest() if available else None
    imports = env.imports_for(language, source)
    deps = env.classify_imports(language, imports, manifest)
    entry = env.detect_entry_point(language, source)
    dists = {d.lower() for d in (manifest or {}).get("python_distributions", [])}
    environment = {
        "language": language,
        "required_runtime": env.required_runtime(language),
        "module_type": state.get("module_type"),
        "imports": imports,
        "dependencies": deps,
        "entry_point": entry,
        "has_tests": env.detect_test_functions(language, source),
        "data_files_referenced": env.detect_data_files(source),
        "sandbox": getattr(ctx.sandbox, "name", "unknown"),
        "sandbox_available": available,
        "sandbox_reason": reason,
        "python_version": (manifest or {}).get("python_version"),
        "node_version": (manifest or {}).get("node_version"),
        "tools": (manifest or {}).get("tools", {}),
        "allowed_python_libraries": [l for l in ALLOWED_PY_LIBS if l in dists] if manifest else [],
        "runtime_limit_seconds": ctx.runtime_timeout,
        "memory_limit_mb": getattr(ctx.sandbox, "memory_mb", None),
        "network": "disabled" if available else "n/a",
        "dependency_installation": "disabled (fixed preinstalled allowlist)",
        "static_tools_on_host": ["ast", "ruff", "radon"] if language == "python" else [],
    }
    notes = []
    if deps["missing"]:
        notes.append(f"Not available in the sandbox: {', '.join(deps['missing'])}. Failures caused by these are "
                     "classified as environment problems, not code defects.")
    if deps.get("local_imports"):
        notes.append(f"Relative imports of other project files cannot be resolved: {', '.join(deps['local_imports'])}.")
    if environment["data_files_referenced"]:
        notes.append("The code references data files that are not uploaded: "
                     f"{', '.join(environment['data_files_referenced'][:5])}.")
    if entry.get("note"):
        notes.append(entry["note"])
    if not available:
        notes.append(f"Runtime validation unavailable: {reason}")
    environment["notes"] = notes
    ctx.store.update_session(environment=environment)
    ctx.emit("environment_inspection", "Environment inspected." + (f" {notes[0]}" if notes else ""),
             status="completed", data={"sandbox_available": available, "missing": deps["missing"]})
    return {"environment": environment}


def _caps_fallback(state, ctx, e):
    result = caps.select_capabilities(None, language=state["language"], filename=state["filename"],
                                      imports=env.imports_for(state["language"], state["original_source"]),
                                      source=state["original_source"], task=state["task_prompt"],
                                      technical=state.get("technical_methodology", ""),
                                      analytical=state.get("analytical_methodology", ""))
    environment = {**(state.get("environment") or {}), "domain": result["domain"], "domain_label": result["domain_label"]}
    ctx.store.update_session(capabilities=result["capabilities"], environment=environment)
    return {"capabilities": result["capabilities"], "domain": result["domain"], "domain_label": result["domain_label"],
            "environment": environment}


class _CountingLLM:
    """Adapter so the capability planner's LLM call is counted like every other call."""

    def __init__(self, ctx: StudioContext):
        self.ctx = ctx

    def invoke(self, messages):
        from langchain_core.messages import AIMessage
        return AIMessage(content=self.ctx.llm_text(messages[0].content, messages[1].content, light=True))


@guarded(_caps_fallback)
def select_capabilities(state: CodeImprovementState, ctx: StudioContext) -> dict:
    ctx.store.update_session(stage="capability_selection")
    ctx.emit("capability_selection", "Selecting relevant review capabilities...")
    result = caps.select_capabilities(
        _CountingLLM(ctx), language=state["language"], filename=state["filename"],
        imports=(state.get("environment") or {}).get("imports") or env.imports_for(state["language"], state["original_source"]),
        source=state["original_source"], task=state["task_prompt"],
        technical=state.get("technical_methodology", ""), analytical=state.get("analytical_methodology", ""),
    )
    environment = {**(state.get("environment") or {}), "domain": result["domain"],
                   "domain_label": result["domain_label"], "capability_planner": result["planner"]}
    ctx.store.update_session(capabilities=result["capabilities"], environment=environment)
    names = [c["title"] for c in result["capabilities"] if not c.get("mandatory")]
    ctx.emit("capability_selection", f"Domain: {result['domain_label']}. Reviews: {', '.join(names)}.",
             status="completed", data={"domain": result["domain"], "capabilities": [c["id"] for c in result["capabilities"]],
                                       "planner": result["planner"]})
    return {"capabilities": result["capabilities"], "domain": result["domain"], "domain_label": result["domain_label"],
            "environment": environment}


def _assess_fallback(state, ctx, e):
    return {"original_assessment": {"error": str(e)}, "baseline": state.get("baseline") or {},
            "versions": [{"version": 0, "label": "Original", "source": state["original_source"],
                          "validation": (state.get("baseline") or {}).get("validation", {})}]}


@guarded(_assess_fallback)
def assess_original(state: CodeImprovementState, ctx: StudioContext) -> dict:
    ctx.store.update_session(stage="initial_analysis")
    ctx.emit("initial_analysis", "Running baseline validation of the original code (not counted as an attempt)...")
    source = state["original_source"]
    v = validate_source(
        source, language=state["language"], filename=state["filename"], module_type=state.get("module_type", "script"),
        sandbox=ctx.sandbox, input_type_errors=None, input_imports=set(env.imports_for(state["language"], source)),
        baseline_env_categories=set(), runtime_timeout=ctx.runtime_timeout,
    )
    env_categories = [v["error_category"]] if v["status"] == "environment_blocked" and v.get("error_category") else []
    baseline = {"validation": v, "env_categories": env_categories}
    ctx.store.record_attempt(None, _attempt_record(0, source, v), is_baseline=True)
    ctx.store.update_session(baseline_validation=_strip_validation(v))
    ctx.emit("initial_analysis", f"Baseline validation: {v['status']}"
             + (f" ({CATEGORY_LABELS.get(v['error_category'], v['error_category'])})" if v.get("error_category") else ""),
             data={"validation_status": v["status"], "checks": _check_statuses(v)})

    ctx.emit("initial_analysis", "AI assessment of the original implementation...")
    assessment: dict
    try:
        user = "\n\n".join([
            P.methodology_block(state["task_prompt"], state.get("technical_methodology"), state.get("analytical_methodology")),
            f"FILE: {state['filename']} ({state['language']}) — domain: {state.get('domain_label', 'general')}",
            "REVIEW FOCUS:\n" + caps.focus_text(state.get("capabilities") or []),
            "ENVIRONMENT NOTES:\n" + "\n".join((state.get("environment") or {}).get("notes") or ["none"]),
            "MEASURED BASELINE VALIDATION:\n" + _validation_brief(v),
            "MEASURED METRICS:\n" + _metrics_text(v.get("metrics") or {}),
            "ORIGINAL SOURCE (line-numbered for reference):\n" + P.fenced("SOURCE", P.numbered(source)),
            P.ASSESSMENT_INSTRUCTIONS,
        ])
        raw = ctx.llm_text(_system(state), user)
        assessment = parse_json_object(raw) or {
            "error": "The assessment was not returned as structured JSON; the unstructured text is kept.",
            "unstructured": raw[:8000]}
    except LLMUnavailable as e:
        assessment = {"error": f"LLM unavailable: {e}"}
    ctx.store.update_session(original_assessment=assessment)
    ctx.emit("initial_analysis", "Original code assessment complete." if "error" not in assessment
             else f"Assessment unavailable: {assessment['error']}", status="completed")
    return {"baseline": baseline, "original_assessment": assessment,
            "versions": [{"version": 0, "label": "Original", "source": source, "validation": v}]}


def _strip_validation(v: dict) -> dict:
    """Validation summary for JSON columns (keeps everything except duplicated source)."""
    return {k: v.get(k) for k in ("status", "error_category", "error_message", "repairable", "checks",
                                  "metrics", "runtime", "environment", "duration_seconds")}


def _check_statuses(v: dict) -> dict:
    return {k: c.get("status") for k, c in (v.get("checks") or {}).items()}


def _metrics_text(metrics: dict) -> str:
    rows = []
    for key, m in metrics.items():
        label = METRIC_LABELS.get(key, key)
        rows.append(f"- {label}: {m['value']}{(' ' + m['unit']) if m.get('unit') and m['value'] is not None else ''}"
                    if m.get("available") else f"- {label}: unavailable ({m.get('note')})")
    return "\n".join(rows) or "none"


# ── Iterations ───────────────────────────────────────────────────────────────

def _iteration_prompt(state: CodeImprovementState, n: int, input_source: str, input_validation: dict) -> str:
    title, goal = P.ITERATION_GOALS[n]
    assessment = state.get("original_assessment") or {}
    history = []
    for it in state.get("iterations") or []:
        history.append(f"Iteration {it['iteration']} ({it.get('validation_status')}): {it.get('summary') or ''}"
                       + (f" [kept unchanged: {it['no_change_reason']}]" if it.get("no_change_reason") else ""))
    unresolved = state.get("unresolved_errors") or []
    unresolved_text = "\n".join(
        f"- [{'ENVIRONMENT' if e.get('environment') else 'CODE DEFECT'}] from iteration {e.get('iteration')}: "
        f"{CATEGORY_LABELS.get(e.get('category'), e.get('category'))} — {e.get('message')}" for e in unresolved
    ) or "None."
    sections = [
        f"ITERATION {n} OF {MAX_ITERATIONS} — {title}\nGOAL: {goal}",
        P.methodology_block(state["task_prompt"], state.get("technical_methodology"), state.get("analytical_methodology")),
        f"FILE: {state['filename']} ({state['language']}) — domain: {state.get('domain_label', 'general')}",
        "REVIEW FOCUS:\n" + caps.focus_text(state.get("capabilities") or []),
        "ORIGINAL ASSESSMENT — problems and priorities:\n" + json.dumps(
            {"problems": assessment.get("problems", []), "priorities": assessment.get("improvement_priorities", [])},
            ensure_ascii=False)[:5000],
        "CHANGE HISTORY:\n" + ("\n".join(history) or "No previous iterations."),
        "UNRESOLVED ERRORS (code defects must be fixed first in this iteration; environment issues cannot be "
        "fixed by rewriting code and must not be worked around with fake data):\n" + unresolved_text,
        f"MEASURED VALIDATION OF THE INPUT VERSION ({VERSION_LABELS[n - 1]}):\n" + _validation_brief(input_validation),
    ]
    if n > 1:
        prev = (state.get("iterations") or [])[-1]
        sections.append(f"DIFF APPLIED IN ITERATION {n - 1} ({VERSION_LABELS[n - 2]} → {VERSION_LABELS[n - 1]}):\n"
                        + compact_diff_summary(prev.get("diff") or {}))
        sections.append("ORIGINAL SOURCE (immutable reference — do not regenerate from it; improve the input "
                        "version):\n" + P.fenced("ORIGINAL", state["original_source"]))
    sections.append(f"INPUT VERSION TO IMPROVE ({VERSION_LABELS[n - 1]}):\n" + P.fenced("INPUT", input_source))
    sections.append(P.OUTPUT_FORMAT.format())
    return "\n\n".join(sections)


def _repair_prompt(state: CodeImprovementState, n: int, attempt: int, failing_source: str | None,
                   input_source: str, validation: dict) -> str:
    code = failing_source if failing_source else input_source
    return "\n\n".join([
        f"REPAIR — iteration {n}, execution attempt {attempt} of {MAX_ATTEMPTS} failed validation.",
        "Diagnose the root cause first (code defect, dependency, environment or sandbox restriction), then "
        "return the COMPLETE corrected file. Keep this iteration's intended improvements; do not remove "
        "functionality, add unavailable dependencies or fake data to make it pass.",
        P.methodology_block(state["task_prompt"], state.get("technical_methodology"), state.get("analytical_methodology")),
        "FAILURE:\n" + _validation_brief(validation, max_issues=25),
        ("THE PREVIOUS RESPONSE WAS NOT USABLE: " + str(validation.get("error_message")) +
         "\nRe-generate the improved version of the code below.") if not failing_source else
        "CODE THAT FAILED:",
        P.fenced("FAILED_CODE" if failing_source else "INPUT", code),
        P.REPAIR_FORMAT.format(),
    ])


def _llm_changes(meta: dict, diff: dict, iteration: int, filename: str, default_type: str | None = None) -> list[dict]:
    out = []
    for ch in as_list(meta.get("changes")):
        if not isinstance(ch, dict):
            continue
        rng = parse_line_range(ch.get("lines"))
        refs = hunks_overlapping(diff, rng)
        ctype = str(ch.get("type") or default_type or "other").strip().lower().replace(" ", "_")
        out.append({
            "iteration": iteration, "origin": "llm_described", "change_type": ctype[:50],
            "line_reference": f"{rng[0]}-{rng[1]}" if rng else None,
            "old_code": None, "new_code": None,
            "explanation": str(ch.get("description") or "")[:4000],
            "rationale": str(ch.get("rationale") or "")[:4000] or None,
            "hunk_refs": refs, "file_reference": filename,
        })
    return out


def _diff_changes(diff: dict, iteration: int, filename: str) -> list[dict]:
    return [{
        "iteration": iteration, "origin": "diff_measured", "change_type": h["type"],
        "line_reference": (f"old {h['old_start']}-{h['old_end']} → new {h['new_start']}-{h['new_end']}"),
        "old_code": h["old_code"] or None, "new_code": h["new_code"] or None,
        "explanation": f"{h['type'].capitalize()} lines (measured diff)", "rationale": None,
        "file_reference": filename,
    } for h in diff.get("hunks", [])]


def _skip_iteration(state, ctx, e):
    n = state.get("current_iteration", 0) + 1
    versions = list(state.get("versions") or [])
    prev = versions[-1] if versions else {"source": state["original_source"], "validation": {}}
    rec = {"iteration": n, "input_version": n - 1, "input_source": prev["source"], "output_source": prev["source"],
           "status": "failed", "validation_status": (prev.get("validation") or {}).get("status", "unvalidated"),
           "attempts": [], "summary": "Iteration aborted by an internal error; input version preserved.",
           "llm_error": str(e), "diff": compute_diff(prev["source"], prev["source"], f"v{n-1}", f"v{n}"),
           "metrics": (prev.get("validation") or {}).get("metrics", {}),
           "unresolved_errors": state.get("unresolved_errors", []), "carried_in_errors": state.get("unresolved_errors", [])}
    versions.append({"version": n, "label": VERSION_LABELS[n], "source": prev["source"], "validation": prev.get("validation", {})})
    ctx.store.update_session(current_iteration=n)
    ctx.emit("iteration_completed", f"Iteration {n} aborted: {e}", status="failed", iteration=n)
    return {"current_iteration": n, "versions": versions, "iterations": list(state.get("iterations") or []) + [rec]}


@guarded(_skip_iteration)
def improve_iteration(state: CodeImprovementState, ctx: StudioContext) -> dict:
    n = state.get("current_iteration", 0) + 1
    versions = list(state.get("versions") or [])
    prev = versions[-1]
    input_source, input_validation = prev["source"], prev.get("validation") or {}
    carried_in = list(state.get("unresolved_errors") or [])
    filename = state["filename"]

    ctx.store.update_session(stage=f"iteration_{n}", current_iteration=n)
    iteration_id = ctx.store.start_iteration(n, n - 1, input_source, carried_in)
    ctx.emit("iteration_started", f"Iteration {n}/{MAX_ITERATIONS}: {P.ITERATION_GOALS[n][0].title()}"
             + (f" — {len(carried_in)} unresolved error(s) carried in." if carried_in else ""),
             iteration=n, data={"carried_in_errors": carried_in})

    llm_error = None
    # Metadata only from responses whose code (or explicit no-change) was actually used; descriptions in
    # unusable responses describe code that was never applied and must not be reported as changes.
    metas: list[dict] = []
    current_meta: dict = {}
    attempts: list[dict] = []
    no_change = False
    candidate_code: str | None = None
    validation: dict | None = None

    # 1. Generation
    ctx.emit("ai_analysis", f"Iteration {n}: AI is reviewing and improving the code...", iteration=n)
    try:
        gen = parse_generation(ctx.llm_text(_system(state), _iteration_prompt(state, n, input_source, input_validation)))
        current_meta = gen.meta
        if gen.no_change or gen.code is not None:
            metas.append(gen.meta)
        if gen.no_change:
            no_change, candidate_code = True, input_source
        elif gen.code is not None:
            candidate_code = gen.code
        else:
            validation = _invalid_output_validation(gen.parse_error or "Unusable response.")
    except LLMUnavailable as e:
        llm_error = str(e)

    if llm_error:
        # No model could be reached: preserve the input version and document why.
        output_source, final_validation = input_source, input_validation
        status_text = "LLM providers unavailable; input version preserved."
        ctx.emit("code_generated", f"Iteration {n}: {status_text}", status="warning", iteration=n)
    else:
        ctx.emit("code_generated", f"Iteration {n}: " + ("no meaningful change proposed; re-validating input."
                 if no_change else "new version generated." if candidate_code else "response was not usable."),
                 iteration=n, data={"no_change": no_change})
        last_good_source, last_good_validation = None, None
        for k in range(1, MAX_ATTEMPTS + 1):
            if candidate_code is not None:
                ctx.emit("validation_started", f"Iteration {n}, attempt {k}: validating in sandbox...",
                         iteration=n, attempt=k)
                validation = _validate(state, ctx, candidate_code, input_validation)
                last_good_source, last_good_validation = candidate_code, validation
            diagnosis = current_meta.get("diagnosis") if k > 1 and candidate_code is not None else None
            record = _attempt_record(k, candidate_code or "", validation, diagnosis)
            attempts.append(record)
            ctx.store.record_attempt(iteration_id, record)
            event = "execution_succeeded" if validation["status"] == "passed" else "execution_failed" \
                if validation["status"] == "failed" else "execution_attempt"
            ctx.emit(event, f"Iteration {n}, attempt {k}: {validation['status']}"
                     + (f" — {CATEGORY_LABELS.get(validation['error_category'], validation['error_category'])}: "
                        f"{(validation.get('error_message') or '')[:200]}" if validation.get("error_category") else ""),
                     status=validation["status"], iteration=n, attempt=k,
                     data={"checks": _check_statuses(validation), "error_category": validation.get("error_category"),
                           "repairable": validation.get("repairable")})
            if validation["status"] != "failed" or not validation.get("repairable"):
                break
            if k == MAX_ATTEMPTS:
                break
            ctx.emit("error_repair_started", f"Iteration {n}: diagnosing and repairing "
                     f"{CATEGORY_LABELS.get(validation['error_category'], validation['error_category'])}...",
                     iteration=n, attempt=k + 1)
            try:
                rep = parse_generation(ctx.llm_text(
                    _system(state), _repair_prompt(state, n, k, candidate_code, input_source, validation)))
            except LLMUnavailable as e:
                llm_error = f"Repair unavailable: {e}"
                break
            current_meta = rep.meta
            if rep.no_change or rep.code is not None:
                metas.append(rep.meta)
            if rep.no_change:
                candidate_code = candidate_code or input_source
            elif rep.code is not None:
                candidate_code = rep.code
            else:
                candidate_code, validation = None, _invalid_output_validation(rep.parse_error or "Unusable response.")

        if last_good_source is None:
            # The model never returned usable code: keep the input version, honestly labelled.
            output_source, final_validation = input_source, input_validation
            llm_error = llm_error or "The model did not return usable code in any attempt; input version preserved."
        else:
            output_source, final_validation = last_good_source, last_good_validation

    validation_status = final_validation.get("status", "unvalidated") if final_validation else "unvalidated"
    diff = compute_diff(input_source, output_source, f"v{n - 1}", f"v{n}")
    first_meta = metas[0] if metas else {}
    adherence = [a for m in metas for a in as_list(m.get("methodology_adherence")) if isinstance(a, dict)]
    conflicts = [c for m in metas for c in as_list(m.get("conflicts")) if isinstance(c, dict)]
    limitations = [str(x) for m in metas for x in as_list(m.get("remaining_limitations"))]

    # Errors carried forward / resolved
    unresolved: list[dict] = []
    if validation_status in ("failed", "environment_blocked") and final_validation.get("error_category"):
        unresolved.append({
            "iteration": n, "category": final_validation["error_category"],
            "message": (final_validation.get("error_message") or "")[:1000],
            "environment": final_validation["error_category"] in ENVIRONMENT_CATEGORIES
            and not final_validation.get("repairable"),
            "failing_checks": [k for k, c in (final_validation.get("checks") or {}).items() if c.get("status") == "failed"],
        })
    still = {(e["category"]) for e in unresolved}
    resolved = [{**e, "resolved_in_iteration": n} for e in carried_in
                if not e.get("environment") and e.get("category") not in still]

    no_change_reason = None
    if diff["identical"]:
        no_change_reason = (llm_error or (first_meta.get("summary") if no_change else None)
                            or "The final version is identical to the input version.")

    changes = _llm_changes(first_meta, diff, n, filename) if not diff["identical"] else []
    for m in metas[1:]:
        changes += _llm_changes(m, diff, n, filename, default_type="error_fix")
    if not diff["identical"]:
        changes += _diff_changes(diff, n, filename)

    record = {
        "iteration": n, "db_id": iteration_id, "input_version": n - 1, "input_source": input_source,
        "output_source": output_source, "status": "completed" if validation_status != "failed" else "failed",
        "validation_status": validation_status, "attempts": attempts,
        "summary": str(first_meta.get("summary") or ("No changes made." if diff["identical"] else "")),
        "rationale": str(first_meta.get("rationale") or ""), "no_change_reason": no_change_reason,
        "methodology_adherence": adherence, "conflicts": conflicts, "remaining_limitations": limitations,
        "carried_in_errors": carried_in, "unresolved_errors": unresolved, "resolved_errors": resolved,
        "diff": diff, "metrics": final_validation.get("metrics", {}) if final_validation else {}, "llm_error": llm_error,
        "repair_diagnoses": [m.get("diagnosis") for m in metas[1:] if m.get("diagnosis")],
    }
    location = ctx.store.save_version_file(n, output_source, filename)
    ctx.store.add_change_records(iteration_id, n, changes, filename)
    ctx.store.complete_iteration(
        iteration_id, generated_source=output_source, generated_file_location=location,
        status=record["status"], validation_status=validation_status,
        change_summary=record["summary"] or None, improvement_rationale=record["rationale"] or None,
        no_change_reason=no_change_reason, methodology_adherence=adherence, methodology_conflicts=conflicts,
        unresolved_errors=unresolved, resolved_errors=resolved, diff=diff, metrics=record["metrics"],
        llm_error=llm_error, completed_at=_now(),
    )
    outcome = (f"no usable code from the model — {VERSION_LABELS[n - 1]} preserved ({validation_status})"
               if llm_error and diff["identical"] else f"{validation_status} after {len(attempts)} attempt(s)")
    ctx.emit("iteration_completed",
             f"Iteration {n} complete: {outcome}; "
             f"+{diff['stats']['lines_added']}/-{diff['stats']['lines_removed']} lines"
             + (f"; {len(unresolved)} unresolved error(s) carried forward." if unresolved else "."),
             status=record["status"], iteration=n,
             data={"validation_status": validation_status, "attempts": len(attempts), "diff_stats": diff["stats"],
                   "unresolved": unresolved})

    versions.append({"version": n, "label": VERSION_LABELS[n], "source": output_source, "validation": final_validation or {}})
    return {
        "current_iteration": n,
        "versions": versions,
        "iterations": list(state.get("iterations") or []) + [record],
        "change_history": list(state.get("change_history") or []) + changes,
        "unresolved_errors": unresolved,
    }


def should_continue(state: CodeImprovementState) -> str:
    return "improve_iteration" if state.get("current_iteration", 0) < MAX_ITERATIONS else "final_assessment"


# ── Final assessment ─────────────────────────────────────────────────────────

FINAL_STATUS = {
    "passed": "validated",
    "environment_blocked": "partially_validated",
    "failed": "failed_validation",
    "unvalidated": "execution_unavailable",
}


def comparative_metrics(versions: list[dict]) -> dict:
    keys = list(METRIC_LABELS)
    table = []
    for key in keys:
        row = {"metric": key, "label": METRIC_LABELS[key], "values": {}, "unit": ""}
        for v in versions:
            m = ((v.get("validation") or {}).get("metrics") or {}).get(key)
            row["values"][str(v["version"])] = m["value"] if m and m.get("available") else None
            if m and m.get("unit"):
                row["unit"] = m["unit"]
            if m and m.get("source"):
                row["source"] = m["source"]
        first, last = row["values"].get("0"), row["values"].get(str(versions[-1]["version"]))
        if first is None or last is None:
            row["change"] = "unavailable"
        elif last == first:
            row["change"] = "unchanged"
        elif key in NOISY_METRICS and first and abs(last - first) / abs(first) < NOISE_THRESHOLD:
            row["change"] = "within noise"  # single sandbox runs: small differences are not evidence
        elif key in LOWER_IS_BETTER:
            row["change"] = "improved" if last < first else "regressed"
        elif key in HIGHER_IS_BETTER:
            row["change"] = "improved" if last > first else "regressed"
        else:
            row["change"] = "changed"
        table.append(row)
    return {"versions": [{"version": v["version"], "label": v.get("label") or VERSION_LABELS.get(v["version"]),
                          "validation_status": (v.get("validation") or {}).get("status")} for v in versions],
            "rows": table}


def _fallback_narrative(state: CodeImprovementState, reason: str) -> dict:
    its = state.get("iterations") or []
    return {
        "generated_by": "fallback",
        "fallback_reason": reason,
        "executive_summary": {
            "objective": state["task_prompt"],
            "original_description": (state.get("original_assessment") or {}).get("purpose")
            or f"{state['language'].capitalize()} source file {state['filename']}.",
            "improvements_summary": " ".join(f"Iteration {i['iteration']}: {i.get('summary') or 'no summary'}" for i in its),
            "overall_outcome": f"Final validation status: {state.get('final_status')}.",
        },
        "iteration_analyses": [{"iteration": i["iteration"], "analysis": i.get("summary") or "",
                                "remaining_limitations": i.get("remaining_limitations") or []} for i in its],
        "comparative_analysis": "See the measured comparison table. (Narrative unavailable: " + reason + ")",
        "remaining_limitations": [l for i in its for l in (i.get("remaining_limitations") or [])][:10],
        "recommendations": [],
        "conclusion": "This report section was generated without the language model; all tables are measured data.",
    }


@guarded(lambda s, c, e: {"final_narrative": _fallback_narrative(s, str(e)),
                          "comparative_metrics": comparative_metrics(s.get("versions") or []),
                          "final_status": FINAL_STATUS.get(((s.get("versions") or [{}])[-1].get("validation") or {})
                                                           .get("status", "unvalidated"), "execution_unavailable"),
                          "recommendations": []})
def final_assessment(state: CodeImprovementState, ctx: StudioContext) -> dict:
    ctx.store.update_session(stage="final_assessment")
    ctx.emit("final_assessment", "Comparing original and final implementations...")
    versions = state.get("versions") or []
    comp = comparative_metrics(versions)
    final_v = versions[-1].get("validation") or {}
    final_status = FINAL_STATUS.get(final_v.get("status", "unvalidated"), "execution_unavailable")
    ctx.store.update_session(comparative_metrics=comp, final_status=final_status)

    its = state.get("iterations") or []
    iteration_text = []
    for it in its:
        iteration_text.append(json.dumps({
            "iteration": it["iteration"], "validation_status": it.get("validation_status"),
            "attempts": [{"n": a["attempt_number"], "status": a["status"], "error": a.get("error_category"),
                          "message": (a.get("error_message") or "")[:300]} for a in it.get("attempts", [])],
            "summary": it.get("summary"), "rationale": (it.get("rationale") or "")[:800],
            "no_change_reason": it.get("no_change_reason"), "llm_error": it.get("llm_error"),
            "changes": [{"type": c["change_type"], "description": c["explanation"][:300]}
                        for c in state.get("change_history", []) if c.get("iteration") == it["iteration"]
                        and c.get("origin") == "llm_described"][:15],
            "methodology_adherence": it.get("methodology_adherence", [])[:10],
            "conflicts": it.get("conflicts", []), "diff_stats": (it.get("diff") or {}).get("stats"),
            "unresolved_errors": it.get("unresolved_errors"), "resolved_errors": it.get("resolved_errors"),
        }, ensure_ascii=False, default=str))
    table = "\n".join(
        f"- {r['label']}: " + ", ".join(f"{VERSION_LABELS.get(int(k), k)}={'unavailable' if v is None else v}"
                                        for k, v in r["values"].items()) + f" [{r['change']}]"
        for r in comp["rows"])
    final_source = versions[-1]["source"]
    final_preview = final_source if len(final_source) < 14000 else final_source[:14000] + "\n... [truncated]"
    domain = state.get("domain", "general")
    instructions = (P.FINAL_INSTRUCTIONS.replace("{domain_label}", state.get("domain_label", domain))
                    .replace("{domain_guidance}", P.DOMAIN_GUIDANCE.get(domain, P.DOMAIN_GUIDANCE["general"])))
    user = "\n\n".join([
        P.methodology_block(state["task_prompt"], state.get("technical_methodology"), state.get("analytical_methodology")),
        f"FILE: {state['filename']} ({state['language']}); domain: {state.get('domain_label')}",
        "SELECTED CAPABILITIES: " + ", ".join(c["title"] for c in state.get("capabilities") or []),
        "ORIGINAL ASSESSMENT:\n" + json.dumps(state.get("original_assessment") or {}, ensure_ascii=False)[:6000],
        "BASELINE VALIDATION OF ORIGINAL:\n" + _validation_brief((state.get("baseline") or {}).get("validation")),
        "ITERATIONS:\n" + "\n".join(iteration_text),
        "MEASURED COMPARISON (Original → Iteration 1 → Iteration 2 → Iteration 3):\n" + table,
        f"FINAL VALIDATION STATUS: {final_status}\n" + _validation_brief(final_v),
        "ENVIRONMENT NOTES:\n" + "\n".join((state.get("environment") or {}).get("notes") or ["none"]),
        "FINAL SOURCE:\n" + P.fenced("FINAL", final_preview),
        instructions,
    ])
    try:
        narrative = parse_json_object(ctx.llm_text(_system(state), user))
        narrative = narrative or _fallback_narrative({**state, "final_status": final_status},
                                                     "the report narrative response could not be parsed")
        narrative.setdefault("generated_by", "llm")
    except LLMUnavailable as e:
        narrative = _fallback_narrative({**state, "final_status": final_status}, f"LLM unavailable: {e}")

    recommendations = []
    for r in as_list(narrative.get("recommendations")):
        if isinstance(r, dict) and (r.get("title") or r.get("what")):
            pr = str(r.get("priority", "optional")).lower()
            recommendations.append({
                "title": str(r.get("title") or r.get("what"))[:300], "what": str(r.get("what") or "")[:2000],
                "why": str(r.get("why") or "")[:2000], "expected_benefit": str(r.get("expected_benefit") or "")[:2000],
                "approach": str(r.get("approach") or "")[:2000],
                "priority": "essential" if pr.startswith("essential") else "optional",
            })
    ctx.emit("final_assessment", f"Final comparative assessment complete — {final_status}.", status="completed",
             data={"final_status": final_status})
    return {"comparative_metrics": comp, "final_status": final_status, "final_narrative": narrative,
            "recommendations": recommendations}


# ── Report & finalize ────────────────────────────────────────────────────────

def _report_failed(state, ctx, e):
    ctx.store.save_report(status="failed", error_message=f"{type(e).__name__}: {e}",
                          recommendations=state.get("recommendations") or [])
    ctx.emit("report_generation", f"Report generation failed: {e}. Code versions are preserved.", status="failed")
    return {"report": {"status": "failed", "error": str(e)}}


@guarded(_report_failed)
def generate_report(state: CodeImprovementState, ctx: StudioContext) -> dict:
    from app.agents.code_improvement.report_builder import build_report_document, document_to_markdown

    ctx.store.update_session(stage="report_generation")
    ctx.emit("report_generation", "Generating the technical and analytical report...")
    document = build_report_document(state)
    markdown = document_to_markdown(document)
    ctx.store.save_report(status="completed", report_markdown=markdown, report_content=document,
                          recommendations=state.get("recommendations") or [], error_message=None)
    pdf_info = {"pdf": None, "pdf_error": None}
    if ctx.pdf_builder:
        try:
            pdf_bytes = ctx.pdf_builder(document)
            pdf_info["pdf"] = ctx.store.save_report_pdf(pdf_bytes, state["filename"])
            pdf_info["size"] = len(pdf_bytes)
        except Exception as e:  # the PDF can be regenerated on download from the stored document
            pdf_info["pdf_error"] = str(e)
            logger.warning("PDF generation failed (report content kept): %s", e)
    ctx.emit("report_generation", "Report ready." + (" (PDF will be generated on download.)"
             if pdf_info["pdf_error"] else ""), status="completed", data=pdf_info)
    return {"report": {"status": "completed", **pdf_info, "sections": len(document.get("sections", []))}}


def finalize(state: CodeImprovementState, ctx: StudioContext) -> dict:
    status = "failed" if state.get("status") == "failed" else "completed"
    final_status = state.get("final_status")
    ctx.store.update_session(status=status, stage="finished", completed_at=_now(), final_status=final_status,
                             total_llm_calls=ctx.llm_calls)
    if status == "completed":
        ctx.emit("session_completed", f"Session complete. Final status: {final_status}.", status="completed",
                 data={"final_status": final_status})
    else:
        ctx.emit("session_failed", "Session failed: " + "; ".join(state.get("errors") or ["unknown error"]),
                 status="failed")
    return {"status": status, "llm_calls": ctx.llm_calls}
