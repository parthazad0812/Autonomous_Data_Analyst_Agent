"""
"Requested Analyses" report section — built from verified outcomes by code, not by the LLM,
so the report can never overstate what was done.
"""

from __future__ import annotations

import re

from app.agents.directives.prompting import describe

STATUS_LABELS = {
    "fulfilled": "Fulfilled",
    "partially_fulfilled": "Partially fulfilled",
    "unverified": "Done (unverified)",
    "not_performed": "Not performed",
    "failed": "Failed",
    "rejected": "Rejected",
    "pending": "Pending",
}
_ORDER = ("fulfilled", "partially_fulfilled", "unverified", "not_performed", "failed", "rejected", "pending")
_STAT_KEYS = ("test_statistic", "statistic", "p_value", "pvalue", "effect_size", "r", "rho", "tau", "r_squared",
              "n_clusters", "silhouette", "n_outliers", "outlier_count")


def _cell(text: str, limit: int = 220) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip().replace("|", "/")
    t = t if len(t) <= limit else t[: limit - 1] + "…"
    # Backslash-escape anything tag-like ("<group>", "</b>", "<!--") so viewers that render raw HTML
    # show it as text; comparisons such as "p < 0.05" are not tag-like and stay as they are.
    return re.sub(r"<(?=[A-Za-z/!?])", r"\\<", t)


def _fmt(v) -> str:
    return f"{v:.4g}" if isinstance(v, float) else str(v)


def _result_text(d: dict, findings_by_id: dict[str, dict]) -> str:
    outcome = d.get("outcome") or "pending"
    if outcome in ("fulfilled", "partially_fulfilled", "unverified"):
        parts = []
        for fid in d.get("finding_ids") or []:
            f = findings_by_id.get(fid)
            if not f:
                continue
            ev = f.get("evidence") or {}
            stats = ", ".join(f"{k}={_fmt(ev[k])}" for k in _STAT_KEYS
                              if isinstance(ev.get(k), (int, float)) and not isinstance(ev.get(k), bool))
            parts.append(f"{f.get('title', fid)}" + (f" ({stats})" if stats else "") + f" [{fid}]")
        text = "; ".join(parts) or "Result reported."
        if outcome != "fulfilled" and d.get("outcome_reason"):
            text += f" Note: {d['outcome_reason']}"
        return text
    return d.get("outcome_reason") or d.get("reason") or ""


def build_section(directives: list[dict] | None, findings: list[dict] | None = None) -> str:
    if not directives:
        return ""
    findings_by_id = {f.get("finding_id"): f for f in findings or [] if f.get("finding_id")}
    counts = {k: sum(1 for d in directives if (d.get("outcome") or "pending") == k) for k in _ORDER}
    summary = ", ".join(f"{n} {STATUS_LABELS[k].lower()}" for k, n in counts.items() if n)
    n = len(directives)
    lines = [
        "## Requested Analyses",
        "",
        f"You asked for {n} specific analys{'is' if n == 1 else 'es'}: {summary}. "
        "Each status below is verified from the code that was executed and the results it produced.",
        "",
        "| # | Your request | Interpreted as | Status | Result / reason |",
        "|---|---|---|---|---|",
    ]
    for d in directives:
        lines.append(
            f"| {d['id']} | {_cell(d.get('source_text') or '—', 120)} | {_cell(describe(d, with_text=False), 160)} "
            f"| {STATUS_LABELS.get(d.get('outcome') or 'pending', d.get('outcome'))} "
            f"| {_cell(_result_text(d, findings_by_id))} |"
        )
    return "\n".join(lines) + "\n"


def insert_section(report_md: str, section: str) -> str:
    """Place the section before 'Limitations' (or 'Recommendations'), else append it."""
    if not section:
        return report_md
    for heading in (r"^##\s+Limitations", r"^##\s+Recommendations"):
        m = re.search(heading, report_md, re.M | re.I)
        if m:
            return report_md[: m.start()] + section + "\n" + report_md[m.start():]
    return report_md.rstrip() + "\n\n" + section
