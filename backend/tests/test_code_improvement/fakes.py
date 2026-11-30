"""Deterministic test doubles for the Code Improvement Studio (no API keys, no Docker)."""

from __future__ import annotations

import json

from langchain_core.messages import AIMessage

from app.agents.tools.sandbox.base import SandboxJob, unavailable_result


def gen(code: str, summary: str = "Improved the implementation.", changes=None, diagnosis=None, **meta) -> str:
    m = {"summary": summary, "rationale": "Measured issues addressed.",
         "changes": changes if changes is not None else
         [{"type": "refactor", "description": "Restructured the function", "rationale": "clarity", "lines": "1-3"}],
         "methodology_adherence": meta.pop("adherence", []), "conflicts": meta.pop("conflicts", []),
         "errors_addressed": [], "remaining_limitations": meta.pop("limitations", [])}
    if diagnosis:
        m["diagnosis"] = diagnosis
    m.update(meta)
    return f"<<<CODE>>>\n{code}\n<<<END_CODE>>>\n<<<META>>>\n{json.dumps(m)}\n<<<END_META>>>"


def no_change(reason: str = "The input is already optimal for the task.") -> str:
    return "<<<NO_CHANGE>>>\n<<<META>>>\n" + json.dumps({"summary": reason, "rationale": reason, "changes": []}) + \
        "\n<<<END_META>>>"


ASSESSMENT = json.dumps({
    "purpose": "Computes the mean of a list.", "functionality": "Sums values and divides by the count.",
    "architecture": "Single function plus a script call.", "strengths": ["Simple"], "weaknesses": ["No input validation"],
    "problems": [{"title": "Division by zero on empty input", "severity": "high", "location": "5",
                  "description": "len(xs) may be 0"}],
    "quality_rating": {"overall": "fair", "rationale": "Works for the happy path."},
    "technical_aspects": {"error_handling": "Missing", "readability": "Good"},
    "methodology_assessment": {"technical": "Not applicable yet", "analytical": "Arithmetic mean only"},
    "improvement_priorities": ["Handle empty input"],
})

NARRATIVE = json.dumps({
    "executive_summary": {"objective": "Make mean robust.", "original_description": "A mean function.",
                          "improvements_summary": "Validation added.", "overall_outcome": "Validated."},
    "methodology_assessment": {"technical": "Followed.", "analytical": "Followed.", "deviations": []},
    "iteration_analyses": [{"iteration": i, "analysis": f"Iteration {i} analysis.", "remaining_limitations": []}
                           for i in (1, 2, 3)],
    "comparative_analysis": "Complexity unchanged; lint issues unchanged.",
    "analytical_assessment": {"title": "Numerical Correctness Assessment",
                              "points": [{"aspect": "Empty input", "assessment": "Handled", "evidence": "line 2"}]},
    "final_implementation_assessment": "Robust.",
    "remaining_limitations": ["No type hints for nested inputs"],
    "recommendations": [{"title": "Add property-based tests", "what": "Hypothesis tests", "why": "Edge cases",
                         "expected_benefit": "Confidence", "approach": "Use hypothesis", "priority": "optional"},
                        {"title": "Use math.fsum", "what": "Precise summation", "why": "Float error",
                         "expected_benefit": "Accuracy", "approach": "Replace sum", "priority": "essential"}],
    "conclusion": "The final version is validated.",
})


class ScriptedLLM:
    """Routes each prompt to a scripted queue by prompt kind. The last item of a queue repeats."""

    def __init__(self, generations=(), repairs=(), assessment=ASSESSMENT, narrative=NARRATIVE,
                 planner='{"selected": [], "domain": "general", "summary": "general"}', fail=False):
        self.queues = {"generation": list(generations), "repair": list(repairs)}
        self.assessment, self.narrative, self.planner = assessment, narrative, planner
        self.fail = fail
        self.calls: list[tuple[str, str]] = []  # (kind, user prompt)

    def factory(self, light: bool):
        if self.fail:
            raise RuntimeError("No LLM API keys configured.")
        return self

    def _pop(self, kind):
        q = self.queues[kind]
        if not q:
            raise AssertionError(f"no scripted {kind} response left")
        return q.pop(0) if len(q) > 1 else q[0]

    def invoke(self, messages, **kwargs):
        self.last_kwargs = kwargs   # e.g. the per-call timeout
        system, user = messages[0].content, messages[1].content
        if "select review capabilities" in system:
            kind, text = "planner", self.planner
        elif "Assess the ORIGINAL" in user:
            kind, text = "assessment", self.assessment
        elif "narrative parts" in user:
            kind, text = "narrative", self.narrative
        elif user.startswith("REPAIR"):
            kind, text = "repair", self._pop("repair")
        elif user.startswith("ITERATION"):
            kind, text = "generation", self._pop("generation")
        else:
            raise AssertionError("unexpected prompt: " + user[:200])
        self.calls.append((kind, user))
        return AIMessage(content=text)

    def prompts(self, kind):
        return [u for k, u in self.calls if k == kind]


def _check(status, summary="", error_count=None, **details):
    return {"status": status, "summary": summary, "error_count": error_count, "details": details}


class ScriptedSandbox:
    """
    Behaviour driven by markers in the code:
      RAISE_RUNTIME        → runtime error (code defect)
      import torchx        → ModuleNotFoundError (dependency)
      open('data.csv')     → FileNotFoundError (missing input)
      TYPE_ERRORS=<n>      → n type errors
    """
    name = "scripted"
    memory_mb = 768

    def __init__(self, available: bool = True):
        self.available = available
        self.jobs: list[SandboxJob] = []

    def availability(self):
        return (True, "scripted sandbox") if self.available else (False, "Docker daemon is not running.")

    def manifest(self):
        if not self.available:
            return None
        return {"python_version": "3.12.7", "node_version": "v22.11.0", "tools": {"pyright": "1.1.389"},
                "python_modules": ["numpy", "pandas", "scipy", "sklearn", "matplotlib", "pytest"],
                "python_distributions": ["numpy", "pandas", "scipy", "scikit-learn", "matplotlib", "pytest"],
                "node_packages": []}

    def run(self, job: SandboxJob) -> dict:
        self.jobs.append(job)
        if not self.available:
            return unavailable_result("Docker daemon is not running.")
        code = job.code
        type_errors = 0
        if "TYPE_ERRORS=" in code:
            type_errors = int(code.split("TYPE_ERRORS=")[1].split()[0])
        if "RAISE_RUNTIME" in code:
            rt = _check("failed", "Exited with code 1.", None, exit_code=1, timed_out=False, killed_signal=None,
                        duration_seconds=0.1, peak_memory_mb=12.0, stdout="",
                        stderr="Traceback (most recent call last):\nZeroDivisionError: division by zero")
        elif "import torchx" in code:
            rt = _check("failed", "Exited with code 1.", None, exit_code=1, timed_out=False, killed_signal=None,
                        duration_seconds=0.1, peak_memory_mb=10.0, stdout="",
                        stderr="Traceback (most recent call last):\nModuleNotFoundError: No module named 'torchx'")
        elif "open('data.csv')" in code:
            rt = _check("failed", "Exited with code 1.", None, exit_code=1, timed_out=False, killed_signal=None,
                        duration_seconds=0.1, peak_memory_mb=10.0, stdout="",
                        stderr="FileNotFoundError: [Errno 2] No such file or directory: 'data.csv'")
        else:
            rt = _check("passed", "Exited with code 0 in 0.05s.", None, exit_code=0, timed_out=False,
                        killed_signal=None, duration_seconds=0.05, peak_memory_mb=9.5, stdout="2.0\n", stderr="")
        checks = {
            "syntax": _check("passed", "Python source compiles.", 0),
            "runtime": rt,
            "tests": _check("skipped", "The file defines no test functions."),
            "type_check": _check("passed" if type_errors == 0 else "failed", f"{type_errors} type error(s)",
                                 type_errors, tool="pyright", issues=[]),
        }
        return {"available": True, "reason": None, "checks": checks, "metrics": {}, "runner_error": None,
                "total_seconds": 0.2}


class FakeArtifacts:
    def __init__(self, fail: bool = False):
        self.objects: dict[str, bytes] = {}
        self.fail = fail

    def put(self, name, data, content_type):
        if self.fail:
            return None
        self.objects[name] = data
        return name

    def get(self, name):
        return self.objects.get(name)

    def delete_prefix(self, prefix):
        for k in [k for k in self.objects if k.startswith(prefix)]:
            del self.objects[k]
