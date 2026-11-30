"""
Code Improvement Studio models — independent of the analysis pipeline tables.

A session holds one uploaded source file and the user's task/methodology.
Each of the three improvement iterations, every sandbox execution attempt
(including the baseline run of the original), every change record and the
final report are persisted as separate rows as soon as they are produced.
"""

import uuid
from datetime import datetime
from sqlalchemy import String, Integer, BigInteger, Text, DateTime, ForeignKey, Numeric, JSON, Boolean, func
from sqlalchemy.orm import Mapped, mapped_column
from app.db.database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


class CodeImprovementSession(Base):
    __tablename__ = "code_improvement_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)

    original_filename: Mapped[str] = mapped_column(String(500), nullable=False)
    programming_language: Mapped[str] = mapped_column(String(50), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    original_source: Mapped[str] = mapped_column(Text, nullable=False)  # immutable reference copy
    original_file_location: Mapped[str | None] = mapped_column(String(500), nullable=True)  # MinIO path

    task_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    technical_methodology: Mapped[str | None] = mapped_column(Text, nullable=True)
    analytical_methodology: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(50), default="pending")
    # pending | running | completed | failed | interrupted
    stage: Mapped[str | None] = mapped_column(String(100), nullable=True)
    current_iteration: Mapped[int] = mapped_column(Integer, default=0)
    final_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # validated | partially_validated | failed_validation | execution_unavailable
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    upload_warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    environment: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    capabilities: Mapped[list | None] = mapped_column(JSON, nullable=True)
    original_assessment: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    baseline_validation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    comparative_metrics: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    total_llm_calls: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<CodeImprovementSession id={self.id} status={self.status}>"


class CodeImprovementIteration(Base):
    __tablename__ = "code_improvement_iterations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("code_improvement_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    iteration_number: Mapped[int] = mapped_column(Integer, nullable=False)  # 1..3
    input_version: Mapped[int] = mapped_column(Integer, nullable=False)     # 0 = original
    input_source: Mapped[str] = mapped_column(Text, nullable=False)
    generated_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    generated_file_location: Mapped[str | None] = mapped_column(String(500), nullable=True)

    status: Mapped[str] = mapped_column(String(50), default="running")
    # running | completed | failed
    validation_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # passed | failed | environment_blocked | unvalidated
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    improvement_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    no_change_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    methodology_adherence: Mapped[list | None] = mapped_column(JSON, nullable=True)
    methodology_conflicts: Mapped[list | None] = mapped_column(JSON, nullable=True)
    carried_in_errors: Mapped[list | None] = mapped_column(JSON, nullable=True)
    unresolved_errors: Mapped[list | None] = mapped_column(JSON, nullable=True)
    resolved_errors: Mapped[list | None] = mapped_column(JSON, nullable=True)
    diff: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    metrics: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    llm_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CodeExecutionAttempt(Base):
    __tablename__ = "code_execution_attempts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("code_improvement_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    iteration_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("code_improvement_iterations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    execution_status: Mapped[str] = mapped_column(String(50), nullable=False)
    # passed | failed | environment_blocked | unvalidated
    stdout: Mapped[str | None] = mapped_column(Text, nullable=True)
    stderr: Mapped[str | None] = mapped_column(Text, nullable=True)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    repairable: Mapped[bool] = mapped_column(Boolean, default=False)
    validation_results: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    environment_details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    repair_diagnosis: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Numeric(10, 3), nullable=True)
    peak_memory_mb: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CodeChangeRecord(Base):
    __tablename__ = "code_change_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("code_improvement_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    iteration_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("code_improvement_iterations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    iteration_number: Mapped[int] = mapped_column(Integer, nullable=False)
    origin: Mapped[str] = mapped_column(String(30), nullable=False)  # diff_measured | llm_described
    change_type: Mapped[str] = mapped_column(String(50), nullable=False)
    # diff_measured: added | removed | modified
    # llm_described: refactor | bug_fix | performance | readability | type_safety | error_handling |
    #                security | error_fix | methodology_change | methodology_deviation | other
    file_reference: Mapped[str | None] = mapped_column(String(500), nullable=True)
    line_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    old_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CodeImprovementReport(Base):
    __tablename__ = "code_improvement_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("code_improvement_sessions.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True
    )
    status: Mapped[str] = mapped_column(String(50), default="pending")  # completed | failed
    report_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    report_content: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # structured document
    report_location: Mapped[str | None] = mapped_column(String(500), nullable=True)  # MinIO PDF path
    recommendations: Mapped[list | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
