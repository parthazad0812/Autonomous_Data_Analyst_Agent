"""
Scenario 7 — the six-agent analysis pipeline is unchanged — plus PDF report rendering.
"""

from app.agents.graph import analysis_graph
from app.main import app


def test_analysis_graph_is_unchanged():
    g = analysis_graph.get_graph()
    assert set(g.nodes) == {"__start__", "orchestrator", "profiler", "eda", "statistician", "visualizer",
                            "reporter", "__end__"}
    edges = {(e.source, e.target) for e in g.edges}
    assert edges == {("__start__", "orchestrator"), ("orchestrator", "profiler"), ("profiler", "eda"),
                     ("eda", "statistician"), ("statistician", "visualizer"), ("visualizer", "reporter"),
                     ("reporter", "__end__")}


def test_analysis_state_schema_is_unchanged():
    from app.agents.state import AnalysisState
    # The three directive keys belong to user-directed analysis (an analysis-pipeline feature), not to Code Studio.
    assert set(AnalysisState.__annotations__) == {
        "session_id", "user_query", "dataset_filename", "dataset_minio_path", "dataset_profile", "analysis_plan",
        "findings", "chart_paths", "report_markdown", "step_records", "error_count", "current_agent",
        "total_llm_tokens", "total_llm_cost", "_local_dataset_path", "_charts_dir",
        "directives", "directive_scope", "directive_outcomes"}


def test_existing_routes_still_registered():
    paths = {getattr(r, "path", "") for r in app.routes}
    for p in ("/api/v1/upload", "/api/v1/upload/sessions", "/api/v1/analysis/{session_id}/start",
              "/api/v1/analysis/{session_id}/report/pdf", "/ws/analysis/{session_id}", "/health"):
        assert p in paths, p


def test_code_improvement_does_not_import_the_analysis_graph():
    import app.agents.code_improvement.graph as cg
    import app.agents.code_improvement.nodes as cn
    src = open(cg.__file__, encoding="utf-8").read() + open(cn.__file__, encoding="utf-8").read()
    assert "app.agents.graph" not in src and "analysis_graph" not in src


def test_pdf_renders_all_sections_and_charts():
    from app.services.code_report_service import build_code_report_pdf, render_chart
    doc = {
        "title": "Code Improvement Report — stats.py",
        "meta": {"filename": "stats.py", "language": "Python", "domain": "General", "final_status": "validated",
                 "generated_at": "2026-11-17 12:00 UTC", "iterations": 3, "attempts": 4},
        "sections": [
            {"id": "executive_summary", "number": 1, "title": "Executive Summary", "blocks": [
                {"type": "status", "label": "Final validation status", "status": "validated"},
                {"type": "paragraph", "text": "Uses `math.fsum` & **validated** <tags> escaped."},
                {"type": "bullets", "items": ["one", "two"]},
                {"type": "note", "text": "note"},
                {"type": "table", "columns": ["A", "B"], "rows": [["1", "2" * 400]], "caption": "cap"}]},
            {"id": "comparative_analysis", "number": 8, "title": "Comparative Analysis", "blocks": [
                {"type": "chart", "chart": "metrics_by_version", "caption": "metrics"},
                {"type": "chart", "chart": "attempts_per_iteration", "caption": "attempts"},
                {"type": "chart", "chart": "error_categories", "caption": "errors"}]},
            {"id": "appendix_final_code", "number": None, "title": "Appendix A", "blocks": [
                {"type": "code", "language": "python", "code": "x = 1\n" * 200 + "y" * 300}]},
        ],
        "charts": {
            "metrics_by_version": {"type": "small_multiples", "series": [
                {"metric": "Lint issues", "unit": "issues", "values": {"Original": 4, "Iteration 3": 1}}]},
            "attempts_per_iteration": {"type": "stacked_bar", "rows": [
                {"iteration": "Iteration 1", "passed": 1, "failed": 1, "environment_blocked": 0, "unvalidated": 0}]},
            "error_categories": {"type": "hbar", "rows": [{"label": "Runtime error", "value": 2}]},
        },
    }
    for cid, spec in doc["charts"].items():
        assert render_chart(cid, spec).startswith(b"\x89PNG")
    pdf = build_code_report_pdf(doc)
    assert pdf.startswith(b"%PDF") and len(pdf) > 20_000
