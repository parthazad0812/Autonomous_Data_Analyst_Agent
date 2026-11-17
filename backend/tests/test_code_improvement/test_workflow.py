"""
End-to-end workflow scenarios with scripted LLM + sandbox doubles and a real (SQLite)
database: three iterations, three attempts per iteration, error carry-over, environment
classification, methodology adherence and failure isolation.
"""

import pytest

from app.models.code_improvement import (
    CodeChangeRecord, CodeExecutionAttempt, CodeImprovementIteration, CodeImprovementReport, CodeImprovementSession,
)
from app.services.code_improvement_service import run_code_improvement, state_from_db
from tests.conftest import TestingSessionLocal
from tests.test_code_improvement.fakes import FakeArtifacts, ScriptedLLM, ScriptedSandbox, gen, no_change

ORIGINAL = "def mean(xs):\n    total = 0\n    for x in xs:\n        total += x\n    return total / len(xs)\n\n\nprint(mean([1, 2, 3]))\n"
V_GOOD_1 = "def mean(xs):\n    if not xs:\n        raise ValueError('empty')\n    return sum(xs) / len(xs)\n\n\nprint(mean([1, 2, 3]))\n"
V_GOOD_2 = ("def mean(xs: list[float]) -> float:\n    if not xs:\n        raise ValueError('empty')\n"
            "    return sum(xs) / len(xs)\n\n\nprint(mean([1.0, 2.0, 3.0]))\n")
V_GOOD_3 = ("import math\n\n\ndef mean(xs: list[float]) -> float:\n    \"\"\"Arithmetic mean.\"\"\"\n    if not xs:\n"
            "        raise ValueError('empty')\n    return math.fsum(xs) / len(xs)\n\n\nprint(mean([1.0, 2.0, 3.0]))\n")
V_BAD = "def mean(xs):\n    return sum(xs) / 0  # RAISE_RUNTIME\n\n\nprint(mean([1]))\n"
V_BAD_2 = "def mean(xs):\n    return 1 / 0  # RAISE_RUNTIME again\n\n\nprint(mean([1]))\n"


@pytest.fixture
def make_session(db_session, test_user):
    def _make(source=ORIGINAL, technical=None, analytical=None, filename="stats.py", task="Make mean() robust."):
        s = CodeImprovementSession(
            user_id=test_user.id, original_filename=filename, programming_language="python",
            file_size_bytes=len(source), line_count=source.count("\n"), source_sha256="x" * 64,
            original_source=source, task_prompt=task, technical_methodology=technical,
            analytical_methodology=analytical, status="running", current_iteration=0, total_llm_calls=0,
        )
        db_session.add(s)
        db_session.commit()
        return s.id
    return _make


def run(session_id, llm, sandbox=None, artifacts=None, pdf_builder=None, events=None):
    return run_code_improvement(
        session_id, llm_factory=llm.factory, sandbox=sandbox or ScriptedSandbox(),
        session_factory=TestingSessionLocal, artifacts=artifacts or FakeArtifacts(),
        emitter=(events.append if events is not None else (lambda e: None)),
        pdf_builder=pdf_builder or (lambda doc: b"%PDF-fake"),
    )


def db_iterations(db, sid):
    db.expire_all()
    return (db.query(CodeImprovementIteration).filter_by(session_id=sid)
            .order_by(CodeImprovementIteration.iteration_number).all())


def attempts_of(db, it):
    return db.query(CodeExecutionAttempt).filter_by(iteration_id=it.id).order_by(CodeExecutionAttempt.attempt_number).all()


# ── Scenario 1 — successful improvement in every iteration ───────────────────

def test_scenario1_three_successful_iterations(db_session, make_session):
    sid = make_session()
    llm = ScriptedLLM(generations=[gen(V_GOOD_1), gen(V_GOOD_2), gen(V_GOOD_3)])
    events = []
    final = run(sid, llm, events=events)

    assert final["status"] == "completed"
    assert final["final_status"] == "validated"
    its = db_iterations(db_session, sid)
    assert [i.iteration_number for i in its] == [1, 2, 3]
    assert all(i.validation_status == "passed" for i in its)
    assert [len(attempts_of(db_session, i)) for i in its] == [1, 1, 1]
    # each iteration received the previous iteration's actual code
    assert [i.input_source for i in its] == [ORIGINAL, V_GOOD_1, V_GOOD_2]
    assert its[-1].generated_source == V_GOOD_3
    # baseline run of the original is recorded but not counted as an iteration attempt
    baseline = db_session.query(CodeExecutionAttempt).filter_by(session_id=sid, is_baseline=True).all()
    assert len(baseline) == 1 and baseline[0].iteration_id is None
    # both measured and LLM-described change records exist
    origins = {c.origin for c in db_session.query(CodeChangeRecord).filter_by(session_id=sid)}
    assert origins == {"diff_measured", "llm_described"}
    s = db_session.get(CodeImprovementSession, sid)
    assert s.status == "completed" and s.final_status == "validated" and s.completed_at is not None
    assert s.total_llm_calls == 6  # planner + assessment + 3 generations + narrative
    assert llm.last_kwargs.get("timeout")  # every call carries a per-request timeout
    report = db_session.query(CodeImprovementReport).filter_by(session_id=sid).one()
    assert report.status == "completed" and "Comparative Analysis" in report.report_markdown
    assert len(report.recommendations) == 2
    names = [e["event"] for e in events]
    for expected in ("session_started", "environment_inspection", "initial_analysis", "iteration_started",
                     "code_generated", "validation_started", "execution_succeeded", "iteration_completed",
                     "report_generation", "session_completed"):
        assert expected in names, expected
    assert names.count("iteration_started") == 3


# ── Scenario 2 — error repaired within the same iteration ───────────────────

def test_scenario2_repaired_in_same_iteration(db_session, make_session):
    sid = make_session()
    llm = ScriptedLLM(generations=[gen(V_BAD), gen(V_GOOD_2), gen(V_GOOD_3)],
                      repairs=[gen(V_GOOD_1, diagnosis="Division by a literal zero.",
                                   changes=[{"type": "error_fix", "description": "Fixed division", "lines": "2"}])])
    run(sid, llm)
    its = db_iterations(db_session, sid)
    a = attempts_of(db_session, its[0])
    assert [x.execution_status for x in a] == ["failed", "passed"]
    assert a[0].error_type == "runtime_error" and a[0].repairable
    assert a[0].source == V_BAD  # failed source code is preserved
    assert "ZeroDivisionError" in a[0].stderr
    assert a[1].repair_diagnosis == "Division by a literal zero."
    assert its[0].validation_status == "passed" and its[0].generated_source == V_GOOD_1
    # the repair prompt carried the actual error
    assert "ZeroDivisionError" in llm.prompts("repair")[0]
    fixes = db_session.query(CodeChangeRecord).filter_by(iteration_id=its[0].id, change_type="error_fix").all()
    assert fixes


# ── Scenario 3 — unresolved error carried into the next iteration ───────────

def test_scenario3_error_carried_to_next_iteration(db_session, make_session):
    sid = make_session()
    llm = ScriptedLLM(generations=[gen(V_BAD), gen(V_GOOD_2), gen(V_GOOD_3)], repairs=[gen(V_BAD_2), gen(V_BAD)])
    final = run(sid, llm)
    its = db_iterations(db_session, sid)
    assert len(attempts_of(db_session, its[0])) == 3          # max three attempts
    assert its[0].validation_status == "failed" and its[0].status == "failed"
    assert its[0].generated_source == V_BAD                   # failed version preserved
    assert its[0].unresolved_errors[0]["category"] == "runtime_error"
    # iteration 2 received the failed version and the error context as a priority
    assert its[1].input_source == V_BAD
    assert its[1].carried_in_errors[0]["category"] == "runtime_error"
    it2_prompt = llm.prompts("generation")[1]
    assert "UNRESOLVED ERRORS" in it2_prompt and "CODE DEFECT" in it2_prompt and "ZeroDivisionError" in it2_prompt
    assert its[1].validation_status == "passed"
    assert its[1].resolved_errors[0]["resolved_in_iteration"] == 2
    # iteration 3 continues from the working Version 2, not from the original
    assert its[2].input_source == V_GOOD_2
    assert "<<<INPUT>>>\n" + V_GOOD_2 in llm.prompts("generation")[2]
    assert final["final_status"] == "validated"


# ── Scenario 4 — persistent failure is reported honestly ─────────────────────

def test_scenario4_persistent_failure(db_session, make_session):
    sid = make_session()
    llm = ScriptedLLM(generations=[gen(V_BAD)], repairs=[gen(V_BAD_2)])
    final = run(sid, llm)
    its = db_iterations(db_session, sid)
    assert len(its) == 3
    counts = [len(attempts_of(db_session, i)) for i in its]
    assert counts == [3, 3, 3] and sum(counts) == 9            # never more than 9 attempts
    assert all(i.validation_status == "failed" for i in its)
    s = db_session.get(CodeImprovementSession, sid)
    assert s.status == "completed"                             # workflow completed...
    assert s.final_status == "failed_validation"               # ...but the result is reported as failed
    report = db_session.query(CodeImprovementReport).filter_by(session_id=sid).one()
    assert "FAILED VALIDATION" in report.report_markdown
    assert final["final_status"] == "failed_validation"


# ── Scenario 5 — environment problem is not treated as a code defect ─────────

def test_scenario5_missing_dependency_is_environment(db_session, make_session):
    original = "import torchx\n\n\ndef f():\n    return torchx.ones(3)\n\n\nprint(f())\n"
    improved = "import torchx\n\n\ndef f() -> object:\n    return torchx.ones(3)\n\n\nprint(f())\n"
    sid = make_session(source=original)
    llm = ScriptedLLM(generations=[gen(improved)], repairs=[gen(improved)])
    final = run(sid, llm)
    s = db_session.get(CodeImprovementSession, sid)
    assert "torchx" in s.environment["dependencies"]["missing"]
    assert s.baseline_validation["status"] == "environment_blocked"
    assert s.baseline_validation["error_category"] == "dependency_missing"
    its = db_iterations(db_session, sid)
    for it in its:
        a = attempts_of(db_session, it)
        assert len(a) == 1                                    # no repair attempts burned on environment issues
        assert a[0].error_type == "dependency_missing" and not a[0].repairable
        assert it.validation_status == "environment_blocked"
    assert not llm.prompts("repair")
    assert final["final_status"] == "partially_validated"


def test_newly_introduced_dependency_is_a_code_defect(db_session, make_session):
    sid = make_session()
    bad = "import torchx\n\n\nprint(torchx.mean([1, 2]))\n"
    llm = ScriptedLLM(generations=[gen(bad), gen(V_GOOD_2), gen(V_GOOD_3)], repairs=[gen(V_GOOD_1)])
    run(sid, llm)
    a = attempts_of(db_session, db_iterations(db_session, sid)[0])
    assert a[0].error_type == "dependency_missing" and a[0].repairable   # introduced by generated code
    assert a[1].execution_status == "passed"


# ── Scenario 6 — methodology adherence ───────────────────────────────────────

def test_scenario6_methodology_carried_and_reported(db_session, make_session):
    technical = "Use Welford's online algorithm for the mean. Do not use numpy."
    analytical = "Report the arithmetic mean only; no trimming of outliers."
    sid = make_session(technical=technical, analytical=analytical)
    adherence = [{"instruction": "Welford's online algorithm", "status": "followed", "evidence": "lines 2-6"}]
    conflict = [{"instruction": "Do not use numpy", "problem": "none", "alternative": "pure Python kept"}]
    llm = ScriptedLLM(generations=[gen(V_GOOD_1, adherence=adherence, conflicts=conflict), gen(V_BAD), gen(V_GOOD_3)],
                      repairs=[gen(V_GOOD_2, adherence=adherence)])
    final = run(sid, llm)
    for prompt in llm.prompts("generation") + llm.prompts("repair"):
        assert technical in prompt and analytical in prompt   # constraints present in every iteration & repair
    its = db_iterations(db_session, sid)
    assert its[0].methodology_adherence[0]["status"] == "followed"
    assert its[0].methodology_conflicts[0]["instruction"] == "Do not use numpy"
    doc = final["report"]
    report = db_session.query(CodeImprovementReport).filter_by(session_id=sid).one()
    method = next(s for s in report.report_content["sections"] if s["id"] == "methodology")
    text = str(method["blocks"])
    assert "Welford" in text and "Constraints and deviations" in text
    assert doc["status"] == "completed"


# ── Robustness ───────────────────────────────────────────────────────────────

def test_llm_unavailable_preserves_code_and_completes(db_session, make_session):
    sid = make_session()
    final = run(sid, ScriptedLLM(fail=True))
    its = db_iterations(db_session, sid)
    assert len(its) == 3
    assert all(i.generated_source == ORIGINAL and i.llm_error for i in its)
    assert all(i.no_change_reason for i in its)
    s = db_session.get(CodeImprovementSession, sid)
    assert s.status == "completed"
    report = db_session.query(CodeImprovementReport).filter_by(session_id=sid).one()
    assert report.report_content["sections"][0]["blocks"]  # fallback narrative + measured tables
    assert "without the language model" in report.report_markdown
    assert final["final_status"] == "validated"  # the unchanged original itself runs fine


def test_invalid_llm_output_then_repair(db_session, make_session):
    sid = make_session()
    llm = ScriptedLLM(generations=["I would change a few things.", gen(V_GOOD_2), gen(V_GOOD_3)],
                      repairs=[gen(V_GOOD_1)])
    run(sid, llm)
    a = attempts_of(db_session, db_iterations(db_session, sid)[0])
    assert a[0].error_type == "llm_output_invalid" and a[0].execution_status == "failed"
    assert a[1].execution_status == "passed"


def test_unusable_responses_are_not_reported_as_changes(db_session, make_session):
    """A response without usable code may still contain META claiming changes; those were never applied."""
    sid = make_session()
    bogus = '<<<META>>>\n{"summary": "Refactored everything", "changes": [{"type": "performance", ' \
            '"description": "Made it 10x faster", "lines": "1-5"}]}\n<<<END_META>>>'
    llm = ScriptedLLM(generations=[gen(V_GOOD_1), bogus, gen(V_GOOD_3)], repairs=[bogus])
    run(sid, llm)
    it2 = db_iterations(db_session, sid)[1]
    assert it2.generated_source == V_GOOD_1                    # Version 1 preserved
    assert "Refactored everything" not in (it2.change_summary or "")
    assert db_session.query(CodeChangeRecord).filter_by(iteration_id=it2.id).count() == 0
    assert "did not return usable code" in it2.llm_error
    assert [a.error_type for a in attempts_of(db_session, it2)] == ["llm_output_invalid"] * 3


def test_no_change_is_documented(db_session, make_session):
    sid = make_session()
    llm = ScriptedLLM(generations=[gen(V_GOOD_1), no_change("Already optimal."), gen(V_GOOD_3)])
    run(sid, llm)
    its = db_iterations(db_session, sid)
    assert its[1].generated_source == its[1].input_source == V_GOOD_1
    assert its[1].no_change_reason == "Already optimal."
    assert its[1].diff["identical"] is True
    assert db_session.query(CodeChangeRecord).filter_by(iteration_id=its[1].id).count() == 0
    assert len(attempts_of(db_session, its[1])) == 1  # unchanged code is still re-validated, honestly


def test_report_pdf_failure_keeps_versions(db_session, make_session):
    sid = make_session()

    def broken_pdf(doc):
        raise RuntimeError("reportlab exploded")

    llm = ScriptedLLM(generations=[gen(V_GOOD_1), gen(V_GOOD_2), gen(V_GOOD_3)])
    final = run(sid, llm, pdf_builder=broken_pdf)
    assert final["report"]["pdf_error"] == "reportlab exploded"
    s = db_session.get(CodeImprovementSession, sid)
    assert s.status == "completed"
    assert len(db_iterations(db_session, sid)) == 3
    assert db_session.query(CodeImprovementReport).filter_by(session_id=sid).one().report_content


def test_sandbox_unavailable_never_claims_success(db_session, make_session):
    sid = make_session()
    llm = ScriptedLLM(generations=[gen(V_GOOD_1), gen(V_GOOD_2), gen(V_GOOD_3)])
    sandbox = ScriptedSandbox(available=False)
    final = run(sid, llm, sandbox=sandbox)
    its = db_iterations(db_session, sid)
    assert all(i.validation_status == "unvalidated" for i in its)
    a = attempts_of(db_session, its[0])[0]
    assert a.validation_results["runtime"]["status"] == "unavailable"
    assert a.validation_results["syntax"]["status"] == "passed"     # host-side static check still ran
    assert final["final_status"] == "execution_unavailable"


def test_type_regression_triggers_repair(db_session, make_session):
    sid = make_session()
    regressed = V_GOOD_1.replace("print(", "# TYPE_ERRORS=2 \nprint(")
    llm = ScriptedLLM(generations=[gen(regressed), gen(V_GOOD_2), gen(V_GOOD_3)], repairs=[gen(V_GOOD_1)])
    run(sid, llm)
    a = attempts_of(db_session, db_iterations(db_session, sid)[0])
    assert a[0].error_type == "type_regression" and a[1].execution_status == "passed"


def test_state_can_be_rebuilt_from_db_for_report_regeneration(db_session, make_session):
    from app.agents.code_improvement.report_builder import build_report_document
    sid = make_session()
    run(sid, ScriptedLLM(generations=[gen(V_GOOD_1), gen(V_GOOD_2), gen(V_GOOD_3)]))
    state = state_from_db(sid, db_session)
    assert [v["version"] for v in state["versions"]] == [0, 1, 2, 3]
    doc = build_report_document(state)
    assert len([s for s in doc["sections"] if s.get("number")]) == 13
