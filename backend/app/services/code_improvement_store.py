"""
Persistence for Code Improvement Studio runs.

Follows the analysis service's pattern: every write opens its own short-lived DB
session (long LLM/sandbox phases never hold a connection), with retries on transient
connection errors. Writes happen as soon as each stage finishes, so a crash later in
the run never removes completed iterations. Store methods never raise into the workflow.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from sqlalchemy.exc import OperationalError

from app.db.database import SessionLocal
from app.models.code_improvement import (
    CodeChangeRecord, CodeExecutionAttempt, CodeImprovementIteration, CodeImprovementReport, CodeImprovementSession,
)

logger = logging.getLogger(__name__)

_CONTENT_TYPES = {"python": "text/x-python", "javascript": "text/javascript", "typescript": "text/typescript"}


class MinioArtifacts:
    """Uploads artifacts to MinIO under code-improvement/{session_id}/. Best effort."""

    def put(self, object_name: str, data: bytes, content_type: str) -> str | None:
        try:
            from app.services.minio_service import upload_file_to_minio
            return upload_file_to_minio(object_name, data, content_type)
        except Exception as e:
            logger.warning("MinIO upload failed for %s: %s", object_name, e)
            return None

    def get(self, object_name: str) -> bytes | None:
        try:
            from app.config import settings
            from app.services.minio_service import get_minio_client
            resp = get_minio_client().get_object(settings.minio_bucket, object_name)
            try:
                return resp.read()
            finally:
                resp.close()
                resp.release_conn()
        except Exception as e:
            logger.warning("MinIO download failed for %s: %s", object_name, e)
            return None

    def delete_prefix(self, prefix: str) -> None:
        try:
            from app.config import settings
            from app.services.minio_service import get_minio_client
            client = get_minio_client()
            for obj in client.list_objects(settings.minio_bucket, prefix=prefix, recursive=True):
                client.remove_object(settings.minio_bucket, obj.object_name)
        except Exception as e:
            logger.warning("MinIO cleanup failed for %s: %s", prefix, e)


def artifact_prefix(session_id: str) -> str:
    return f"code-improvement/{session_id}/"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _num(v):
    return None if v is None else round(float(v), 3)


class DBStudioStore:
    def __init__(self, session_id: str, session_factory=SessionLocal, artifacts=None, language: str = "python"):
        self.session_id = session_id
        self.session_factory = session_factory
        self.artifacts = artifacts if artifacts is not None else MinioArtifacts()
        self.language = language
        self.failures: list[str] = []

    # ── plumbing ─────────────────────────────────────────────────────────────
    def _run(self, fn, what: str, retries: int = 3):
        for attempt in range(retries):
            db = self.session_factory()
            try:
                result = fn(db)
                db.commit()
                return result
            except OperationalError as e:
                db.rollback()
                if attempt == retries - 1:
                    self._fail(what, e)
                    return None
                time.sleep(1 + attempt)
            except Exception as e:
                db.rollback()
                self._fail(what, e)
                return None
            finally:
                db.close()

    def _fail(self, what: str, e: Exception):
        msg = f"persist {what} failed: {type(e).__name__}: {e}"
        logger.error(msg)
        self.failures.append(msg)

    # ── session ──────────────────────────────────────────────────────────────
    def update_session(self, **fields) -> None:
        fields["updated_at"] = _now()

        def fn(db):
            db.query(CodeImprovementSession).filter(CodeImprovementSession.id == self.session_id).update(fields)
        self._run(fn, "session")

    # ── iterations ───────────────────────────────────────────────────────────
    def start_iteration(self, iteration_number: int, input_version: int, input_source: str,
                        carried_in_errors: list) -> str | None:
        def fn(db):
            row = CodeImprovementIteration(
                session_id=self.session_id, iteration_number=iteration_number, input_version=input_version,
                input_source=input_source, status="running", carried_in_errors=carried_in_errors,
            )
            db.add(row)
            db.flush()
            return row.id
        return self._run(fn, f"iteration {iteration_number} start")

    def complete_iteration(self, iteration_id: str | None, **fields) -> None:
        if not iteration_id:
            return

        def fn(db):
            db.query(CodeImprovementIteration).filter(CodeImprovementIteration.id == iteration_id).update(fields)
        self._run(fn, "iteration completion")
        self.update_session()

    def record_attempt(self, iteration_id: str | None, attempt: dict, is_baseline: bool = False) -> None:
        rt = attempt.get("runtime") or {}

        def fn(db):
            db.add(CodeExecutionAttempt(
                session_id=self.session_id, iteration_id=iteration_id, is_baseline=is_baseline,
                attempt_number=attempt["attempt_number"], source=attempt.get("source") or "",
                execution_status=attempt["status"], stdout=rt.get("stdout") or None, stderr=rt.get("stderr") or None,
                exit_code=rt.get("exit_code"), error_type=attempt.get("error_category"),
                error_message=attempt.get("error_message"), repairable=bool(attempt.get("repairable")),
                validation_results=attempt.get("checks") or {}, environment_details=attempt.get("environment") or {},
                repair_diagnosis=attempt.get("repair_diagnosis"), duration_seconds=_num(attempt.get("duration_seconds")),
                peak_memory_mb=_num(rt.get("peak_memory_mb")),
            ))
        self._run(fn, "execution attempt")

    def add_change_records(self, iteration_id: str | None, iteration_number: int, records: list[dict],
                           filename: str) -> None:
        if not iteration_id or not records:
            return

        def fn(db):
            for r in records:
                db.add(CodeChangeRecord(
                    session_id=self.session_id, iteration_id=iteration_id, iteration_number=iteration_number,
                    origin=r["origin"], change_type=r["change_type"][:50], file_reference=filename,
                    line_reference=(r.get("line_reference") or None) and str(r["line_reference"])[:100],
                    old_code=r.get("old_code"), new_code=r.get("new_code"), explanation=r.get("explanation"),
                    rationale=r.get("rationale"),
                ))
        self._run(fn, "change records")

    # ── artifacts ────────────────────────────────────────────────────────────
    def save_version_file(self, version: int, source: str, filename: str) -> str | None:
        return self.artifacts.put(f"{artifact_prefix(self.session_id)}versions/v{version}_{filename}",
                                  source.encode("utf-8"), _CONTENT_TYPES.get(self.language, "text/plain"))

    def save_report(self, **fields) -> None:
        def fn(db):
            row = db.query(CodeImprovementReport).filter(CodeImprovementReport.session_id == self.session_id).first()
            if row is None:
                row = CodeImprovementReport(session_id=self.session_id)
                db.add(row)
            for k, v in fields.items():
                setattr(row, k, v)
            row.updated_at = _now()
        self._run(fn, "report")

    def save_report_pdf(self, pdf_bytes: bytes, filename: str) -> str | None:
        stem = filename.rsplit(".", 1)[0]
        path = self.artifacts.put(f"{artifact_prefix(self.session_id)}report/{stem}_improvement_report.pdf",
                                  pdf_bytes, "application/pdf")
        if path:
            self.save_report(report_location=path)
        return path
