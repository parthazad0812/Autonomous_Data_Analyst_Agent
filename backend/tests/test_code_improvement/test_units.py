"""Unit tests: upload validation, language detection, classification, diffing, metrics, parsing, capabilities."""

import pytest

from app.agents.code_improvement import capabilities as caps
from app.agents.code_improvement.classification import classify_runtime_failure, evaluate_validation
from app.agents.code_improvement.diffing import compute_diff, hunks_overlapping, parse_line_range
from app.agents.code_improvement.environment import classify_imports, detect_entry_point, js_imports, python_imports
from app.agents.code_improvement.language import (
    SourceValidationError, detect_js_module_type, detect_language, inspect_source, sanitize_filename,
)
from app.agents.code_improvement.llm_io import parse_generation, parse_json_object
from app.agents.code_improvement.metrics import compute_metrics, duplication, line_counts, ruff_lint


# ── Upload validation & language detection ───────────────────────────────────

@pytest.mark.parametrize("name,lang", [("a.py", "python"), ("b.js", "javascript"), ("c.mjs", "javascript"),
                                       ("d.cjs", "javascript"), ("e.ts", "typescript"), ("F.PY", "python")])
def test_detect_language(name, lang):
    assert detect_language(name) == lang


@pytest.mark.parametrize("name,fragment", [("x.ipynb", "notebooks"), ("x.zip", "single source file"),
                                           ("x.exe", "never accepted"), ("x.rb", "Unsupported"), ("noext", "(none)")])
def test_unsupported_types_are_rejected_with_reason(name, fragment):
    with pytest.raises(SourceValidationError) as e:
        detect_language(name)
    assert fragment in str(e.value)


def test_inspect_source_rejects_empty_binary_large_and_too_many_lines():
    with pytest.raises(SourceValidationError, match="empty"):
        inspect_source("a.py", b"", 512, 4000)
    with pytest.raises(SourceValidationError, match="whitespace"):
        inspect_source("a.py", b"  \n\n", 512, 4000)
    with pytest.raises(SourceValidationError, match="binary"):
        inspect_source("a.py", b"print(1)\x00", 512, 4000)
    with pytest.raises(SourceValidationError) as e:
        inspect_source("a.py", b"x = 1\n" * 200_000, 512, 400_000)
    assert e.value.status_code == 413
    with pytest.raises(SourceValidationError, match="lines"):
        inspect_source("a.py", b"x = 1\n" * 50, 512, 10)
    with pytest.raises(SourceValidationError, match="UTF-8"):
        inspect_source("a.py", "é".encode("latin-1"), 512, 4000)


def test_inspect_source_metadata_and_warnings():
    info = inspect_source("../../etc/my script.py", b"import os\r\nAPI_KEY = 'abcd1234efgh5678'\r\nprint(1)\r\n",
                          512, 4000)
    assert info.filename == "my_script.py"            # path components stripped, unsafe chars replaced
    assert info.language == "python" and info.line_count == 3
    assert "\r" not in info.source and len(info.sha256) == 64
    assert any("credential" in w for w in info.warnings)
    broken = inspect_source("b.py", b"def f(:\n  pass\n", 512, 4000)
    assert broken.parse_ok is False and "SyntaxError" in broken.parse_error


def test_js_module_type_and_filename_sanitizing():
    assert detect_js_module_type("import fs from 'fs'\n", ".js") == "module"
    assert detect_js_module_type("const fs = require('fs')\n", ".js") == "commonjs"
    assert detect_js_module_type("x", ".mjs") == "module"
    assert sanitize_filename("C:\\Users\\me\\evil<>.py") == "evil_.py"


# ── Environment inspection ───────────────────────────────────────────────────

def test_import_detection_and_classification():
    py = "import os, numpy as np\nfrom pandas import DataFrame\nfrom . import local\nimport torchx.nn\n"
    assert python_imports(py) == ["numpy", "os", "pandas", "torchx"]
    manifest = {"python_modules": ["numpy", "pandas"]}
    c = classify_imports("python", python_imports(py), manifest)
    assert c["standard_library"] == ["os"] and c["missing"] == ["torchx"]
    assert sorted(c["third_party_available"]) == ["numpy", "pandas"]
    js = "import fs from 'node:fs';\nconst x = require('lodash/fp');\nimport y from './util.js';\nimport('@scope/pkg/sub')"
    assert js_imports(js) == ["./util.js", "@scope/pkg", "lodash", "node:fs"]
    cj = classify_imports("javascript", js_imports(js), {"node_packages": []})
    assert cj["missing"] == ["@scope/pkg", "lodash"] and cj["local_imports"] == ["./util.js"]
    unknown = classify_imports("python", ["numpy"], None)
    assert unknown["unverified"] == ["numpy"] and not unknown["manifest_known"]


def test_entry_point_detection():
    assert detect_entry_point("python", "def f():\n    pass\n")["executes_on_run"] is False
    assert detect_entry_point("python", "def f():\n    pass\nif __name__ == '__main__':\n    f()\n")["executes_on_run"]
    assert detect_entry_point("javascript", "function f(){}\nf();\n")["executes_on_run"]


# ── Classification ───────────────────────────────────────────────────────────

def _rt(stderr="", **kw):
    return {"status": "failed", "summary": "Exited with code 1.", "details": {"stderr": stderr, **kw}}


def test_runtime_failure_classification():
    assert classify_runtime_failure(_rt("ZeroDivisionError: division by zero"), set(), set())["category"] == "runtime_error"
    dep = classify_runtime_failure(_rt("ModuleNotFoundError: No module named 'torchx'"), {"torchx"}, set())
    assert dep["category"] == "dependency_missing" and dep["repairable"] is False   # original also imports it
    new_dep = classify_runtime_failure(_rt("ModuleNotFoundError: No module named 'torchx'"), set(), set())
    assert new_dep["repairable"] is True                                             # introduced by generated code
    assert classify_runtime_failure(_rt("Error: Cannot find module 'lodash'"), {"lodash"}, set())["category"] == "dependency_missing"
    net = classify_runtime_failure(_rt("socket.gaierror: Temporary failure in name resolution"), set(), {"sandbox_restriction"})
    assert net["category"] == "sandbox_restriction" and not net["repairable"]
    miss = classify_runtime_failure(_rt("FileNotFoundError: [Errno 2] No such file or directory: 'data.csv'"), set(),
                                    {"missing_input"})
    assert miss["category"] == "missing_input" and not miss["repairable"]
    timeout = classify_runtime_failure(_rt(timed_out=True), set(), set())
    assert timeout["category"] == "resource_limit" and timeout["repairable"]        # original did not time out
    oom = classify_runtime_failure(_rt(killed_signal=9), set(), {"resource_limit"})
    assert oom["category"] == "resource_limit" and not oom["repairable"]


def _checks(syntax="passed", runtime="passed", tests="skipped", type_status="passed", type_count=0, stderr=""):
    return {"syntax": {"status": syntax, "summary": "s"},
            "runtime": {"status": runtime, "summary": "r", "details": {"stderr": stderr}},
            "tests": {"status": tests, "summary": "t"},
            "type_check": {"status": type_status, "summary": "tc", "error_count": type_count}}


def test_evaluate_validation_rules():
    ev = lambda checks, **kw: evaluate_validation(checks, kw.get("avail", True), "reason", kw.get("runner"),
                                                 kw.get("input_te"), set(), set())
    assert ev(_checks())["status"] == "passed"
    assert ev(_checks(syntax="failed"))["error_category"] == "syntax"
    r = ev(_checks(), avail=False)
    assert r["status"] == "unvalidated" and r["repairable"] is False                # never "passed" without running
    assert ev(_checks(), runner="boom")["status"] == "environment_blocked"
    assert ev(_checks(runtime="failed", stderr="ValueError: x"))["error_category"] == "runtime_error"
    assert ev(_checks(tests="failed"))["error_category"] == "test_failure"
    assert ev(_checks(type_status="failed", type_count=3), input_te=1)["error_category"] == "type_regression"
    assert ev(_checks(type_status="failed", type_count=1), input_te=3)["status"] == "passed"   # fewer is fine
    blocked = evaluate_validation(_checks(runtime="failed", stderr="FileNotFoundError: x"), True, None, None, None,
                                  set(), {"missing_input"})
    assert blocked["status"] == "environment_blocked" and blocked["error_category"] == "missing_input"


# ── Diffing & metrics ────────────────────────────────────────────────────────

def test_compute_diff_hunks():
    old = "a\nb\nc\nd\n"
    new = "a\nB\nc\nd\ne\n"
    d = compute_diff(old, new, "v0", "v1")
    types = [h["type"] for h in d["hunks"]]
    assert types == ["modified", "added"]
    assert d["stats"]["lines_added"] == 2 and d["stats"]["lines_removed"] == 1
    assert d["hunks"][0]["old_code"] == "b" and d["hunks"][0]["new_code"] == "B"
    assert "-b" in d["unified"] and "+B" in d["unified"]
    assert compute_diff("x", "x", "a", "b")["identical"] is True
    assert parse_line_range("L12-L30") == (12, 30) and parse_line_range("7") == (7, 7) and parse_line_range(None) is None
    assert hunks_overlapping(d, (2, 2)) == [0]


def test_metrics_are_measured_or_marked_unavailable():
    src = "def f(x):\n    # comment\n    if x:\n        return 1\n    return 2\n"
    lc = line_counts(src, "python")
    assert lc["comment"] == 1 and lc["code"] == 4
    assert duplication("x = 1\n" * 3)["pct"] == 0.0
    lint = ruff_lint("import os\n", "a.py")
    assert lint["status"] == "failed" and lint["error_count"] == 1 and lint["details"]["issues"][0]["rule"] == "F401"
    m = compute_metrics(src, "python", {"lint": lint, "runtime": {"status": "failed"}}, None)
    assert m["max_complexity"]["value"] == 2 and m["max_complexity"]["source"].startswith("radon")
    assert m["runtime_seconds"]["available"] is False and m["runtime_seconds"]["value"] is None
    js = compute_metrics("function f(){}\n", "javascript", {}, None)
    assert js["type_errors"]["available"] is False and js["maintainability_index"]["available"] is False
    js2 = compute_metrics("function f(){}\n", "javascript", {}, {"function_complexities": [1, 3]})
    assert js2["avg_complexity"]["value"] == 2.0 and js2["max_complexity"]["value"] == 3


# ── LLM output parsing ───────────────────────────────────────────────────────

def test_parse_generation_variants():
    g = parse_generation("<<<CODE>>>\nprint(1)\n<<<END_CODE>>>\n<<<META>>>\n{\"summary\": \"s\"}\n<<<END_META>>>")
    assert g.code == "print(1)\n" and g.meta["summary"] == "s"
    fenced = parse_generation("Here:\n```python\nprint(2)\n```")
    assert fenced.code == "print(2)\n"
    assert parse_generation("<<<NO_CHANGE>>>\n<<<META>>>{\"summary\": \"ok\"}<<<END_META>>>").no_change
    bad = parse_generation("no code at all")
    assert bad.code is None and bad.parse_error
    assert parse_json_object("```json\n{\"a\": 1}\n```") == {"a": 1}
    assert parse_json_object("prefix {\"a\": 2} suffix") == {"a": 2}
    assert parse_json_object('{"a": [1, 2,], }') == {"a": [1, 2]}          # trailing commas repaired
    assert parse_json_object("nope") is None


def test_parse_generation_tolerates_marker_variants_and_truncation():
    v = parse_generation("<<< CODE >>>\nx = 1\n<<<END CODE>>>\n<<<META>>>{\"summary\": \"s\"}<<<END_META>>>")
    assert v.code == "x = 1\n" and v.meta["summary"] == "s"
    cut = parse_generation("<<<CODE>>>\ndef f():\n    return 1\n")            # output cut off before END marker
    assert cut.code.startswith("def f():") and "truncated" in cut.meta["parser_note"]
    before_meta = parse_generation("<<<CODE>>>\ny = 2\n<<<META>>>\n{\"summary\": \"m\"}")
    assert before_meta.code == "y = 2\n" and before_meta.meta["summary"] == "m"
    # real model outputs: one closing bracket, and marker text quoted inside META
    short = parse_generation("<<<CODE>\nconst a = 1;\n<<<END_CODE>\n<<<META>>>\n{\"errors_addressed\": "
                             "[\"The response did not contain a <<<CODE>>> section.\"]}\n<<<END_META>>>")
    assert short.code == "const a = 1;\n" and "parser_note" not in short.meta
    quoted = parse_generation("<<<CODE>>>\nx = '<<<CODE>>> inside a string'\n<<<END_CODE>>>")
    assert quoted.code == "x = '<<<CODE>>> inside a string'\n"
    empty = parse_generation("   ")
    assert empty.code is None and "empty" in empty.parse_error
    prose = parse_generation("Sorry, I cannot help with that request today.")
    assert "Response excerpt: Sorry" in prose.parse_error                    # raw excerpt kept for diagnosis


def test_script_style_code_gets_module_level_complexity():
    script = "total = 0\nfor i in range(10):\n    if i % 2:\n        total += i\nprint(total)\n"
    m = compute_metrics(script, "python", {}, None)
    assert m["max_complexity"]["value"] == 3 and m["function_count"]["value"] == 0


# ── Capability selection ─────────────────────────────────────────────────────

def test_capability_rules_select_relevant_reviews():
    ids = lambda r: {x["id"] for x in r}
    data = caps.detect_by_rules("python", ["pandas", "scipy"], "", "speed it up", "", "use a t-test")
    assert {"data_analysis_review", "statistical_review"} <= ids(data)
    ml = caps.detect_by_rules("python", ["sklearn"], "", "improve", "", "")
    assert "ml_evaluation_review" in ids(ml)
    algo = caps.detect_by_rules("python", [], "for a in b:\n  for c in d:\n    pass\n", "make it faster", "", "")
    assert "algorithm_review" in ids(algo)
    js = caps.detect_by_rules("javascript", ["express"], "", "refactor", "", "")
    assert "engineering_review" in ids(js)


class _Planner:
    def __init__(self, text=None, fail=False):
        self.text, self.fail = text, fail

    def invoke(self, messages):
        from langchain_core.messages import AIMessage
        if self.fail:
            raise RuntimeError("quota")
        return AIMessage(content=self.text)


def test_capability_planner_and_fallback():
    kw = dict(language="python", filename="a.py", imports=["pandas"], source="", task="t", technical="", analytical="")
    r = caps.select_capabilities(_Planner('{"selected": [{"id": "statistical_review", "reason": "tests"}, '
                                          '{"id": "bogus"}], "domain": "data_analysis"}'), **kw)
    ids = {c["id"] for c in r["capabilities"]}
    assert {"structure_profile", "comparative_charts", "report_writer", "data_analysis_review",
            "statistical_review"} <= ids and "bogus" not in ids
    assert r["domain"] == "data_analysis"
    failed = caps.select_capabilities(_Planner(fail=True), **kw)
    assert failed["planner"]["error"] and "data_analysis_review" in {c["id"] for c in failed["capabilities"]}
