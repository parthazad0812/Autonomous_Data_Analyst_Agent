"""
Verification of requested analyses from executed code and output, and the single repair attempt.
"""

from app.agents.directives.compliance import (
    code_facts, enforce, evaluate, failed_outcomes, merge_outcomes, summarize,
)

from tests.test_directives.helpers import ScriptedLLM, directive, finding

MWU = directive("D1", "statistician", "mann_whitney_u", ["salary"], "gender", {"alpha": 0.01})
MWU_CODE = (
    "from scipy import stats\n"
    "a = df[df['gender']=='M']['salary']; b = df[df['gender']=='F']['salary']\n"
    "u, p = stats.mannwhitneyu(a, b, alternative='two-sided')\n"
    "significant = p < 0.01\n"
)
TAGGED = finding("S001", "statistician", evidence={"directive_id": "D1", "test_statistic": 10.0, "p_value": 0.003})


def test_code_facts_reads_calls_keywords_strings_and_numbers():
    f = code_facts("sns.histplot(df['age'], bins=30, kde=True)\nx = -2.5")
    assert ("histplot", {"bins": 30, "kde": True}) in f.calls
    assert "age" in f.strings and -2.5 in f.numbers


def test_fulfilled_when_call_columns_parameters_and_result_all_match():
    [o] = evaluate([MWU], "statistician", MWU_CODE, [TAGGED], True)
    assert o["outcome"] == "fulfilled"
    assert o["checks"] == {"method_call": True, "columns_missing_in_code": [],
                           "parameters": {"alpha": "verified"}, "result": True}
    assert o["finding_ids"] == ["S001"]


def test_partially_fulfilled_when_parameter_cannot_be_confirmed():
    [o] = evaluate([MWU], "statistician", MWU_CODE.replace("0.01", "0.05"), [TAGGED], True)
    assert o["outcome"] == "partially_fulfilled" and "alpha" in o["reason"]


def test_partially_fulfilled_when_result_lacks_statistics():
    untagged_stats = finding("S001", "statistician", evidence={"directive_id": "D1", "note": "done"})
    [o] = evaluate([MWU], "statistician", MWU_CODE, [untagged_stats], True)
    assert o["outcome"] == "partially_fulfilled" and "statistics" in o["reason"]


def test_missing_when_neither_call_nor_result_found():
    [o] = evaluate([MWU], "statistician", "print(df.describe())", [], True)
    assert o["outcome"] == "missing"


def test_declined_item_is_not_performed_with_the_agents_reason():
    declined = finding("S009", "statistician", "directive_not_performed",
                       {"directive_id": "D1"})
    declined["description"] = "gender has only one value after dropping missing rows"
    [o] = evaluate([MWU], "statistician", "print(1)", [declined], True)
    assert o["outcome"] == "not_performed" and "only one value" in o["reason"]


def test_failed_run_marks_every_item_failed():
    [o] = evaluate([MWU], "statistician", MWU_CODE, [], False, stderr="Traceback...\nKeyError: 'salary'")
    assert o["outcome"] == "failed" and "KeyError" in o["reason"]


def test_chart_needs_a_saved_file_matching_the_tagged_finding():
    d = directive("D2", "visualizer", "violin_plot", ["salary"], "department")
    code = "fig, ax = plt.subplots()\nsns.violinplot(data=df, x='department', y='salary', ax=ax)\nsave_chart(fig, 'V001')"
    tagged = finding("V001", "visualizer", "visualization", {"directive_id": "D2", "chart_type": "violin"}, viz="V001")
    [ok] = evaluate([d], "visualizer", code, [tagged], True, chart_files=["/tmp/charts/V001.png"])
    [no_file] = evaluate([d], "visualizer", code, [tagged], True, chart_files=[])
    assert ok["outcome"] == "fulfilled"
    assert no_file["outcome"] == "partially_fulfilled" and "chart file" in no_file["reason"]


def test_signature_with_keyword_value_is_required_when_specified():
    d = directive("D3", "statistician", "welch_t_test", ["salary"], "gender")
    tagged = finding("S1", "statistician", evidence={"directive_id": "D3", "p_value": 0.2})
    [welch] = evaluate([d], "statistician", "stats.ttest_ind(a, b, equal_var=False)\nprint(df['salary'], 'gender')", [tagged], True)
    [student] = evaluate([d], "statistician", "stats.ttest_ind(a, b)\nprint(df['salary'], 'gender')", [tagged], True)
    assert welch["outcome"] == "fulfilled"
    assert student["outcome"] == "partially_fulfilled"


def test_best_effort_items_are_reported_as_unverified():
    d = directive("D4", "visualizer", None, validation="best_effort")
    tagged = finding("V002", "visualizer", "visualization", {"directive_id": "D4"}, viz="V002")
    [o] = evaluate([d], "visualizer", "print(1)", [tagged], True)
    assert o["outcome"] == "unverified"


# ── enforce(): the repair attempt ─────────────────────────────────────────────

def _parse(result):
    return result["findings"]


def test_enforce_without_directives_changes_nothing_and_calls_no_llm():
    llm = ScriptedLLM()
    result = {"success": True, "stdout": "", "stderr": "", "findings": [TAGGED]}
    e = enforce(agent="statistician", directives=[], llm=llm, messages=[], response=None,
                code=MWU_CODE, exec_result=result, execute=lambda c: 1 / 0, parse=_parse)
    assert (e.code, e.exec_result, e.findings, e.outcomes, e.llm_calls) == (MWU_CODE, result, [TAGGED], [], 0)
    assert llm.calls == []


def test_enforce_repairs_a_missing_item_and_keeps_the_better_run():
    first = {"success": True, "stdout": "", "stderr": "", "findings": [finding("S1", "statistician")]}
    second = {"success": True, "stdout": "", "stderr": "", "findings": [finding("S1", "statistician"), TAGGED]}
    llm = ScriptedLLM("```python\n" + MWU_CODE + "\n```")
    executed = []
    e = enforce(agent="statistician", directives=[MWU], llm=llm, messages=["sys", "user"], response="first reply",
                code="print(df.describe())", exec_result=first,
                execute=lambda c: executed.append(c) or second, parse=_parse)
    assert e.repaired and e.llm_calls == 1
    assert e.outcomes[0]["outcome"] == "fulfilled" and e.outcomes[0]["repair_attempted"]
    assert "mannwhitneyu" in executed[0]
    repair_prompt = llm.calls[0][0][-1].content
    assert "D1" in repair_prompt and "Mann-Whitney" in repair_prompt


def test_enforce_keeps_the_original_when_the_repair_fails():
    first = {"success": True, "stdout": "", "stderr": "", "findings": [finding("S1", "statistician")]}
    broken = {"success": False, "stdout": "", "stderr": "SyntaxError", "findings": []}
    e = enforce(agent="statistician", directives=[MWU], llm=ScriptedLLM("bad code"), messages=["s", "u"],
                response="r", code="print(1)", exec_result=first, execute=lambda c: broken, parse=_parse)
    assert not e.repaired and e.exec_result is first and e.findings == first["findings"]
    assert e.outcomes[0]["outcome"] == "not_performed"
    assert "even after being asked again" in e.outcomes[0]["reason"]


def test_enforce_does_not_repair_fulfilled_items():
    llm = ScriptedLLM()
    result = {"success": True, "stdout": "", "stderr": "", "findings": [TAGGED]}
    e = enforce(agent="statistician", directives=[MWU], llm=llm, messages=["s", "u"], response="r",
                code=MWU_CODE, exec_result=result, execute=lambda c: 1 / 0, parse=_parse)
    assert e.outcomes[0]["outcome"] == "fulfilled" and llm.calls == []


# ── merging and summaries ─────────────────────────────────────────────────────

def test_merge_marks_unattempted_items_and_keeps_rejections():
    rejected = directive("D2", "statistician", "independent_t_test", validation="rejected",
                         outcome="rejected", reason="5 groups")
    skipped = directive("D3", "visualizer", "box_plot", ["salary"])
    merged = merge_outcomes([MWU, rejected, skipped],
                            [{"id": "D1", "outcome": "fulfilled", "reason": None, "finding_ids": ["S001"], "checks": {}}])
    assert [d["outcome"] for d in merged] == ["fulfilled", "rejected", "not_performed"]
    assert summarize(merged) == {"total": 3, "fulfilled": 1, "rejected": 1, "not_performed": 1}


def test_failed_outcomes_only_cover_the_agents_own_items():
    other = directive("D9", "visualizer", "box_plot", ["salary"])
    outs = failed_outcomes([MWU, other], "statistician", "boom")
    assert [o["id"] for o in outs] == ["D1"] and outs[0]["outcome"] == "failed"
