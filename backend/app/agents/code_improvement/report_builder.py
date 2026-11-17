"""
Adaptive report builder.

The report is a structured document (sections of typed blocks). Every table, number
and chart is derived deterministically from measured/persisted data; only narrative
paragraphs come from the language model (and are labelled when unavailable).
The same document renders to Markdown (UI) and to PDF (services/code_report_service.py).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

from app.agents.code_improvement.classification import CATEGORY_LABELS
from app.agents.code_improvement.diffing import compute_diff
from app.agents.code_improvement.language import LANGUAGE_LABELS
from app.agents.code_improvement.metrics import METRIC_LABELS

VERSION_LABELS = {0: "Original", 1: "Iteration 1", 2: "Iteration 2", 3: "Iteration 3"}
STATUS_TEXT = {
    "validated": "VALIDATED — final version passed syntax, runtime, tests and type-regression checks.",
    "partially_validated": "PARTIALLY VALIDATED — static checks passed; runtime blocked by an environment limitation.",
    "failed_validation": "FAILED VALIDATION — the final version did not pass validation.",
    "execution_unavailable": "UNVALIDATED — sandbox execution was unavailable; only static checks were run.",
}
CHART_METRICS = ["avg_complexity", "max_complexity", "lint_issues", "type_errors", "duplication_pct",
                 "runtime_seconds", "peak_memory_mb", "lines_of_code"]


def P(text) -> dict:
    return {"type": "paragraph", "text": str(text or "").strip()}


def bullets(items) -> dict:
    return {"type": "bullets", "items": [str(i) for i in items if str(i).strip()]}


def table(columns, rows, caption=None) -> dict:
    return {"type": "table", "columns": columns, "rows": [[("" if c is None else str(c)) for c in r] for r in rows],
            "caption": caption}


def sub(text) -> dict:
    return {"type": "subheading", "text": text}


def status(label, value) -> dict:
    return {"type": "status", "label": label, "status": value}


def note(text) -> dict:
    return {"type": "note", "text": text}


def _fmt(v, unit=""):
    if v is None:
        return "unavailable"
    if isinstance(v, float):
        v = round(v, 3)
    return f"{v} {unit}".strip() if unit and unit not in ("lines", "issues", "errors", "tests") else str(v)


def _checks_table(validation: dict, caption: str) -> dict:
    rows = [[name.replace("_", " "), c.get("status", ""), c.get("summary", "")]
            for name, c in (validation.get("checks") or {}).items()]
    return table(["Check", "Status", "Result"], rows, caption)


def build_report_document(state: dict) -> dict:
    narrative = state.get("final_narrative") or {}
    assessment = state.get("original_assessment") or {}
    its = state.get("iterations") or []
    versions = state.get("versions") or []
    comp = state.get("comparative_metrics") or {"rows": [], "versions": []}
    env = state.get("environment") or {}
    final_status = state.get("final_status") or "execution_unavailable"
    llm_note = None
    if narrative.get("generated_by") == "fallback":
        llm_note = note(f"Narrative generated without the language model ({narrative.get('fallback_reason')}). "
                        "All tables and charts are measured data.")
    es = narrative.get("executive_summary") or {}
    sections = []

    # 1. Executive summary
    s1 = [status("Final validation status", final_status), P(STATUS_TEXT.get(final_status, final_status))]
    if llm_note:
        s1.append(llm_note)
    s1 += [sub("Objective"), P(es.get("objective") or state.get("task_prompt")),
           sub("Original implementation"), P(es.get("original_description") or assessment.get("purpose")),
           sub("Summary of improvements"), P(es.get("improvements_summary")),
           sub("Overall outcome"), P(es.get("overall_outcome"))]
    s1.append(table(["Iteration", "Validation", "Attempts", "Lines +/-", "Unresolved errors"], [
        [VERSION_LABELS[i["iteration"]], i.get("validation_status"), len(i.get("attempts") or []),
         f"+{(i.get('diff') or {}).get('stats', {}).get('lines_added', 0)} / "
         f"-{(i.get('diff') or {}).get('stats', {}).get('lines_removed', 0)}",
         len(i.get("unresolved_errors") or [])] for i in its], "Iteration outcomes"))
    sections.append(("executive_summary", "Executive Summary", s1))

    # 2. Original code assessment
    s2 = []
    if assessment.get("error"):
        s2.append(note(f"AI assessment: {assessment['error']}"))
    if assessment.get("unstructured"):
        s2 += [sub("Assessment (unstructured model output)"), P(assessment["unstructured"])]
    for key, title in (("purpose", "Purpose"), ("functionality", "Functionality"), ("architecture", "Architecture")):
        if assessment.get(key):
            s2 += [sub(title), P(assessment[key])]
    if assessment.get("strengths"):
        s2 += [sub("Strengths"), bullets(assessment["strengths"])]
    if assessment.get("weaknesses"):
        s2 += [sub("Weaknesses"), bullets(assessment["weaknesses"])]
    problems = [p for p in assessment.get("problems") or [] if isinstance(p, dict)]
    if problems:
        s2.append(table(["Problem", "Severity", "Location", "Description"],
                        [[p.get("title"), p.get("severity"), p.get("location"), p.get("description")] for p in problems],
                        "Identified problems"))
    qr = assessment.get("quality_rating") or {}
    if qr:
        s2 += [sub("Initial quality assessment"), P(f"{str(qr.get('overall', '')).capitalize()} — {qr.get('rationale', '')}")]
    sections.append(("original_assessment", "Original Code Assessment", s2 or [P("No assessment available.")]))

    # 3. Methodology assessment
    tech, anal = state.get("technical_methodology"), state.get("analytical_methodology")
    ma = narrative.get("methodology_assessment") or {}
    oma = assessment.get("methodology_assessment") or {}
    s3 = [sub("User-specified technical methodology"), P(tech or "None specified."),
          sub("User-specified analytical methodology"), P(anal or "None specified.")]
    s3 += [sub("Assessment against the technical methodology"), P(ma.get("technical") or oma.get("technical") or "—"),
           sub("Assessment against the analytical methodology"), P(ma.get("analytical") or oma.get("analytical") or "—")]
    adherence = [(i["iteration"], a) for i in its for a in i.get("methodology_adherence") or []]
    if adherence:
        s3.append(table(["Iteration", "Instruction", "Status", "Evidence"],
                        [[n, a.get("instruction"), a.get("status"), a.get("evidence")] for n, a in adherence],
                        "Methodology adherence reported per iteration"))
    conflicts = [(i["iteration"], c) for i in its for c in i.get("conflicts") or []]
    if conflicts:
        s3.append(table(["Iteration", "Instruction", "Conflict", "Alternative applied"],
                        [[n, c.get("instruction"), c.get("problem"), c.get("alternative")] for n, c in conflicts],
                        "Constraints and deviations"))
    if ma.get("deviations"):
        s3 += [sub("Deviations"), bullets(ma["deviations"])]
    if not (tech or anal):
        s3.append(note("No methodology was specified; the improvements follow the task prompt only."))
    sections.append(("methodology", "Methodology Assessment", s3))

    # 4. Initial technical analysis
    baseline = (state.get("baseline") or {}).get("validation") or {}
    s4 = []
    aspects = assessment.get("technical_aspects") or {}
    if aspects:
        s4.append(table(["Aspect", "Assessment (qualitative)"],
                        [[k.replace("_", " ").capitalize(), v] for k, v in aspects.items()], "Technical aspects"))
    s4.append(_checks_table(baseline, "Baseline validation of the original code (not counted as an attempt)"))
    s4.append(table(["Metric", "Value", "Source / note"], [
        [METRIC_LABELS.get(k, k), _fmt(m.get("value"), m.get("unit")), m.get("source") or m.get("note") or ""]
        for k, m in (baseline.get("metrics") or {}).items()], "Measured baseline metrics"))
    deps = env.get("dependencies") or {}
    s4 += [sub("Environment"), table(["Item", "Detail"], [
        ["Language", LANGUAGE_LABELS.get(state.get("language"), state.get("language"))],
        ["Required runtime", env.get("required_runtime")],
        ["Sandbox", f"{env.get('sandbox')} — {'available' if env.get('sandbox_available') else 'unavailable'}"
                    + (f" ({env.get('sandbox_reason')})" if not env.get("sandbox_available") else "")],
        ["Python / Node.js in sandbox", f"{env.get('python_version') or '—'} / {env.get('node_version') or '—'}"],
        ["Standard-library imports", ", ".join(deps.get("standard_library") or []) or "—"],
        ["Third-party imports available", ", ".join(deps.get("third_party_available") or []) or "—"],
        ["Missing dependencies", ", ".join(deps.get("missing") or []) or "none"],
        ["Dependency installation", env.get("dependency_installation")],
        ["Entry point", "executes on run" if (env.get("entry_point") or {}).get("executes_on_run") else "definitions only"],
    ])]
    if env.get("notes"):
        s4 += [sub("Environment notes"), bullets(env["notes"])]
    sections.append(("initial_analysis", "Initial Technical Analysis", s4))

    # 5-7. Iteration analyses
    ia = {a.get("iteration"): a for a in narrative.get("iteration_analyses") or [] if isinstance(a, dict)}
    for it in its:
        n = it["iteration"]
        blocks = [status(f"Iteration {n} validation", it.get("validation_status"))]
        if ia.get(n, {}).get("analysis"):
            blocks.append(P(ia[n]["analysis"]))
        if it.get("summary"):
            blocks += [sub("Changes made (model summary)"), P(it["summary"])]
        if it.get("rationale"):
            blocks += [sub("Technical rationale"), P(it["rationale"])]
        if it.get("no_change_reason"):
            blocks.append(note(f"Version kept unchanged: {it['no_change_reason']}"))
        if it.get("llm_error"):
            blocks.append(note(f"Model availability: {it['llm_error']}"))
        if it.get("carried_in_errors"):
            blocks += [sub("Errors carried in from the previous iteration"), bullets(
                f"{CATEGORY_LABELS.get(e.get('category'), e.get('category'))}: {e.get('message')}"
                for e in it["carried_in_errors"])]
        changes = [c for c in state.get("change_history") or [] if c.get("iteration") == n and c.get("origin") == "llm_described"]
        if changes:
            blocks.append(table(["Type", "Description", "Lines", "Linked diff hunks"],
                                [[c["change_type"], c["explanation"], c.get("line_reference") or "—",
                                  ", ".join(str(h + 1) for h in c.get("hunk_refs") or []) or "—"] for c in changes],
                                "Changes described by the model (linked to measured diff hunks)"))
        stats = (it.get("diff") or {}).get("stats") or {}
        blocks.append(table(["Measured diff", "Value"], [
            ["Lines added", stats.get("lines_added", 0)], ["Lines removed", stats.get("lines_removed", 0)],
            ["Hunks added / removed / modified",
             f"{stats.get('hunks_added', 0)} / {stats.get('hunks_removed', 0)} / {stats.get('hunks_modified', 0)}"],
            ["Similarity to input", f"{round(100 * stats.get('similarity', 1), 1)}%"]]))
        blocks.append(table(["Attempt", "Status", "Error type", "Message", "Duration"], [
            [a["attempt_number"], a["status"], CATEGORY_LABELS.get(a.get("error_category"), a.get("error_category") or "—"),
             (a.get("error_message") or "")[:300], f"{a.get('duration_seconds') or 0:.1f}s"]
            for a in it.get("attempts") or []], "Execution attempts"))
        final_v = (versions[n].get("validation") if len(versions) > n else {}) or {}
        if final_v.get("checks"):
            blocks.append(_checks_table(final_v, f"Validation of Version {n}"))
        if it.get("repair_diagnoses"):
            blocks += [sub("Error diagnoses"), bullets(it["repair_diagnoses"])]
        if it.get("resolved_errors"):
            blocks += [sub("Errors resolved"), bullets(
                f"{CATEGORY_LABELS.get(e.get('category'), e.get('category'))} (from iteration {e.get('iteration')})"
                for e in it["resolved_errors"])]
        if it.get("unresolved_errors"):
            blocks += [sub("Unresolved — passed to the next stage"), bullets(
                f"{CATEGORY_LABELS.get(e.get('category'), e.get('category'))}: {e.get('message')}"
                for e in it["unresolved_errors"])]
        lim = (ia.get(n, {}).get("remaining_limitations") or it.get("remaining_limitations") or [])
        if lim:
            blocks += [sub("Remaining limitations"), bullets(lim)]
        if n == 3 and narrative.get("final_implementation_assessment"):
            blocks += [sub("Final implementation assessment"), P(narrative["final_implementation_assessment"])]
        title = {1: "Iteration 1 Analysis — Initial Improvement", 2: "Iteration 2 Analysis — Refinement",
                 3: "Iteration 3 Analysis — Final Refinement"}[n]
        sections.append((f"iteration_{n}", title, blocks))

    # 8. Comparative analysis
    vlabels = [v["label"] for v in comp.get("versions", [])]
    vkeys = [str(v["version"]) for v in comp.get("versions", [])]
    rows = [[r["label"]] + [_fmt(r["values"].get(k), r.get("unit")) for k in vkeys] + [r["change"]]
            for r in comp.get("rows", [])]
    s8 = [table(["Metric"] + vlabels + ["Original → Final"], rows,
                "Measured metrics per version ('unavailable' = could not be measured reliably)"),
          note("Execution time and peak memory are single sandbox measurements including interpreter start-up; "
               "relative differences below 15% are reported as 'within noise' rather than as improvements.")]
    if narrative.get("comparative_analysis"):
        s8 += [sub("Interpretation"), P(narrative["comparative_analysis"])]
    if len(versions) > 1:
        overall = compute_diff(versions[0]["source"], versions[-1]["source"], "original", "final")
        st = overall["stats"]
        s8.append(P(f"Overall measured change Original → Final: +{st['lines_added']} / -{st['lines_removed']} lines "
                    f"in {len(overall['hunks'])} hunk(s); similarity {round(100 * st['similarity'], 1)}%."))
    s8.append({"type": "chart", "chart": "metrics_by_version", "caption": "Measured metrics by version"})
    sections.append(("comparative_analysis", "Comparative Analysis", s8))

    # 9. Execution and validation history
    all_attempts = [(i["iteration"], a) for i in its for a in i.get("attempts") or []]
    s9 = [table(["Iteration", "Attempt", "Status", "Error type", "Repairable", "Message"], [
        [n, a["attempt_number"], a["status"], CATEGORY_LABELS.get(a.get("error_category"), a.get("error_category") or "—"),
         "yes" if a.get("repairable") else "no", (a.get("error_message") or "")[:250]] for n, a in all_attempts],
        f"{len(all_attempts)} execution attempt(s) across {len(its)} iteration(s) (maximum 9)")]
    cats = Counter(a.get("error_category") for _, a in all_attempts if a.get("error_category"))
    if cats:
        s9.append(table(["Error type", "Occurrences"],
                        [[CATEGORY_LABELS.get(c, c), n] for c, n in cats.most_common()], "Errors encountered"))
    s9.append({"type": "chart", "chart": "attempts_per_iteration", "caption": "Attempt outcomes per iteration"})
    if cats:
        s9.append({"type": "chart", "chart": "error_categories", "caption": "Error types across all attempts"})
    s9 += [status("Final execution status", final_status), P(STATUS_TEXT.get(final_status, final_status))]
    sections.append(("execution_history", "Execution and Validation History", s9))

    # 10. Analytical assessment (domain-adaptive)
    aa = narrative.get("analytical_assessment") or {}
    points = [p for p in aa.get("points") or [] if isinstance(p, dict)]
    s10 = [P(f"Domain: {state.get('domain_label', 'General-purpose software')}. Assessment focus selected from the "
             "code, task and methodology: " + ", ".join(c["title"] for c in state.get("capabilities") or []
                                                         if not c.get("mandatory")) + ".")]
    if points:
        s10.append(table(["Aspect", "Assessment (qualitative)", "Evidence"],
                         [[p.get("aspect"), p.get("assessment"), p.get("evidence")] for p in points]))
    else:
        s10.append(note("No analytical assessment was produced by the model for this session."))
    sections.append(("analytical_assessment", aa.get("title") or "Analytical Assessment", s10))

    # 11. Remaining limitations
    lim = list(narrative.get("remaining_limitations") or [])
    lim += [f"Unresolved: {CATEGORY_LABELS.get(e.get('category'), e.get('category'))} — {e.get('message')}"
            for e in state.get("unresolved_errors") or []]
    lim += env.get("notes") or []
    sections.append(("limitations", "Remaining Limitations", [bullets(dict.fromkeys(lim)) if lim
                                                               else P("No remaining limitations were identified.")]))

    # 12. Recommendations
    recs = state.get("recommendations") or []
    s12 = [note("These recommendations were NOT implemented in the three iterations.")]
    for i, r in enumerate(recs, 1):
        s12 += [sub(f"{i}. {r['title']} ({r['priority']})"), table(["", ""], [
            ["What", r.get("what")], ["Why it matters", r.get("why")],
            ["Expected benefit", r.get("expected_benefit")], ["Approach", r.get("approach")],
            ["Priority", r.get("priority")]])]
    if not recs:
        s12.append(P("No recommendations were generated (the language model was unavailable or returned none)."))
    sections.append(("recommendations", "Future Recommendations", s12))

    # 13. Conclusion
    sections.append(("conclusion", "Conclusion", [P(narrative.get("conclusion") or STATUS_TEXT.get(final_status)),
                                                  status("Final validation status", final_status)]))

    # Appendices
    if versions:
        final_src = versions[-1]["source"]
        lines = final_src.split("\n")
        shown = "\n".join(lines[:400]) + (f"\n... [{len(lines) - 400} more lines — download the full file]"
                                          if len(lines) > 400 else "")
        sections.append(("appendix_final_code", "Appendix A — Final Source Code",
                         [{"type": "code", "language": state.get("language"), "code": shown}]))
        overall = compute_diff(versions[0]["source"], final_src, "original", "final")["unified"]
        dl = overall.split("\n")
        sections.append(("appendix_diff", "Appendix B — Unified Diff (Original → Final)",
                         [{"type": "code", "language": "diff",
                           "code": "\n".join(dl[:500]) + (f"\n... [{len(dl) - 500} more lines]" if len(dl) > 500 else "")
                           or "(no changes)"}]))

    numbered = []
    for idx, (sid, title, blocks) in enumerate(sections, 1):
        numbered.append({"id": sid, "number": idx if not sid.startswith("appendix") else None,
                         "title": title, "blocks": blocks})
    return {
        "title": f"Code Improvement Report — {state.get('filename')}",
        "meta": {
            "session_id": state.get("session_id"), "filename": state.get("filename"),
            "language": LANGUAGE_LABELS.get(state.get("language"), state.get("language")),
            "domain": state.get("domain_label"), "final_status": final_status,
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "iterations": len(its), "attempts": len(all_attempts), "llm_calls": state.get("llm_calls"),
        },
        "sections": numbered,
        "charts": _chart_data(state, comp, its),
    }


def _chart_data(state: dict, comp: dict, its: list[dict]) -> dict:
    charts: dict = {}
    series = []
    for r in comp.get("rows", []):
        if r["metric"] not in CHART_METRICS:
            continue
        vals = {k: v for k, v in r["values"].items() if isinstance(v, (int, float))}
        if len(vals) >= 2 and any(v != 0 for v in vals.values()):
            series.append({"metric": r["label"], "unit": r.get("unit", ""),
                           "values": {VERSION_LABELS[int(k)]: v for k, v in vals.items()}})
    if series:
        charts["metrics_by_version"] = {"type": "small_multiples", "series": series}
    per_iter = []
    for it in its:
        c = Counter(a["status"] for a in it.get("attempts") or [])
        per_iter.append({"iteration": VERSION_LABELS[it["iteration"]], **{k: c.get(k, 0) for k in
                         ("passed", "failed", "environment_blocked", "unvalidated")}})
    if any(sum(v for k, v in p.items() if k != "iteration") for p in per_iter):
        charts["attempts_per_iteration"] = {"type": "stacked_bar", "rows": per_iter}
    cats = Counter(CATEGORY_LABELS.get(a.get("error_category"), a.get("error_category"))
                   for it in its for a in it.get("attempts") or [] if a.get("error_category"))
    if cats:
        charts["error_categories"] = {"type": "hbar", "rows": [{"label": k, "value": v} for k, v in cats.most_common()]}
    return charts


# ── Markdown rendering ───────────────────────────────────────────────────────

def _md_cell(text: str) -> str:
    # No raw HTML: the UI renders this Markdown without HTML support (model text is untrusted).
    return " ".join(str(text).replace("|", "\\|").split())


def document_to_markdown(doc: dict) -> str:
    m = doc.get("meta", {})
    out = [f"# {doc['title']}", "",
           f"**Language:** {m.get('language')} · **Domain:** {m.get('domain')} · "
           f"**Final status:** `{m.get('final_status')}` · **Generated:** {m.get('generated_at')}", ""]
    for s in doc.get("sections", []):
        out.append(f"## {s['number']}. {s['title']}" if s.get("number") else f"## {s['title']}")
        out.append("")
        for b in s["blocks"]:
            t = b["type"]
            if t == "paragraph" and b["text"]:
                out += [b["text"], ""]
            elif t == "subheading":
                out += [f"### {b['text']}", ""]
            elif t == "bullets" and b["items"]:
                out += [f"- {i}" for i in b["items"]] + [""]
            elif t == "note":
                out += [f"> {b['text']}", ""]
            elif t == "status":
                out += [f"**{b['label']}:** `{b['status']}`", ""]
            elif t == "table" and b["rows"]:
                cols = b["columns"]
                if b.get("caption"):
                    out += [f"*{b['caption']}*", ""]
                header = [c or " " for c in cols]
                out.append("| " + " | ".join(_md_cell(c) for c in header) + " |")
                out.append("|" + "|".join("---" for _ in cols) + "|")
                out += ["| " + " | ".join(_md_cell(c) for c in row) + " |" for row in b["rows"]]
                out.append("")
            elif t == "code":
                out += [f"```{b.get('language') or ''}", b["code"], "```", ""]
            elif t == "chart" and b["chart"] in doc.get("charts", {}):
                out += [f"*[Chart: {b['caption']} — included in the PDF report]*", ""]
    return "\n".join(out)
