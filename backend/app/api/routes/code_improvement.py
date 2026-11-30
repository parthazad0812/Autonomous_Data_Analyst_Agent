"""
Code Improvement Studio API — independent of /upload and /analysis.

POST   /code-improvement/upload                  upload one source file + task + methodologies
GET    /code-improvement/sessions                the user's sessions
GET    /code-improvement/{id}                    session detail (status, environment, metrics, iteration summary)
POST   /code-improvement/{id}/start              run the three-iteration workflow in the background
GET    /code-improvement/{id}/iterations         iterations with every execution attempt (+ baseline)
GET    /code-improvement/{id}/versions           source of Original and Versions 1-3
GET    /code-improvement/{id}/history            change records + measured diffs
GET    /code-improvement/{id}/report             report (markdown + structured content + recommendations)
GET    /code-improvement/{id}/report/pdf         PDF download
POST   /code-improvement/{id}/report/regenerate  rebuild the report/PDF from stored records
GET    /code-improvement/{id}/download/{version} original | v1 | v2 | v3 | final
DELETE /code-improvement/{id}                    delete the session and its artifacts
WS     /ws/code-improvement/{id}?token=…          live events (app/api/code_improvement_ws.py)
"""

from __future__ import annotations

import io
import os

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.agents.code_improvement.diffing import compute_diff
from app.agents.code_improvement.language import SourceValidationError, inspect_source
from app.api.dependencies import get_current_user
from app.config import settings
from app.core.logging import get_logger
from app.db.database import get_db
from app.models.code_improvement import (
    CodeChangeRecord, CodeExecutionAttempt, CodeImprovementIteration, CodeImprovementReport, CodeImprovementSession,
)
from app.models.user import User
from app.schemas.code_improvement import (
    AttemptOut, ChangeRecordOut, CodeSessionDetail, CodeSessionListOut, CodeSessionOut, CodeUploadResponse,
    HistoryOut, IterationOut, IterationsOut, IterationSummary, ReportOut, StartResponse, VersionOut,
)
from app.services.code_improvement_service import mark_if_stale, run_code_improvement, state_from_db
from app.services.code_improvement_store import MinioArtifacts, artifact_prefix

log = get_logger(__name__)

router = APIRouter(prefix="/code-improvement", tags=["Code Improvement Studio"])

_MEDIA = {"python": "text/x-python", "javascript": "text/javascript", "typescript": "text/typescript"}

# Swappable in tests (fake artifact store).
artifacts = MinioArtifacts()


def _get_or_404(session_id: str, db: Session, user: User) -> CodeImprovementSession:
    s = (db.query(CodeImprovementSession)
         .filter(CodeImprovementSession.id == session_id, CodeImprovementSession.user_id == user.id).first())
    if not s:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    mark_if_stale(s, db)
    return s


def _clean_text(value: str | None, field: str, required: bool = False) -> str | None:
    value = (value or "").strip()
    if required and len(value) < 3:
        raise HTTPException(status_code=422, detail=f"{field} is required (at least 3 characters).")
    if len(value) > settings.code_improvement_max_text_chars:
        raise HTTPException(status_code=422,
                            detail=f"{field} is too long (max {settings.code_improvement_max_text_chars} characters).")
    return value or None


# ── Upload ────────────────────────────────────────────────────────────────────

@router.post("/upload", response_model=CodeUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_source(
    file: UploadFile = File(..., description="One source file: .py, .js, .mjs, .cjs or .ts"),
    task_prompt: str = Form(..., description="What the improvement should achieve"),
    technical_methodology: str = Form(default=""),
    analytical_methodology: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    task = _clean_text(task_prompt, "Task prompt", required=True)
    technical = _clean_text(technical_methodology, "Technical methodology")
    analytical = _clean_text(analytical_methodology, "Analytical methodology")

    limit = settings.code_improvement_max_file_kb * 1024
    raw = await file.read(limit + 1)
    try:
        info = inspect_source(file.filename or "", raw, settings.code_improvement_max_file_kb,
                              settings.code_improvement_max_lines)
    except SourceValidationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))

    session = CodeImprovementSession(
        user_id=current_user.id, title=task[:120], original_filename=info.filename,
        programming_language=info.language, file_size_bytes=info.size_bytes, line_count=info.line_count,
        source_sha256=info.sha256, original_source=info.source, task_prompt=task,
        technical_methodology=technical, analytical_methodology=analytical, status="pending",
        current_iteration=0, total_llm_calls=0, upload_warnings=info.warnings,
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    location = artifacts.put(f"{artifact_prefix(session.id)}original/{info.filename}", raw,
                             _MEDIA.get(info.language, "text/plain"))
    if location:
        session.original_file_location = location
        db.commit()
        db.refresh(session)
    log.info("Code improvement source uploaded", session_id=session.id, language=info.language,
             size=info.size_bytes, stored=bool(location))
    return CodeUploadResponse.model_validate(session)


@router.get("/sessions", response_model=CodeSessionListOut)
def list_sessions(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = (db.query(CodeImprovementSession).filter(CodeImprovementSession.user_id == current_user.id)
            .order_by(CodeImprovementSession.created_at.desc()).all())
    for r in rows:
        mark_if_stale(r, db)
    return CodeSessionListOut(sessions=[CodeSessionOut.model_validate(r) for r in rows], total=len(rows))


# ── Session detail & start ───────────────────────────────────────────────────

@router.get("/{session_id}", response_model=CodeSessionDetail)
def get_session(session_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    s = _get_or_404(session_id, db, current_user)
    its = (db.query(CodeImprovementIteration).filter(CodeImprovementIteration.session_id == session_id)
           .order_by(CodeImprovementIteration.iteration_number).all())
    summaries = []
    for it in its:
        n_attempts = db.query(CodeExecutionAttempt).filter(CodeExecutionAttempt.iteration_id == it.id).count()
        stats = (it.diff or {}).get("stats") or {}
        summaries.append(IterationSummary(
            iteration_number=it.iteration_number, status=it.status, validation_status=it.validation_status,
            attempts=n_attempts, lines_added=stats.get("lines_added"), lines_removed=stats.get("lines_removed"),
            unresolved_errors=len(it.unresolved_errors or []),
        ))
    report = db.query(CodeImprovementReport).filter(CodeImprovementReport.session_id == session_id).first()
    base = CodeSessionOut.model_validate(s).model_dump()
    return CodeSessionDetail(
        **base, environment=s.environment, capabilities=s.capabilities, original_assessment=s.original_assessment,
        baseline_validation=s.baseline_validation, comparative_metrics=s.comparative_metrics, iterations=summaries,
        report_status=report.status if report else None, has_pdf=bool(report and report.report_content),
    )


@router.post("/{session_id}/start", response_model=StartResponse)
def start_session(session_id: str, background_tasks: BackgroundTasks, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    s = _get_or_404(session_id, db, current_user)
    if s.status == "running":
        raise HTTPException(status_code=409, detail="This improvement session is already running.")
    if s.status in ("completed", "failed", "interrupted"):
        raise HTTPException(status_code=409,
                            detail=f"This session has already {s.status}. Upload the file again to start a new session.")
    other = (db.query(CodeImprovementSession.id)
             .filter(CodeImprovementSession.user_id == current_user.id, CodeImprovementSession.status == "running",
                     CodeImprovementSession.id != session_id).first())
    if other:
        raise HTTPException(status_code=409,
                            detail="Another improvement session is still running. Wait for it to finish.")
    s.status = "running"
    s.stage = "queued"
    db.commit()
    log.info("Code improvement started", session_id=session_id, user_id=str(current_user.id))
    background_tasks.add_task(run_code_improvement, session_id)
    return StartResponse(session_id=session_id, status="running",
                         message="Improvement started. Connect to /ws/code-improvement/{id} for live progress.")


# ── Iterations, versions, history ────────────────────────────────────────────

@router.get("/{session_id}/iterations", response_model=IterationsOut)
def get_iterations(session_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _get_or_404(session_id, db, current_user)
    baseline = (db.query(CodeExecutionAttempt)
                .filter(CodeExecutionAttempt.session_id == session_id, CodeExecutionAttempt.is_baseline.is_(True))
                .first())
    out = []
    for it in (db.query(CodeImprovementIteration).filter(CodeImprovementIteration.session_id == session_id)
               .order_by(CodeImprovementIteration.iteration_number).all()):
        attempts = (db.query(CodeExecutionAttempt).filter(CodeExecutionAttempt.iteration_id == it.id)
                    .order_by(CodeExecutionAttempt.attempt_number).all())
        out.append(IterationOut(
            id=it.id, iteration_number=it.iteration_number, input_version=it.input_version, status=it.status,
            validation_status=it.validation_status, change_summary=it.change_summary,
            improvement_rationale=it.improvement_rationale, no_change_reason=it.no_change_reason,
            methodology_adherence=it.methodology_adherence, methodology_conflicts=it.methodology_conflicts,
            carried_in_errors=it.carried_in_errors, unresolved_errors=it.unresolved_errors,
            resolved_errors=it.resolved_errors, diff_stats=(it.diff or {}).get("stats"), metrics=it.metrics,
            llm_error=it.llm_error, started_at=it.started_at, completed_at=it.completed_at,
            attempts=[AttemptOut.model_validate(a) for a in attempts],
        ))
    return IterationsOut(baseline=AttemptOut.model_validate(baseline) if baseline else None, iterations=out)


def _versions(s: CodeImprovementSession, db: Session) -> list[VersionOut]:
    versions = [VersionOut(version=0, key="original", label="Original", source=s.original_source,
                           validation_status=(s.baseline_validation or {}).get("status"))]
    for it in (db.query(CodeImprovementIteration).filter(CodeImprovementIteration.session_id == s.id)
               .order_by(CodeImprovementIteration.iteration_number).all()):
        if it.generated_source is None:
            continue  # iteration still running
        versions.append(VersionOut(version=it.iteration_number, key=f"v{it.iteration_number}",
                                   label=f"Iteration {it.iteration_number}", source=it.generated_source,
                                   validation_status=it.validation_status))
    return versions


@router.get("/{session_id}/versions", response_model=list[VersionOut])
def get_versions(session_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _versions(_get_or_404(session_id, db, current_user), db)


@router.get("/{session_id}/history", response_model=HistoryOut)
def get_history(session_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    s = _get_or_404(session_id, db, current_user)
    changes = (db.query(CodeChangeRecord).filter(CodeChangeRecord.session_id == session_id)
               .order_by(CodeChangeRecord.iteration_number, CodeChangeRecord.created_at).all())
    diffs = []
    for it in (db.query(CodeImprovementIteration).filter(CodeImprovementIteration.session_id == session_id)
               .order_by(CodeImprovementIteration.iteration_number).all()):
        if it.diff:
            diffs.append({"iteration": it.iteration_number, **it.diff})
    versions = _versions(s, db)
    if len(versions) > 1:
        diffs.append({"iteration": None, **compute_diff(versions[0].source, versions[-1].source, "original",
                                                        versions[-1].key)})
    return HistoryOut(changes=[ChangeRecordOut.model_validate(c) for c in changes], diffs=diffs)


# ── Report ───────────────────────────────────────────────────────────────────

def _report_or_404(session_id: str, db: Session) -> CodeImprovementReport:
    r = db.query(CodeImprovementReport).filter(CodeImprovementReport.session_id == session_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Report not generated yet.")
    return r


@router.get("/{session_id}/report", response_model=ReportOut)
def get_report(session_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _get_or_404(session_id, db, current_user)
    r = _report_or_404(session_id, db)
    return ReportOut(session_id=session_id, status=r.status, report_markdown=r.report_markdown,
                     report_content=r.report_content, recommendations=r.recommendations,
                     error_message=r.error_message, has_pdf=bool(r.report_content), updated_at=r.updated_at)


def _pdf_name(s: CodeImprovementSession) -> str:
    return f"{s.original_filename.rsplit('.', 1)[0]}_improvement_report.pdf"


@router.get("/{session_id}/report/pdf")
def download_report_pdf(session_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    s = _get_or_404(session_id, db, current_user)
    r = _report_or_404(session_id, db)
    pdf = artifacts.get(r.report_location) if r.report_location else None
    if pdf is None:
        if not r.report_content:
            raise HTTPException(status_code=409, detail="The report content is unavailable; regenerate the report.")
        try:
            from app.services.code_report_service import build_code_report_pdf
            pdf = build_code_report_pdf(r.report_content)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"PDF generation failed: {e}")
        location = artifacts.put(f"{artifact_prefix(session_id)}report/{_pdf_name(s)}", pdf, "application/pdf")
        if location:
            r.report_location = location
            db.commit()
    return StreamingResponse(io.BytesIO(pdf), media_type="application/pdf",
                             headers={"Content-Disposition": f'attachment; filename="{_pdf_name(s)}"'})


@router.post("/{session_id}/report/regenerate", response_model=ReportOut)
def regenerate_report(session_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Rebuild the report from stored records (no LLM call). Code versions are never touched."""
    s = _get_or_404(session_id, db, current_user)
    if s.status == "running":
        raise HTTPException(status_code=409, detail="The session is still running.")
    if not db.query(CodeImprovementIteration).filter(CodeImprovementIteration.session_id == session_id).count():
        raise HTTPException(status_code=409, detail="No iterations were completed; there is nothing to report.")
    from app.agents.code_improvement.report_builder import build_report_document, document_to_markdown
    from app.services.code_report_service import build_code_report_pdf

    existing = db.query(CodeImprovementReport).filter(CodeImprovementReport.session_id == session_id).first()
    if existing and existing.report_content:
        document = existing.report_content   # keep the original narrative; only re-render the PDF
    else:
        document = build_report_document(state_from_db(session_id, db))
    try:
        pdf = build_code_report_pdf(document)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"PDF generation failed: {e}")
    if existing is None:
        existing = CodeImprovementReport(session_id=session_id)
        db.add(existing)
    existing.status = "completed"
    existing.report_content = document
    existing.report_markdown = document_to_markdown(document)
    existing.error_message = None
    existing.report_location = artifacts.put(f"{artifact_prefix(session_id)}report/{_pdf_name(s)}", pdf,
                                             "application/pdf") or existing.report_location
    db.commit()
    db.refresh(existing)
    return ReportOut(session_id=session_id, status=existing.status, report_markdown=existing.report_markdown,
                     report_content=existing.report_content, recommendations=existing.recommendations,
                     error_message=None, has_pdf=True, updated_at=existing.updated_at)


# ── Downloads & delete ───────────────────────────────────────────────────────

@router.get("/{session_id}/download/{version}")
def download_version(session_id: str, version: str, db: Session = Depends(get_db),
                     current_user: User = Depends(get_current_user)):
    s = _get_or_404(session_id, db, current_user)
    versions = {v.key: v for v in _versions(s, db)}
    key = version.lower()
    if key == "final":
        if len(versions) < 2:
            raise HTTPException(status_code=404, detail="No improved version is available yet.")
        key = list(versions)[-1]
    if key not in versions:
        raise HTTPException(status_code=404, detail="Version not found. Use original, v1, v2, v3 or final.")
    stem, ext = os.path.splitext(s.original_filename)
    name = s.original_filename if key == "original" else f"{stem}.{key}{ext}"
    return StreamingResponse(io.BytesIO(versions[key].source.encode("utf-8")),
                             media_type=_MEDIA.get(s.programming_language, "text/plain"),
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(session_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    s = _get_or_404(session_id, db, current_user)
    if s.status == "running":
        raise HTTPException(status_code=409, detail="A running session cannot be deleted.")
    # Explicit child deletes keep this portable to databases without FK cascades enabled.
    db.query(CodeChangeRecord).filter(CodeChangeRecord.session_id == session_id).delete()
    db.query(CodeExecutionAttempt).filter(CodeExecutionAttempt.session_id == session_id).delete()
    db.query(CodeImprovementIteration).filter(CodeImprovementIteration.session_id == session_id).delete()
    db.query(CodeImprovementReport).filter(CodeImprovementReport.session_id == session_id).delete()
    db.delete(s)
    db.commit()
    artifacts.delete_prefix(artifact_prefix(session_id))
