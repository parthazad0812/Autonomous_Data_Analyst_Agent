#!/usr/bin/env python3
"""
Sandbox runner — executes INSIDE the isolated code-sandbox container only.

Reads one JSON job from stdin:
    {"language": "python|javascript|typescript", "filename": "x.py", "code": "...",
     "module_type": "script|commonjs|module", "run_tests": bool, "runtime_timeout": 60}

Runs, as applicable: syntax check, runtime execution (with peak-memory measurement),
the file's own tests, static type checking and linting/complexity analysis.
Prints a single line "SANDBOX_RESULT:<json>" on stdout.

`runner.py --describe` prints the environment manifest (runtimes, tools, packages).
"""

import json
import os
import re
import signal
import subprocess
import sys
import time

SANDBOX = "/opt/sandbox"
NODE_BIN = f"{SANDBOX}/node_modules/.bin"
WORK = "/tmp/run"
BUILD = "/tmp/build"
CAP = 10_000
RUNNER_VERSION = "1"

ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "HOME": "/tmp",
    "LANG": "C.UTF-8",
    "MPLBACKEND": "Agg",
    "MPLCONFIGDIR": "/tmp/mpl",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONUNBUFFERED": "1",
    "PYTHONIOENCODING": "utf-8",
}


def cap(text: str, limit: int = CAP) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: limit // 2] + f"\n... [{len(text) - limit} characters truncated] ...\n" + text[-limit // 2:]


def run(cmd: list[str], timeout: float, cwd: str = WORK) -> dict:
    start = time.time()
    proc = subprocess.Popen(cmd, cwd=cwd, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, start_new_session=True)
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = proc.communicate()
    return {
        "code": proc.returncode,
        "stdout": out.decode("utf-8", "replace"),
        "stderr": err.decode("utf-8", "replace"),
        "timed_out": timed_out,
        "duration": round(time.time() - start, 3),
    }


def check(status: str, summary: str, error_count=None, **details) -> dict:
    return {"status": status, "summary": summary, "error_count": error_count, "details": details}


def skipped(reason: str) -> dict:
    return check("skipped", reason)


def measured_run(cmd: list[str], timeout: float) -> dict:
    """Run the user program under measure.py, which records the child's peak RSS."""
    meta_path = "/tmp/measure.json"
    if os.path.exists(meta_path):
        os.unlink(meta_path)
    r = run([sys.executable, f"{SANDBOX}/measure.py", meta_path, "--"] + cmd, timeout)
    meta = {}
    try:
        with open(meta_path) as f:
            meta = json.load(f)
    except (OSError, ValueError):
        pass
    exit_code = meta.get("exit_code", r["code"])
    killed_signal = -exit_code if isinstance(exit_code, int) and exit_code < 0 else None
    peak = round(meta["max_rss_kb"] / 1024, 2) if meta.get("max_rss_kb") else None
    if r["timed_out"]:
        status, summary = "failed", f"Execution exceeded the {timeout:.0f}s time limit and was terminated."
    elif exit_code == 0:
        status, summary = "passed", f"Exited with code 0 in {r['duration']:.2f}s."
    elif killed_signal == 9:
        status, summary = "failed", "Process was killed (SIGKILL) — most likely the sandbox memory limit."
    else:
        status, summary = "failed", f"Exited with code {exit_code}."
    return check(status, summary, None, exit_code=exit_code, timed_out=r["timed_out"],
                 killed_signal=killed_signal, duration_seconds=r["duration"], peak_memory_mb=peak,
                 stdout=cap(r["stdout"]), stderr=cap(r["stderr"]), command=" ".join(cmd[-2:]))


# ── ESLint (lint + cyclomatic complexity) ─────────────────────────────────────

_ESLINT_CONFIG = """
import {{ createRequire }} from "module";
const require = createRequire("{sandbox}/package.json");
const js = require("@eslint/js");
const globals = require("globals");
const tseslint = require("typescript-eslint");
const base = {{ languageOptions: {{ ecmaVersion: "latest", sourceType: "{source_type}",
  globals: {{ ...globals.node }} }} }};
export default {mode} === "complexity"
  ? [ {ts_parser} {{ ...base, rules: {{ complexity: ["warn", 0] }} }} ]
  : [ js.configs.recommended, {ts_recommended} base ];
"""


def eslint(path: str, language: str, source_type: str, mode: str) -> dict | None:
    is_ts = language == "typescript"
    cfg = _ESLINT_CONFIG.format(
        sandbox=SANDBOX, source_type=source_type, mode=json.dumps(mode),
        ts_parser="{ files: ['**/*.ts'], languageOptions: { parser: tseslint.parser } }," if is_ts else "",
        ts_recommended="...tseslint.configs.recommended," if is_ts else "",
    )
    cfg_path = f"{WORK}/eslint.{mode}.config.mjs"
    with open(cfg_path, "w") as f:
        f.write(cfg)
    r = run([f"{NODE_BIN}/eslint", "--config", cfg_path,
             "--format", "json", "--no-warn-ignored", path], timeout=60)
    try:
        return json.loads(r["stdout"])[0]
    except (ValueError, IndexError, KeyError):
        return {"_error": cap(r["stderr"] or r["stdout"], 2000)}


def lint_check(path: str, language: str, source_type: str) -> tuple[dict, dict]:
    res = eslint(path, language, source_type, "lint")
    if not res or "_error" in res:
        lint = check("unavailable", "ESLint could not run.", None, error=(res or {}).get("_error"))
    else:
        msgs = res.get("messages", [])
        errors = [m for m in msgs if m.get("severity") == 2]
        issues = [{"line": m.get("line"), "rule": m.get("ruleId"), "message": m.get("message"),
                   "severity": "error" if m.get("severity") == 2 else "warning"} for m in msgs[:100]]
        lint = check("passed" if not errors else "failed",
                     f"{len(errors)} error(s), {len(msgs) - len(errors)} warning(s) from ESLint.",
                     len(msgs), issues=issues, tool="eslint")

    comp = eslint(path, language, source_type, "complexity")
    values = []
    if comp and "_error" not in comp:
        for m in comp.get("messages", []):
            mm = re.search(r"complexity of (\d+)", m.get("message", ""))
            if m.get("ruleId") == "complexity" and mm:
                values.append(int(mm.group(1)))
    metrics = {"function_complexities": values}
    return lint, metrics


# ── TypeScript compiler ──────────────────────────────────────────────────────

_TSC_FLAGS = ["--strict", "--target", "es2022", "--module", "commonjs", "--moduleResolution", "node10",
              "--esModuleInterop", "--skipLibCheck", "--types", "node",
              "--typeRoots", f"{SANDBOX}/node_modules/@types", "--pretty", "false"]
_TSC_LINE = re.compile(r"^(.+?)\((\d+),(\d+)\): error TS(\d+): (.*)$")


def tsc_diagnostics(path: str) -> tuple[list[dict], dict]:
    r = run([f"{NODE_BIN}/tsc", "--noEmit", *_TSC_FLAGS, path], timeout=90)
    diags = []
    for line in (r["stdout"] + "\n" + r["stderr"]).splitlines():
        m = _TSC_LINE.match(line.strip())
        if m:
            diags.append({"line": int(m.group(2)), "column": int(m.group(3)),
                          "code": int(m.group(4)), "message": m.group(5)})
    return diags, r


# ── Language handlers ────────────────────────────────────────────────────────

def handle_python(job: dict, path: str) -> dict:
    checks: dict = {}
    code = job["code"]
    try:
        compile(code, job["filename"], "exec")
        checks["syntax"] = check("passed", "Python source compiles.", 0, tool="compile()")
    except SyntaxError as e:
        checks["syntax"] = check("failed", f"SyntaxError: {e.msg} (line {e.lineno})", 1,
                                 line=e.lineno, message=e.msg, tool="compile()")
        for name in ("runtime", "tests", "type_check"):
            checks[name] = skipped("Skipped because the syntax check failed.")
        return {"checks": checks, "metrics": {}}

    checks["runtime"] = measured_run([sys.executable, "-X", "utf8", job["filename"]], job["runtime_timeout"])

    if job.get("run_tests"):
        r = run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", WORK,
                 job["filename"]], timeout=90)
        out = r["stdout"] + r["stderr"]
        passed = sum(int(x) for x in re.findall(r"(\d+) passed", out))
        failed = sum(int(x) for x in re.findall(r"(\d+) (?:failed|error)", out))
        if r["timed_out"]:
            checks["tests"] = check("failed", "Test run timed out.", None, output=cap(out, 4000))
        elif r["code"] == 5:
            checks["tests"] = skipped("No tests were collected.")
        else:
            checks["tests"] = check("passed" if r["code"] == 0 else "failed",
                                    f"{passed} passed, {failed} failed (pytest).", failed,
                                    passed=passed, failed=failed, output=cap(out, 4000), tool="pytest")
    else:
        checks["tests"] = skipped("The file defines no test functions.")

    r = run([f"{NODE_BIN}/pyright", "--outputjson", job["filename"]], timeout=120)
    try:
        report = json.loads(r["stdout"])
        diags = [d for d in report.get("generalDiagnostics", []) if d.get("severity") == "error"]
        missing = [d for d in diags if d.get("rule") in ("reportMissingImports", "reportMissingModuleSource")]
        type_errors = [d for d in diags if d not in missing]
        issues = [{"line": d["range"]["start"]["line"] + 1, "rule": d.get("rule"), "message": d.get("message")}
                  for d in type_errors[:100]]
        checks["type_check"] = check(
            "passed" if not type_errors else "failed",
            f"{len(type_errors)} type error(s) (pyright)"
            + (f"; {len(missing)} unresolved import(s) excluded." if missing else "."),
            len(type_errors), issues=issues, unresolved_imports=[d.get("message") for d in missing],
            tool="pyright", version=report.get("version"))
    except ValueError:
        checks["type_check"] = check("unavailable", "Pyright did not produce a result.", None,
                                     error=cap(r["stderr"] or r["stdout"], 2000))
    return {"checks": checks, "metrics": {}}


def handle_javascript(job: dict, path: str) -> dict:
    checks: dict = {}
    source_type = "module" if job.get("module_type") == "module" else "commonjs"
    r = run(["node", "--check", path], timeout=30)
    if r["code"] != 0:
        checks["syntax"] = check("failed", (r["stderr"].strip().splitlines() or ["Syntax error"])[-1][:300], 1,
                                 output=cap(r["stderr"], 3000), tool="node --check")
        for name in ("runtime", "tests"):
            checks[name] = skipped("Skipped because the syntax check failed.")
        checks["type_check"] = skipped("JavaScript is dynamically typed; no static type check applies.")
        checks["lint"] = skipped("Skipped because the syntax check failed.")
        return {"checks": checks, "metrics": {}}
    checks["syntax"] = check("passed", "node --check succeeded.", 0, tool="node --check")
    checks["runtime"] = measured_run(["node", path], job["runtime_timeout"])
    checks["tests"] = _node_tests(path) if job.get("run_tests") else skipped("The file defines no node:test tests.")
    checks["type_check"] = skipped("JavaScript is dynamically typed; no static type check applies.")
    checks["lint"], metrics = lint_check(path, "javascript", source_type)
    return {"checks": checks, "metrics": metrics}


def handle_typescript(job: dict, path: str) -> dict:
    checks: dict = {}
    diags, raw = tsc_diagnostics(path)
    syntax = [d for d in diags if 1000 <= d["code"] < 2000]
    missing = [d for d in diags if d["code"] in (2307, 2792)]
    types = [d for d in diags if d not in syntax and d not in missing]
    if syntax:
        checks["syntax"] = check("failed", f"{len(syntax)} syntax error(s): {syntax[0]['message'][:200]}",
                                 len(syntax), issues=syntax[:50], tool="tsc")
    else:
        checks["syntax"] = check("passed", "TypeScript source parses.", 0, tool="tsc")
    checks["type_check"] = check(
        "passed" if not types else "failed",
        f"{len(types)} type error(s) (tsc --strict)"
        + (f"; {len(missing)} unresolved module(s) excluded." if missing else "."),
        len(types), issues=types[:100], unresolved_imports=[d["message"] for d in missing], tool="tsc")
    if syntax:
        for name in ("runtime", "tests", "lint"):
            checks[name] = skipped("Skipped because the syntax check failed.")
        return {"checks": checks, "metrics": {}}

    os.makedirs(BUILD, exist_ok=True)
    run([f"{NODE_BIN}/tsc", *_TSC_FLAGS, "--outDir", BUILD, "--noEmitOnError", "false", path], timeout=90)
    built = os.path.join(BUILD, os.path.splitext(os.path.basename(path))[0] + ".js")
    if not os.path.exists(built):
        checks["runtime"] = check("failed", "TypeScript compilation produced no JavaScript output.", None,
                                  exit_code=None, stderr=cap(raw["stdout"] + raw["stderr"], 3000))
        checks["tests"] = skipped("Skipped because compilation failed.")
    else:
        checks["runtime"] = measured_run(["node", built], job["runtime_timeout"])
        checks["tests"] = _node_tests(built) if job.get("run_tests") else skipped(
            "The file defines no node:test tests.")
    checks["lint"], metrics = lint_check(path, "typescript", "module")
    return {"checks": checks, "metrics": metrics}


def _node_tests(path: str) -> dict:
    r = run(["node", "--test", path], timeout=90)
    out = r["stdout"] + r["stderr"]
    passed = sum(int(x) for x in re.findall(r"^# pass (\d+)", out, re.MULTILINE))
    failed = sum(int(x) for x in re.findall(r"^# fail (\d+)", out, re.MULTILINE))
    if r["timed_out"]:
        return check("failed", "Test run timed out.", None, output=cap(out, 4000))
    return check("passed" if r["code"] == 0 else "failed", f"{passed} passed, {failed} failed (node:test).",
                 failed, passed=passed, failed=failed, output=cap(out, 4000), tool="node --test")


# ── Manifest ─────────────────────────────────────────────────────────────────

def describe() -> dict:
    import importlib.metadata as md
    import pkgutil

    def version(cmd):
        r = run(cmd, timeout=30, cwd="/tmp")
        return (r["stdout"] or r["stderr"]).strip().splitlines()[0] if r["code"] == 0 else None

    modules = sorted({m.name for m in pkgutil.iter_modules() if not m.name.startswith("_")})
    dists = sorted({d.metadata["Name"] for d in md.distributions() if d.metadata["Name"]})
    return {
        "runner_version": RUNNER_VERSION,
        "python_version": sys.version.split()[0],
        "node_version": version(["node", "--version"]),
        "tools": {
            "tsc": version([f"{NODE_BIN}/tsc", "--version"]),
            "eslint": version([f"{NODE_BIN}/eslint", "--version"]),
            "pyright": version([f"{NODE_BIN}/pyright", "--version"]),
            "pytest": version([sys.executable, "-m", "pytest", "--version"]),
        },
        "python_modules": modules,
        "python_distributions": dists,
        "node_packages": [],  # user code can only use Node.js built-in modules
        "limits": {"network": "disabled", "filesystem": "read-only root, 256 MB /tmp", "user": "nobody"},
    }


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--describe":
        print("SANDBOX_RESULT:" + json.dumps(describe()))
        return

    job = json.loads(sys.stdin.read())
    os.makedirs(WORK, exist_ok=True)
    os.makedirs("/tmp/mpl", exist_ok=True)
    filename = os.path.basename(job["filename"])
    path = os.path.join(WORK, filename)
    with open(path, "w", encoding="utf-8") as f:
        f.write(job["code"])
    if job["language"] in ("javascript", "typescript"):
        module_type = "module" if job.get("module_type") == "module" and job["language"] == "javascript" else "commonjs"
        with open(os.path.join(WORK, "package.json"), "w") as f:
            json.dump({"type": module_type, "private": True}, f)

    handler = {"python": handle_python, "javascript": handle_javascript,
               "typescript": handle_typescript}[job["language"]]
    started = time.time()
    try:
        result = handler(job, path)
        result["runner_error"] = None
    except Exception as e:  # report runner faults as environment problems, never as code results
        result = {"checks": {}, "metrics": {}, "runner_error": f"{type(e).__name__}: {e}"}
    result["runner_version"] = RUNNER_VERSION
    result["total_seconds"] = round(time.time() - started, 3)
    print("SANDBOX_RESULT:" + json.dumps(result))


if __name__ == "__main__":
    main()
