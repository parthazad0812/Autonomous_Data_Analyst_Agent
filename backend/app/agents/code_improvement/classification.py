"""
Failure classification: separates genuine code defects (which the LLM is asked to
repair) from environment problems (missing dependency, missing input file, sandbox
restriction, resource limit, unavailable sandbox), which must not be "fixed" by
rewriting code and must not consume repair attempts.

An environment-type failure IS treated as a code defect when the generated code
introduced it — e.g. it imports a package the input version did not use, or it
times out although the original ran within limits.
"""

from __future__ import annotations

import re

CODE_CATEGORIES = {"syntax", "runtime_error", "test_failure", "type_regression", "llm_output_invalid"}
ENVIRONMENT_CATEGORIES = {
    "dependency_missing", "missing_input", "resource_limit", "sandbox_restriction",
    "environment_unavailable", "sandbox_error",
}

CATEGORY_LABELS = {
    "syntax": "Syntax error",
    "runtime_error": "Runtime error (code defect)",
    "test_failure": "Test failure",
    "type_regression": "Type-check regression",
    "llm_output_invalid": "Invalid LLM output",
    "dependency_missing": "Missing dependency (environment)",
    "missing_input": "Missing input file (environment)",
    "resource_limit": "Resource limit (time/memory)",
    "sandbox_restriction": "Sandbox restriction (network/filesystem)",
    "environment_unavailable": "Execution environment unavailable",
    "sandbox_error": "Sandbox infrastructure error",
}

_PY_MODULE = re.compile(r"ModuleNotFoundError: No module named '([\w.]+)'")
_JS_MODULE = re.compile(r"Cannot find (?:module|package) '([^']+)'")
# Error-code tokens are matched case-sensitively on word boundaries ("FileNotFoundError"
# must not match Node's ENOTFOUND).
_NETWORK = re.compile(
    r"(gaierror|Temporary failure in name resolution|Network is unreachable|\bgetaddrinfo\b|\bENOTFOUND\b|"
    r"\bEAI_AGAIN\b|\bECONNREFUSED\b|Failed to establish a new connection|NewConnectionError|URLError|"
    r"Name or service not known)")
_FS_RESTRICTION = re.compile(r"(Read-only file system|\bEROFS\b|\bEACCES\b|PermissionError)")
_MISSING_FILE = re.compile(r"(FileNotFoundError|No such file or directory|\bENOENT\b)")
_MEMORY = re.compile(r"(MemoryError|JavaScript heap out of memory|Cannot allocate memory)")


def last_error_line(text: str) -> str:
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    for line in reversed(lines):
        if re.search(r"(Error|Exception|error TS\d+|Traceback)", line):
            return line[:400]
    return lines[-1][:400] if lines else ""


def classify_runtime_failure(runtime: dict, input_imports: set[str], baseline_env_categories: set[str]) -> dict:
    """Classify a failed runtime check. Returns {category, message, repairable, detail}."""
    d = runtime.get("details") or {}
    stderr = (d.get("stderr") or "") + "\n" + (d.get("stdout") or "")[-2000:]
    message = last_error_line(d.get("stderr") or "") or runtime.get("summary", "Execution failed")

    if d.get("timed_out"):
        return _env("resource_limit", runtime.get("summary") or "Execution timed out.", baseline_env_categories)
    if d.get("killed_signal") == 9 or _MEMORY.search(stderr):
        return _env("resource_limit", "Execution exceeded the sandbox memory limit.", baseline_env_categories)

    m = _PY_MODULE.search(stderr) or _JS_MODULE.search(stderr)
    if m:
        module = m.group(1)
        top = module.split("/")[0].split(".")[0] if not module.startswith("@") else "/".join(module.split("/")[:2])
        introduced = top not in input_imports and module not in input_imports
        return {
            "category": "dependency_missing",
            "message": f"Module '{module}' is not available in the sandbox. {message}",
            "repairable": introduced,
            "detail": {"module": module, "introduced_by_generated_code": introduced},
        }
    if _NETWORK.search(stderr):
        return _env("sandbox_restriction", f"Network access is disabled in the sandbox. {message}",
                    baseline_env_categories)
    if _FS_RESTRICTION.search(stderr):
        return _env("sandbox_restriction", f"Filesystem write outside /tmp is not permitted. {message}",
                    baseline_env_categories)
    if _MISSING_FILE.search(stderr):
        return _env("missing_input", f"A required input file is not available in the sandbox. {message}",
                    baseline_env_categories)
    return {"category": "runtime_error", "message": message, "repairable": True, "detail": {}}


def _env(category: str, message: str, baseline_env_categories: set[str]) -> dict:
    # The original program had the same environment problem -> environment issue, not a code defect.
    introduced = category not in baseline_env_categories
    return {"category": category, "message": message, "repairable": introduced,
            "detail": {"introduced_by_generated_code": introduced}}


def evaluate_validation(checks: dict, sandbox_available: bool, sandbox_reason: str | None,
                        runner_error: str | None, input_type_errors: int | None,
                        input_imports: set[str], baseline_env_categories: set[str]) -> dict:
    """
    Decide the outcome of one execution attempt from its check results.

    status: passed | failed | environment_blocked | unvalidated
    A version is "passed" only if syntax and runtime passed, the file's own tests (if any)
    passed and the type-check did not regress relative to the input version.
    """
    syntax = checks.get("syntax") or {}
    if syntax.get("status") == "failed":
        return _outcome("failed", "syntax", syntax.get("summary", "Syntax error"), True)

    if not sandbox_available:
        return _outcome("unvalidated", "environment_unavailable",
                        f"Runtime validation unavailable: {sandbox_reason}", False)
    if runner_error:
        return _outcome("environment_blocked", "sandbox_error", runner_error, False)

    runtime = checks.get("runtime") or {}
    env_block = None
    if runtime.get("status") == "failed":
        c = classify_runtime_failure(runtime, input_imports, baseline_env_categories)
        if c["repairable"]:
            return _outcome("failed", c["category"] if c["category"] in CODE_CATEGORIES else c["category"],
                            c["message"], True, c["detail"])
        env_block = c

    tests = checks.get("tests") or {}
    if tests.get("status") == "failed":
        return _outcome("failed", "test_failure", tests.get("summary", "Tests failed"), True)

    tc = checks.get("type_check") or {}
    if (tc.get("status") in ("passed", "failed") and input_type_errors is not None
            and tc.get("error_count") is not None and tc["error_count"] > input_type_errors):
        return _outcome("failed", "type_regression",
                        f"Type errors increased from {input_type_errors} to {tc['error_count']}.", True)

    if env_block:
        return _outcome("environment_blocked", env_block["category"], env_block["message"], False,
                        env_block["detail"])
    if runtime.get("status") != "passed":
        return _outcome("environment_blocked", "sandbox_error", "Runtime check did not run.", False)
    return _outcome("passed", None, None, False)


def _outcome(status, category, message, repairable, detail=None) -> dict:
    return {"status": status, "error_category": category, "error_message": message,
            "repairable": repairable, "detail": detail or {}}
