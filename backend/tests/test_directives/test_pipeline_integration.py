"""
Agents, Orchestrator and Reporter with and without directives.

The backward-compatibility tests prove that sessions without directives send byte-for-byte the
same prompts as before and make no extra LLM calls.
"""

import base64
import json
import re
import zlib
from unittest.mock import patch

from app.agents.directives.report_section import build_section, insert_section
from app.agents.eda import eda_node
from app.agents.orchestrator import orchestrator_node
from app.agents.prompts.eda_prompt import EDA_USER_TEMPLATE
from app.agents.prompts.orchestrator_prompt import ORCHESTRATOR_USER_TEMPLATE
from app.agents.prompts.stats_prompt import STATS_USER_TEMPLATE
from app.agents.prompts.viz_prompt import VIZ_USER_TEMPLATE
from app.agents.reporter import reporter_node
from app.agents.statistician import statistician_node
from app.agents.visualizer import visualizer_node
from app.services.report_service import generate_pdf

from tests.test_directives.helpers import PROFILE, ScriptedLLM, directive, finding

MWU = directive("D1", "statistician", "mann_whitney_u", ["salary"], "gender", {"alpha": 0.01})
VIOLIN = directive("D2", "visualizer", "violin_plot", ["salary"], "department")
REJECTED = directive("D3", "statistician", "independent_t_test", ["salary"], "department",
                     validation="rejected", outcome="rejected", reason="department has 5 groups")
MWU_CODE = ("u, p = scipy.stats.mannwhitneyu(df[df['gender']=='M']['salary'], df[df['gender']=='F']['salary'])\n"
            "sig = p < 0.01\n")


def _state(**extra):
    s = {
        "session_id": "s1", "user_query": "Analyse pay", "dataset_filename": "pay.csv",
        "dataset_minio_path": "datasets/s1/pay.csv", "dataset_profile": PROFILE, "analysis_plan": {},
        "findings": [], "chart_paths": [], "report_markdown": "", "step_records": [], "error_count": 0,
        "current_agent": "eda", "total_llm_tokens": 0, "total_llm_cost": 0.0,
        "_local_dataset_path": "/tmp/pay.csv", "_charts_dir": "/tmp/charts",
    }
    s.update(extra)
    return s


def _ok(findings, charts=()):
    return {"success": True, "stdout": "FINDINGS_JSON:" + json.dumps(findings), "stderr": "", "chart_files": list(charts)}


def _user_message(llm):
    return llm.calls[0][0][1].content


# ── Backward compatibility ────────────────────────────────────────────────────

@patch("app.agents.eda.execute_python")
@patch("app.agents.eda.get_llm")
def test_eda_prompt_without_directives_is_unchanged(mock_llm, mock_exec):
    llm = ScriptedLLM("print('ok')")
    mock_llm.return_value, mock_exec.return_value = llm, _ok([])
    eda_node(_state())
    expected = EDA_USER_TEMPLATE.format(
        dataset_filename="pay.csv", rows=100, columns=7, numeric_cols=PROFILE["numeric_cols"],
        text_cols=PROFILE["text_cols"], datetime_cols=[], has_nulls=False,
        profile_summary="No profiling findings yet.", user_query="Analyse pay")
    assert _user_message(llm) == expected
    assert len(llm.calls) == 1


@patch("app.agents.statistician.execute_python")
@patch("app.agents.statistician.get_llm")
def test_statistician_prompt_is_unchanged_when_only_other_agents_have_directives(mock_llm, mock_exec):
    llm = ScriptedLLM("print('ok')")
    mock_llm.return_value, mock_exec.return_value = llm, _ok([])
    state = _state(findings=[finding("E1", "eda")], directives=[VIOLIN], directive_scope="augment",
                   directive_outcomes=[])
    state["findings"][0]["hypothesis"] = "H1: salary differs"
    out = statistician_node(state)
    expected = STATS_USER_TEMPLATE.format(
        dataset_filename="pay.csv", rows=100, columns=7, numeric_cols=PROFILE["numeric_cols"],
        text_cols=PROFILE["text_cols"], hypotheses="- H1: salary differs",
        eda_summary="[E1] Finding E1 (high confidence): desc", user_query="Analyse pay")
    assert _user_message(llm) == expected
    assert "directive_outcomes" not in out["step_records"][-1]["output_data"]
    assert out["directive_outcomes"] == []


@patch("app.agents.visualizer.execute_python")
@patch("app.agents.visualizer.get_llm")
def test_visualizer_without_directives_is_unchanged(mock_llm, mock_exec):
    llm = ScriptedLLM("print('ok')")
    mock_llm.return_value, mock_exec.return_value = llm, _ok([])
    out = visualizer_node(_state())
    expected = VIZ_USER_TEMPLATE.format(
        dataset_filename="pay.csv", rows=100, columns=7, numeric_cols=PROFILE["numeric_cols"],
        text_cols=PROFILE["text_cols"], findings_summary="No prior findings; create exploratory charts.",
        user_query="Analyse pay")
    assert _user_message(llm) == expected and len(llm.calls) == 1
    assert "directive_outcomes" not in out and "directives" not in out


@patch("app.agents.orchestrator.get_llm")
def test_orchestrator_prompt_without_directives_is_unchanged(mock_llm):
    llm = ScriptedLLM('{"analysis_plan": {"summary": "x", "phases": []}}')
    mock_llm.return_value = llm
    orchestrator_node(_state())
    assert _user_message(llm).endswith("Return ONLY valid JSON.")
    assert "User-requested" not in _user_message(llm)
    assert _user_message(llm).startswith(ORCHESTRATOR_USER_TEMPLATE.split("{profile_summary}")[0])


# ── With directives ───────────────────────────────────────────────────────────

@patch("app.agents.statistician.execute_python")
@patch("app.agents.statistician.get_llm")
def test_statistician_receives_only_its_items_and_reports_outcomes(mock_llm, mock_exec):
    llm = ScriptedLLM(MWU_CODE)
    mock_llm.return_value = llm
    mock_exec.return_value = _ok([{"finding_id": "S001", "type": "hypothesis", "title": "MWU",
                                   "evidence": {"directive_id": "D1", "test_statistic": 3.0, "p_value": 0.004}}])
    state = _state(directives=[MWU, VIOLIN, REJECTED], directive_scope="augment", directive_outcomes=[])
    out = statistician_node(state)
    msg = _user_message(llm)
    assert "REQUIRED ANALYSES" in msg and "D1 · Mann-Whitney U test" in msg and "alpha=0.01" in msg
    assert "D2" not in msg and "D3" not in msg                # other agent's item / rejected item
    assert [o["outcome"] for o in out["directive_outcomes"]] == ["fulfilled"]
    assert "requested analyses: 1/1 fulfilled" in out["step_records"][-1]["message"]
    assert out["step_records"][-1]["output_data"]["directive_outcomes"][0]["id"] == "D1"


@patch("app.agents.statistician.execute_python")
@patch("app.agents.statistician.get_llm")
def test_requested_tests_run_even_without_hypotheses_or_numeric_columns(mock_llm, mock_exec):
    mock_llm.return_value, mock_exec.return_value = ScriptedLLM(MWU_CODE), _ok([])
    profile = {**PROFILE, "numeric_cols": []}
    out = statistician_node(_state(dataset_profile=profile, directives=[MWU], directive_outcomes=[]))
    assert out["step_records"][-1]["status"] != "skipped"


def test_only_mode_skips_agents_without_requested_items():
    state = _state(directives=[MWU], directive_scope="only", directive_outcomes=[])
    eda = eda_node(state)
    viz = visualizer_node(state)
    assert eda["step_records"][-1]["status"] == "skipped" and eda["current_agent"] == "statistician"
    assert viz["step_records"][-1]["status"] == "skipped" and viz["current_agent"] == "reporter"


@patch("app.agents.visualizer.upload_chart_to_minio")
@patch("app.agents.visualizer.execute_python")
@patch("app.agents.visualizer.get_llm")
def test_visualizer_missing_chart_triggers_one_repair(mock_llm, mock_exec, mock_upload, tmp_path):
    chart = tmp_path / "V001.png"
    chart.write_bytes(b"png")
    good_code = "fig, ax = plt.subplots()\nsns.violinplot(data=df, x='department', y='salary')\nsave_chart(fig, 'V001')"
    llm = ScriptedLLM("plt.hist(df['age'])", good_code)
    mock_llm.return_value = llm
    mock_exec.side_effect = [
        _ok([{"finding_id": "V009", "type": "visualization", "title": "Age", "visualization_path": "V009"}]),
        _ok([{"finding_id": "V009", "type": "visualization", "title": "Age", "visualization_path": "V009"},
             {"finding_id": "V001", "type": "visualization", "title": "Salary by department",
              "visualization_path": "V001", "evidence": {"directive_id": "D2", "chart_type": "violin"}}],
            charts=[str(chart)]),
    ]
    mock_upload.side_effect = lambda path, sid: f"charts/{sid}/{path.rsplit('V', 1)[-1] and 'V001.png'}"
    out = visualizer_node(_state(directives=[VIOLIN], directive_outcomes=[]))
    assert len(llm.calls) == 2                                  # first attempt + exactly one repair
    [o] = out["directive_outcomes"]
    assert o["outcome"] == "fulfilled" and o["repair_attempted"]


@patch("app.agents.eda.get_llm")
def test_agent_crash_marks_its_items_failed(mock_llm):
    mock_llm.side_effect = RuntimeError("no providers")
    km = directive("D5", "eda", "kmeans", parameters={"n_clusters": 4})
    out = eda_node(_state(directives=[km], directive_outcomes=[]))
    assert out["directive_outcomes"][0]["outcome"] == "failed"
    assert "no providers" in out["directive_outcomes"][0]["reason"]


@patch("app.agents.orchestrator.get_llm")
def test_orchestrator_plan_lists_requested_items(mock_llm):
    llm = ScriptedLLM('{"analysis_plan": {"summary": "x", "phases": []}}')
    mock_llm.return_value = llm
    orchestrator_node(_state(directives=[MWU, REJECTED]))
    msg = _user_message(llm)
    assert "D1 [statistician] Mann-Whitney U test" in msg and "D3" not in msg


# ── Reporter and report section ───────────────────────────────────────────────

@patch("app.agents.reporter.get_creative_llm")
def test_reporter_adds_verified_section_and_warns_the_llm(mock_llm):
    llm = ScriptedLLM("# Report\n\n## Key Findings\nText\n\n## Limitations & Caveats\n- small n\n")
    mock_llm.return_value = llm
    declined = finding("S9", "statistician", "directive_not_performed", {"directive_id": "D4"})
    state = _state(
        findings=[finding("S001", "statistician", evidence={"directive_id": "D1", "test_statistic": 3.0, "p_value": 0.004}),
                  declined],
        directives=[MWU, VIOLIN, REJECTED],
        directive_outcomes=[{"id": "D1", "outcome": "fulfilled", "reason": None, "finding_ids": ["S001"], "checks": {}}],
    )
    out = reporter_node(state)
    md = out["report_markdown"]
    assert md.index("## Requested Analyses") < md.index("## Limitations")
    assert "| D1 |" in md and "Fulfilled" in md and "p_value=0.004" in md
    assert "| D2 |" in md and "Not performed" in md          # visualizer never reported on it
    assert "| D3 |" in md and "Rejected" in md and "5 groups" in md
    msg = _user_message(llm)
    assert "Never describe a requested analysis as performed" in msg
    assert "[S9]" not in msg                                  # declined notes stay out of the narrative input
    assert [d["outcome"] for d in out["directives"]] == ["fulfilled", "not_performed", "rejected"]


@patch("app.agents.reporter.get_creative_llm")
def test_reporter_fallback_also_contains_the_section(mock_llm):
    mock_llm.side_effect = RuntimeError("down")
    out = reporter_node(_state(directives=[REJECTED]))
    assert "## Requested Analyses" in out["report_markdown"] and "Rejected" in out["report_markdown"]


@patch("app.agents.reporter.get_creative_llm")
def test_reporter_without_directives_is_unchanged(mock_llm):
    llm = ScriptedLLM("# Report\n")
    mock_llm.return_value = llm
    out = reporter_node(_state())
    assert out["report_markdown"] == "# Report"
    assert "USER-REQUESTED" not in _user_message(llm) and "directives" not in out


def test_section_escapes_pipes_and_inserts_at_end_without_headings():
    d = directive("D1", "eda", None, validation="best_effort", source_text="a | b", outcome="unverified")
    section = build_section([d])
    assert "a / b" in section
    assert insert_section("# R\nbody", section).endswith(section)


def _pdf_text(pdf: bytes) -> str:
    """Page content streams, decoded (ReportLab writes them ASCII85 + Flate encoded)."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        raw = m.group(1).strip()
        for decode in (lambda b: zlib.decompress(base64.a85decode(b.removesuffix(b"~>"))),
                       zlib.decompress, lambda b: b):
            try:
                out.append(decode(raw).decode("latin-1"))
                break
            except Exception:
                continue
    return "".join(out)


def test_section_escapes_tag_like_text_but_not_comparisons():
    d = directive("D1", "eda", None, validation="best_effort", source_text="plot <group> vs </b> where p < 0.05",
                  outcome="rejected", reason="x")
    section = build_section([d])
    assert r"plot \<group> vs \</b> where p < 0.05" in section


def test_pdf_prints_escaped_tags_as_plain_text():
    md = "# R\n\n| # | Request |\n|---|---|\n| D1 | t-test of \\<value> by \\<group> |\n"
    text = _pdf_text(generate_pdf(md, title="T", filename="f.csv"))
    printed = "".join(re.findall(r"\((.*?)\) Tj", text))  # ReportLab splits runs at entities
    assert "t-test of <value> by <group>" in printed
    assert "\\<" not in text


def test_pdf_renders_markdown_tables_as_tables():
    md = ("# Report\n\n## Requested Analyses\n\n| # | Request | Status |\n|---|---|---|\n"
          "| D1 | Mann-Whitney of salary | Fulfilled |\n| D2 | t-test | Rejected |\n\nAfter the table.\n")
    pdf = generate_pdf(md, title="T", filename="pay.csv")
    text = _pdf_text(pdf)
    assert pdf.startswith(b"%PDF")
    assert "Fulfilled" in text and "Rejected" in text and "After the table." in text
    assert "|---" not in text and "| D1 |" not in text      # rendered as cells, not raw Markdown


def test_pdf_renders_the_real_requested_analyses_section():
    """Regression: a narrow '#' column next to long text columns once got a negative usable width."""
    directives = [
        directive(f"D{i}", "statistician", "mann_whitney_u", ["salary"], "gender", {"alpha": 0.01},
                  source_text="Mann-Whitney U test of salary by gender at 1% significance " * 2,
                  outcome="rejected", outcome_reason="A very long explanation of why this was rejected. " * 4)
        for i in range(1, 7)
    ]
    md = "# Report\n\n" + build_section(directives) + "\n## Limitations\n- n is small\n"
    pdf = generate_pdf(md, title="T", filename="pay.csv")
    text = _pdf_text(pdf)
    assert "Requested Analyses" in text and "D6" in text and "Limitations" in text
