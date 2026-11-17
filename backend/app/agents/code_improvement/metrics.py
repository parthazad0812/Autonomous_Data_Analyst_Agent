"""
Measured code metrics. Every value carries its source tool; values that could not be
measured are reported as unavailable with a reason — never estimated.

Static analysis here (ast, radon, ruff) only parses the source; it never executes it.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys


def metric(value, unit: str = "", source: str = "", note: str | None = None) -> dict:
    return {"value": value, "unit": unit, "source": source, "available": value is not None, "note": note}


def unavailable(reason: str) -> dict:
    return {"value": None, "unit": "", "source": "", "available": False, "note": reason}


# ── Line counts ──────────────────────────────────────────────────────────────

def line_counts(source: str, language: str) -> dict:
    lines = source.split("\n")
    blank = comment = code = 0
    in_block = False
    for raw in lines:
        s = raw.strip()
        if not s:
            blank += 1
            continue
        if language == "python":
            if s.startswith("#"):
                comment += 1
            else:
                code += 1
            continue
        if in_block:
            comment += 1
            if "*/" in s:
                in_block = False
            continue
        if s.startswith("//"):
            comment += 1
        elif s.startswith("/*"):
            comment += 1
            in_block = "*/" not in s
        else:
            code += 1
    return {"total": len(lines), "code": code, "comment": comment, "blank": blank}


# ── Duplication ──────────────────────────────────────────────────────────────

_TRIVIAL = re.compile(r"^[\s{}()\[\];,]*$|^(else|try|finally|pass|return|break|continue)\s*:?$")


def duplication(source: str, window: int = 4) -> dict:
    """Share of code lines that belong to a repeated block of `window` consecutive normalized lines."""
    norm = []
    for i, raw in enumerate(source.split("\n")):
        s = re.sub(r"\s+", " ", raw.strip())
        if not s or s.startswith(("#", "//")) or _TRIVIAL.match(s):
            continue
        norm.append((i, s))
    if len(norm) < window * 2:
        return {"duplicated_lines": 0, "code_lines": len(norm), "pct": 0.0}
    seen: dict[str, list[int]] = {}
    for k in range(len(norm) - window + 1):
        h = hashlib.md5("\n".join(s for _, s in norm[k:k + window]).encode()).hexdigest()
        seen.setdefault(h, []).append(k)
    dup = set()
    for starts in seen.values():
        if len(starts) > 1:
            for k in starts:
                dup.update(norm[j][0] for j in range(k, k + window))
    return {"duplicated_lines": len(dup), "code_lines": len(norm),
            "pct": round(100.0 * len(dup) / len(norm), 1) if norm else 0.0}


# ── Python static analysis ───────────────────────────────────────────────────

def python_static(source: str) -> dict | None:
    try:
        from radon.complexity import cc_visit
        from radon.metrics import mi_visit
        from radon.visitors import ComplexityVisitor
    except ImportError:
        return None
    try:
        blocks = cc_visit(source)
        mi = mi_visit(source, multi=True)
        module_cc = ComplexityVisitor.from_code(source).complexity  # top-level (script) code
    except Exception:  # radon raises on unparsable source
        return None
    per = [{"name": b.name, "line": b.lineno, "complexity": b.complexity} for b in blocks]
    # Script-style code has its logic at module level; count it as its own block so that
    # scripts and refactored function-based versions remain comparable.
    has_top_level_logic = module_cc > 1 or not per
    if has_top_level_logic:
        per.append({"name": "<module>", "line": 1, "complexity": module_cc})
    values = [b["complexity"] for b in per]
    return {
        "functions": per,
        "avg_complexity": round(sum(values) / len(values), 2) if values else None,
        "max_complexity": max(values) if values else None,
        "maintainability_index": round(mi, 1),
    }


_RUFF_RULES = "E4,E7,E9,F,B,W6"
_ruff_cmd: list[str] | None = None


def _ruff() -> list[str]:
    """The ruff binary itself (avoids a Python start-up per call); falls back to `python -m ruff`."""
    global _ruff_cmd
    if _ruff_cmd is None:
        try:
            from ruff.__main__ import find_ruff_bin
            _ruff_cmd = [find_ruff_bin()]
        except Exception:
            _ruff_cmd = [sys.executable, "-m", "ruff"]
    return _ruff_cmd


def ruff_lint(source: str, filename: str) -> dict:
    """Ruff lint as a check result (ruff parses only; it never executes the code)."""
    try:
        r = subprocess.run(
            [*_ruff(), "check", "--isolated", "--no-cache", "--output-format", "json",
             "--select", _RUFF_RULES, "--stdin-filename", filename, "-"],
            input=source, capture_output=True, text=True, timeout=60, encoding="utf-8",
        )
        items = json.loads(r.stdout or "[]")
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        return {"status": "unavailable", "summary": f"Ruff could not run: {e}", "error_count": None,
                "details": {"tool": "ruff"}}
    if r.returncode not in (0, 1):
        return {"status": "unavailable", "summary": "Ruff failed to analyse the file.", "error_count": None,
                "details": {"tool": "ruff", "error": (r.stderr or "")[-1000:]}}
    issues = [{"line": i.get("location", {}).get("row"), "rule": i.get("code"), "message": i.get("message"),
               "severity": "error" if (i.get("code") or "").startswith(("E9", "F")) else "warning"}
              for i in items[:100]]
    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"status": "passed" if errors == 0 else "failed",
            "summary": f"{len(items)} issue(s) from Ruff ({errors} error-level, rules {_RUFF_RULES}).",
            "error_count": len(items), "details": {"tool": "ruff", "issues": issues, "rules": _RUFF_RULES}}


# ── Aggregate ────────────────────────────────────────────────────────────────

def compute_metrics(source: str, language: str, checks: dict, sandbox_metrics: dict | None) -> dict:
    lc = line_counts(source, language)
    dup = duplication(source)
    out: dict[str, dict] = {
        "lines_total": metric(lc["total"], "lines", "line count"),
        "lines_of_code": metric(lc["code"], "lines", "line count (non-blank, non-comment)"),
        "comment_lines": metric(lc["comment"], "lines", "line count"),
        "duplication_pct": metric(dup["pct"], "%", "4-line normalized block hashing",
                                  f"{dup['duplicated_lines']} of {dup['code_lines']} lines in repeated blocks"),
    }

    if language == "python":
        st = python_static(source)
        if st:
            out["avg_complexity"] = metric(st["avg_complexity"], "", "radon cyclomatic complexity",
                                           "Blocks include module-level code as '<module>'.")
            out["max_complexity"] = metric(st["max_complexity"], "", "radon cyclomatic complexity")
            out["maintainability_index"] = metric(st["maintainability_index"], "/100", "radon MI")
            out["function_count"] = metric(sum(1 for f in st["functions"] if f["name"] != "<module>"), "",
                                           "radon (functions, methods, classes)")
        else:
            reason = "Source does not parse; complexity cannot be measured."
            for k in ("avg_complexity", "max_complexity", "maintainability_index", "function_count"):
                out[k] = unavailable(reason)
    else:
        values = (sandbox_metrics or {}).get("function_complexities")
        if values is not None:
            out["avg_complexity"] = metric(round(sum(values) / len(values), 2) if values else None, "",
                                           "eslint complexity rule",
                                           None if values else "No functions found.")
            out["max_complexity"] = metric(max(values) if values else None, "", "eslint complexity rule")
            out["function_count"] = metric(len(values), "", "eslint complexity rule")
        else:
            reason = "Measured inside the sandbox (ESLint), which was unavailable or could not parse the file."
            for k in ("avg_complexity", "max_complexity", "function_count"):
                out[k] = unavailable(reason)
        out["maintainability_index"] = unavailable("Maintainability index is computed for Python only.")

    lint = checks.get("lint") or {}
    out["lint_issues"] = (metric(lint["error_count"], "issues", (lint.get("details") or {}).get("tool", "linter"))
                          if lint.get("error_count") is not None else unavailable(lint.get("summary") or "Not run."))
    tc = checks.get("type_check") or {}
    if language == "javascript":
        out["type_errors"] = unavailable("JavaScript has no static type checking.")
    else:
        out["type_errors"] = (metric(tc["error_count"], "errors", (tc.get("details") or {}).get("tool", ""))
                              if tc.get("error_count") is not None and tc.get("status") in ("passed", "failed")
                              else unavailable(tc.get("summary") or "Not run."))

    rt = checks.get("runtime") or {}
    rd = rt.get("details") or {}
    if rt.get("status") == "passed":
        out["runtime_seconds"] = metric(rd.get("duration_seconds"), "s", "sandbox wall clock (single run)",
                                        "Single measurement; includes interpreter start-up.")
        out["peak_memory_mb"] = (metric(rd.get("peak_memory_mb"), "MB", "sandbox max RSS")
                                 if rd.get("peak_memory_mb") is not None else unavailable("Not reported."))
    else:
        reason = "Execution did not complete successfully." if rt else "Execution was not performed."
        out["runtime_seconds"] = unavailable(reason)
        out["peak_memory_mb"] = unavailable(reason)

    tests = checks.get("tests") or {}
    td = tests.get("details") or {}
    if tests.get("status") in ("passed", "failed") and "passed" in td:
        out["tests_passed"] = metric(td.get("passed"), "tests", td.get("tool", ""))
        out["tests_failed"] = metric(td.get("failed"), "tests", td.get("tool", ""))
    else:
        reason = tests.get("summary") or "No tests available."
        out["tests_passed"] = unavailable(reason)
        out["tests_failed"] = unavailable(reason)
    return out


METRIC_LABELS = {
    "lines_total": "Total lines",
    "lines_of_code": "Lines of code",
    "comment_lines": "Comment lines",
    "duplication_pct": "Code duplication",
    "avg_complexity": "Avg cyclomatic complexity",
    "max_complexity": "Max cyclomatic complexity",
    "maintainability_index": "Maintainability index",
    "function_count": "Functions / blocks",
    "lint_issues": "Lint issues",
    "type_errors": "Type errors",
    "runtime_seconds": "Execution time",
    "peak_memory_mb": "Peak memory",
    "tests_passed": "Tests passed",
    "tests_failed": "Tests failed",
}

# For the comparative table: direction in which a change is an improvement.
LOWER_IS_BETTER = {"duplication_pct", "avg_complexity", "max_complexity", "lint_issues", "type_errors",
                   "runtime_seconds", "peak_memory_mb", "tests_failed"}
HIGHER_IS_BETTER = {"maintainability_index", "tests_passed"}
