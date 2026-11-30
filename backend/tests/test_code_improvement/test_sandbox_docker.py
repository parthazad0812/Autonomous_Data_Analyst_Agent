"""
Integration tests against the REAL Docker sandbox (ada-code-sandbox image).
Skipped automatically when Docker or the image is unavailable.

Build the image first:  docker build -t ada-code-sandbox:1.0 backend/code_sandbox
"""

import pytest

from app.agents.code_improvement.validator import validate_source
from app.agents.tools.sandbox import DockerSandbox, SandboxJob
from app.config import settings

_sandbox = DockerSandbox(settings.sandbox_image, memory_mb=512, max_concurrent=2)
_ok, _reason = _sandbox.availability()
pytestmark = pytest.mark.skipif(not _ok, reason=f"Docker sandbox unavailable: {_reason}")


def validate(code, language="python", filename=None, module_type="script", timeout=20, input_imports=(),
             baseline_env=()):
    ext = {"python": "py", "javascript": "js", "typescript": "ts"}[language]
    return validate_source(code, language=language, filename=filename or f"prog.{ext}", module_type=module_type,
                           sandbox=_sandbox, input_type_errors=None, input_imports=set(input_imports),
                           baseline_env_categories=set(baseline_env), runtime_timeout=timeout)


def test_python_success_with_measurements():
    v = validate("import pandas as pd\n\n\ndef total(xs: list[int]) -> int:\n    return sum(xs)\n\n\n"
                 "print(total([1, 2, 3]), pd.__version__)\n")
    assert v["status"] == "passed"
    assert v["checks"]["runtime"]["details"]["stdout"].startswith("6 ")
    assert v["checks"]["type_check"]["status"] == "passed"
    assert v["checks"]["lint"]["status"] == "passed"
    assert v["metrics"]["peak_memory_mb"]["value"] > 0
    assert v["metrics"]["runtime_seconds"]["available"]


def test_runtime_defect_is_repairable():
    v = validate("print(1 / 0)\n")
    assert v["status"] == "failed" and v["error_category"] == "runtime_error" and v["repairable"]
    assert "ZeroDivisionError" in v["runtime"]["stderr"]


def test_network_is_blocked_and_classified_as_environment():
    code = "import urllib.request\nurllib.request.urlopen('http://example.com', timeout=5)\n"
    v = validate(code, baseline_env=["sandbox_restriction"])
    assert v["status"] == "environment_blocked" and v["error_category"] == "sandbox_restriction"


def test_filesystem_is_read_only_outside_tmp():
    v = validate("open('/opt/sandbox/pwned.txt', 'w').write('x')\n", baseline_env=["sandbox_restriction"])
    assert v["error_category"] == "sandbox_restriction"
    ok = validate("open('/tmp/scratch.txt', 'w').write('x')\nprint(open('/tmp/scratch.txt').read())\n")
    assert ok["status"] == "passed"


def test_runs_as_unprivileged_user():
    v = validate("import os\nprint(os.getuid())\n")
    assert v["runtime"]["stdout"].strip() == "65534"


def test_timeout_is_enforced():
    v = validate("while True:\n    pass\n", timeout=3)
    assert v["checks"]["runtime"]["details"]["timed_out"] is True
    assert v["error_category"] == "resource_limit"


def test_memory_limit_is_enforced():
    v = validate("x = bytearray(2 * 1024 ** 3)\nprint(len(x))\n", timeout=30)
    assert v["checks"]["runtime"]["status"] == "failed"
    assert v["error_category"] == "resource_limit"


def test_missing_dependency_in_original_is_environment():
    v = validate("import torch\nprint(torch.ones(2))\n", input_imports=["torch"])
    assert v["status"] == "environment_blocked" and v["error_category"] == "dependency_missing"
    assert not v["repairable"]


def test_javascript_lint_and_complexity():
    code = "function f(a) {\n  if (a) { return 1; }\n  return 2;\n}\nconsole.log(f(1));\nlet unused = 3;\n"
    v = validate(code, language="javascript", module_type="commonjs")
    assert v["status"] == "passed"
    assert v["checks"]["type_check"]["status"] == "skipped"
    assert v["checks"]["lint"]["error_count"] >= 1
    assert v["metrics"]["max_complexity"]["value"] == 2


def test_esm_javascript_runs():
    v = validate("import { readFileSync } from 'node:fs';\nconsole.log(typeof readFileSync);\n",
                 language="javascript", filename="m.js", module_type="module")
    assert v["status"] == "passed" and v["runtime"]["stdout"].strip() == "function"


def test_typescript_type_check_and_run():
    v = validate("function g(n: number): string { return String(n * 2); }\nconsole.log(g(2));\n",
                 language="typescript")
    assert v["status"] == "passed" and v["runtime"]["stdout"].strip() == "4"
    bad = validate("function g(n: number): string { return n * 2; }\nconsole.log(g(2));\n", language="typescript")
    assert bad["checks"]["type_check"]["status"] == "failed" and bad["checks"]["type_check"]["error_count"] == 1
    syntax = validate("function (: {\n", language="typescript")
    assert syntax["status"] == "failed" and syntax["error_category"] == "syntax"


def test_python_file_tests_are_run():
    code = "def add(a, b):\n    return a + b\n\n\ndef test_add():\n    assert add(1, 2) == 4\n"
    v = validate(code)
    assert v["checks"]["tests"]["status"] == "failed" and v["error_category"] == "test_failure"


def test_manifest_lists_runtimes_and_libraries():
    m = _sandbox.manifest()
    assert m["python_version"].startswith("3.12") and m["node_version"].startswith("v22")
    assert "pandas" in m["python_modules"] and m["node_packages"] == []


def test_concurrent_jobs_respect_the_slot_limit():
    import concurrent.futures
    jobs = [SandboxJob("python", "c.py", f"print({i})\n", runtime_timeout=20) for i in range(3)]
    with concurrent.futures.ThreadPoolExecutor(3) as ex:
        results = list(ex.map(_sandbox.run, jobs))
    assert [r["checks"]["runtime"]["details"]["stdout"].strip() for r in results] == ["0", "1", "2"]
