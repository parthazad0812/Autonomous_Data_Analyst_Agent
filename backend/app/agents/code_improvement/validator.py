"""
Validation of one code version: host-side static checks (never execute code) plus
isolated sandbox execution, merged into six distinct check categories:

    syntax · type_check · lint · tests · runtime · analytical

Passing one category never implies passing another.
"""

from __future__ import annotations

import time

from app.agents.code_improvement.classification import evaluate_validation
from app.agents.code_improvement.environment import detect_test_functions
from app.agents.code_improvement.language import python_syntax_error
from app.agents.code_improvement.metrics import compute_metrics, ruff_lint
from app.agents.tools.sandbox.base import SandboxJob

CHECK_ORDER = ["syntax", "type_check", "lint", "tests", "runtime", "analytical"]

_ANALYTICAL = {
    "status": "skipped",
    "summary": "Analytical correctness is not an automated check; it is assessed qualitatively in the report.",
    "error_count": None,
    "details": {},
}


def _check(status: str, summary: str, error_count=None, **details) -> dict:
    return {"status": status, "summary": summary, "error_count": error_count, "details": details}


def validate_source(
    source: str,
    *,
    language: str,
    filename: str,
    module_type: str,
    sandbox,
    input_type_errors: int | None,
    input_imports: set[str],
    baseline_env_categories: set[str],
    runtime_timeout: int = 60,
) -> dict:
    started = time.time()
    checks: dict[str, dict] = {}
    host_syntax_error = python_syntax_error(source, filename) if language == "python" else None

    sandbox_result: dict
    if host_syntax_error:
        # No need to start a container for code that does not parse.
        sandbox_ok, sandbox_reason = sandbox.availability()
        sandbox_result = {"available": sandbox_ok, "reason": sandbox_reason, "checks": {}, "metrics": {},
                          "runner_error": None, "total_seconds": 0.0}
        checks["syntax"] = _check("failed", host_syntax_error, 1, tool="ast.parse")
        for name in ("type_check", "tests", "runtime"):
            checks[name] = _check("skipped", "Skipped because the syntax check failed.")
    else:
        job = SandboxJob(language=language, filename=filename, code=source, module_type=module_type,
                         run_tests=detect_test_functions(language, source), runtime_timeout=runtime_timeout)
        sandbox_result = sandbox.run(job)
        checks.update(sandbox_result.get("checks") or {})
        if not sandbox_result.get("available"):
            reason = sandbox_result.get("reason") or "Sandbox unavailable."
            if language == "python":
                checks["syntax"] = _check("passed", "Python source parses.", 0, tool="ast.parse")
            else:
                checks["syntax"] = _check("unavailable", f"Requires the sandbox (Node.js): {reason}")
            for name in ("type_check", "tests", "runtime"):
                checks[name] = _check("unavailable", f"Requires sandbox execution: {reason}")
            if language == "javascript":
                checks["type_check"] = _check("skipped", "JavaScript is dynamically typed; no static type check applies.")

    if language == "python":
        checks["lint"] = ruff_lint(source, filename) if not host_syntax_error else _check(
            "skipped", "Skipped because the syntax check failed.")
    elif "lint" not in checks:
        checks["lint"] = _check("unavailable", "ESLint runs inside the sandbox, which was unavailable.")
    checks["analytical"] = dict(_ANALYTICAL)
    checks = {k: checks[k] for k in CHECK_ORDER if k in checks}

    outcome = evaluate_validation(
        checks,
        sandbox_available=bool(sandbox_result.get("available")),
        sandbox_reason=sandbox_result.get("reason"),
        runner_error=sandbox_result.get("runner_error"),
        input_type_errors=input_type_errors,
        input_imports=input_imports,
        baseline_env_categories=baseline_env_categories,
    )
    rt = (checks.get("runtime") or {}).get("details") or {}
    return {
        **outcome,
        "checks": checks,
        "metrics": compute_metrics(source, language, checks, sandbox_result.get("metrics")),
        "runtime": {
            "exit_code": rt.get("exit_code"),
            "stdout": rt.get("stdout") or "",
            "stderr": rt.get("stderr") or "",
            "duration_seconds": rt.get("duration_seconds"),
            "peak_memory_mb": rt.get("peak_memory_mb"),
            "timed_out": rt.get("timed_out", False),
        },
        "environment": {
            "sandbox": getattr(sandbox, "name", "unknown"),
            "sandbox_available": bool(sandbox_result.get("available")),
            "sandbox_reason": sandbox_result.get("reason"),
            "runner_version": sandbox_result.get("runner_version"),
            "sandbox_seconds": sandbox_result.get("total_seconds"),
        },
        "duration_seconds": round(time.time() - started, 2),
    }


def type_error_count(validation: dict | None) -> int | None:
    tc = ((validation or {}).get("checks") or {}).get("type_check") or {}
    if tc.get("status") in ("passed", "failed"):
        return tc.get("error_count")
    return None
