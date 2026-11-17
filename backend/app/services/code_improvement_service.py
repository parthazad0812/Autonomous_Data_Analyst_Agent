"""
Code Improvement Service — runs one Code Improvement Studio session.

Called from a FastAPI BackgroundTask. Independent of analysis_service.run_analysis:
it builds its own LangGraph workflow and state, persists through DBStudioStore and
publishes live events on the code-improvement:{session_id} channel.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app.agents.code_improvement.context import StudioContext
from app.agents.code_improvement.graph import run_workflow
from app.agents.code_improvement.language import detect_js_module_type
from app.config import settings
from app.db.database import SessionLocal
from app.models.code_improvement import (
    CodeExecutionAttempt, CodeImprovementIteration, CodeImprovementReport, CodeImprovementSession,
)
from app.services.code_improvement_store import DBStudioStore

logger = logging.getLogger(__name__)


def _default_llm_factory(light: bool):
    from app.agents.llm_client import get_llm
    return get_llm(light=light)


def _default_emitter(session_id: str):
    from app.api.code_improvement_ws import publish_code_event_sync
    return lambda event: publish_code_event_sync(session_id, event)


def _default_pdf_builder(document: dict) -> bytes:
    from app.services.code_report_service import build_code_report_pdf
    return build_code_report_pdf(document)


def _load(session_id: str, session_factory) -> dict | None:
    db = session_factory()
    try:
        s = db.query(CodeImprovementSession).filter(CodeImprovementSession.id == session_id).first()
        if not s:
            return None
        return {
            "id": s.id, "filename": s.original_filename, "language": s.programming_language,
            "source": s.original_source, "task": s.task_prompt, "technical": s.technical_methodology or "",
            "analytical": s.analytical_methodology or "",
        }
    finally:
        db.close()


def run_code_improvement(
    session_id: str,
    *,
    llm_factory=None,
    sandbox=None,
    session_factory=SessionLocal,
    artifacts=None,
    emitter=None,
    pdf_builder=None,
) -> dict | None:
    """Run the full workflow for a session. Never raises; failures are persisted on the session."""
    info = _load(session_id, session_factory)
    if not info:
        logger.error("code-improvement session %s not found", session_id)
        return None

    if sandbox is None:
        from app.agents.tools.sandbox import get_default_sandbox
        sandbox = get_default_sandbox()
    store = DBStudioStore(session_id, session_factory=session_factory, artifacts=artifacts, language=info["language"])
    ctx = StudioContext(
        llm_factory=llm_factory or _default_llm_factory,
        sandbox=sandbox,
        store=store,
        emitter=emitter if emitter is not None else _default_emitter(session_id),
        runtime_timeout=settings.sandbox_timeout_seconds,
        pdf_builder=pdf_builder if pdf_builder is not None else _default_pdf_builder,
        llm_timeout=settings.code_improvement_llm_timeout_seconds,
    )
    ext = "." + info["filename"].rsplit(".", 1)[-1].lower() if "." in info["filename"] else ""
    initial = {
        "session_id": session_id,
        "filename": info["filename"],
        "language": info["language"],
        "module_type": "script" if info["language"] == "python" else detect_js_module_type(info["source"], ext),
        "original_source": info["source"],
        "task_prompt": info["task"],
        "technical_methodology": info["technical"],
        "analytical_methodology": info["analytical"],
        "errors": [],
    }
    try:
        final = run_workflow(initial, ctx)
        if store.failures:
            logger.warning("session %s completed with %d persistence failure(s)", session_id, len(store.failures))
        return final
    except Exception as e:
        logger.exception("code-improvement session %s crashed", session_id)
        store.update_session(status="failed", error_message=f"{type(e).__name__}: {e}",
                             completed_at=datetime.now(timezone.utc))
        ctx.emit("session_failed", f"Session failed: {e}. Completed iterations are preserved.", status="failed")
        return None


def mark_if_stale(session: CodeImprovementSession, db) -> bool:
    """A 'running' session with no update for a long time lost its worker (e.g. server restart)."""
    if session.status != "running" or not session.updated_at:
        return False
    updated = session.updated_at if session.updated_at.tzinfo else session.updated_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - updated < timedelta(minutes=settings.code_improvement_stale_minutes):
        return False
    session.status = "interrupted"
    session.error_message = ("The worker stopped before completion (no progress for "
                             f"{settings.code_improvement_stale_minutes} minutes). Completed iterations are preserved.")
    db.commit()
    return True


# ── Rebuilding a report from persisted records (report regeneration) ────────

def state_from_db(session_id: str, db) -> dict | None:
    """Reconstruct the report-relevant state from the database (no LLM involved)."""
    s = db.query(CodeImprovementSession).filter(CodeImprovementSession.id == session_id).first()
    if not s:
        return None
    its = (db.query(CodeImprovementIteration).filter(CodeImprovementIteration.session_id == session_id)
           .order_by(CodeImprovementIteration.iteration_number).all())
    baseline = s.baseline_validation or {}
    versions = [{"version": 0, "label": "Original", "source": s.original_source, "validation": baseline}]
    iterations, changes = [], []
    from app.models.code_improvement import CodeChangeRecord
    for it in its:
        attempts = (db.query(CodeExecutionAttempt).filter(CodeExecutionAttempt.iteration_id == it.id)
                    .order_by(CodeExecutionAttempt.attempt_number).all())
        att = [{"attempt_number": a.attempt_number, "status": a.execution_status, "error_category": a.error_type,
                "error_message": a.error_message, "repairable": a.repairable, "checks": a.validation_results or {},
                "duration_seconds": float(a.duration_seconds or 0)} for a in attempts]
        iterations.append({
            "iteration": it.iteration_number, "validation_status": it.validation_status, "attempts": att,
            "summary": it.change_summary, "rationale": it.improvement_rationale, "no_change_reason": it.no_change_reason,
            "methodology_adherence": it.methodology_adherence or [], "conflicts": it.methodology_conflicts or [],
            "carried_in_errors": it.carried_in_errors or [], "unresolved_errors": it.unresolved_errors or [],
            "resolved_errors": it.resolved_errors or [], "diff": it.diff or {}, "llm_error": it.llm_error,
        })
        last_checks = att[-1]["checks"] if att else {}
        versions.append({"version": it.iteration_number, "label": f"Iteration {it.iteration_number}",
                         "source": it.generated_source or it.input_source,
                         "validation": {"status": it.validation_status, "checks": last_checks, "metrics": it.metrics or {}}})
        for c in db.query(CodeChangeRecord).filter(CodeChangeRecord.iteration_id == it.id).all():
            changes.append({"iteration": it.iteration_number, "origin": c.origin, "change_type": c.change_type,
                            "line_reference": c.line_reference, "explanation": c.explanation or "",
                            "rationale": c.rationale})
    report = db.query(CodeImprovementReport).filter(CodeImprovementReport.session_id == session_id).first()
    env = s.environment or {}
    from app.agents.code_improvement.nodes import _fallback_narrative, comparative_metrics
    state = {
        "session_id": s.id, "filename": s.original_filename, "language": s.programming_language,
        "task_prompt": s.task_prompt, "technical_methodology": s.technical_methodology,
        "analytical_methodology": s.analytical_methodology, "environment": env,
        "capabilities": s.capabilities or [], "domain": env.get("domain", "general"),
        "domain_label": env.get("domain_label", "General-purpose software"),
        "original_assessment": s.original_assessment or {}, "baseline": {"validation": baseline},
        "versions": versions, "iterations": iterations, "change_history": changes,
        "unresolved_errors": iterations[-1]["unresolved_errors"] if iterations else [],
        "comparative_metrics": s.comparative_metrics or comparative_metrics(versions),
        "final_status": s.final_status, "recommendations": (report.recommendations if report else None) or [],
        "llm_calls": s.total_llm_calls,
    }
    state["final_narrative"] = _fallback_narrative(state, "report regenerated from stored records")
    return state
