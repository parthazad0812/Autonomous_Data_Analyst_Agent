"""Pydantic schemas for the Code Improvement Studio API."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class CodeSessionOut(BaseModel):
    id: str
    title: str | None
    original_filename: str
    programming_language: str
    file_size_bytes: int
    line_count: int
    task_prompt: str
    technical_methodology: str | None
    analytical_methodology: str | None
    status: str
    stage: str | None
    current_iteration: int
    final_status: str | None
    error_message: str | None
    upload_warnings: list[str] | None
    total_llm_calls: int
    created_at: datetime
    updated_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None

    model_config = {"from_attributes": True}


class CodeSessionListOut(BaseModel):
    sessions: list[CodeSessionOut]
    total: int


class CodeUploadResponse(CodeSessionOut):
    message: str = "Source file uploaded and validated."


class IterationSummary(BaseModel):
    iteration_number: int
    status: str
    validation_status: str | None
    attempts: int
    lines_added: int | None = None
    lines_removed: int | None = None
    unresolved_errors: int = 0


class CodeSessionDetail(CodeSessionOut):
    environment: dict | None
    capabilities: list | None
    original_assessment: dict | None
    baseline_validation: dict | None
    comparative_metrics: dict | None
    iterations: list[IterationSummary]
    report_status: str | None
    has_pdf: bool


class AttemptOut(BaseModel):
    id: str
    attempt_number: int
    is_baseline: bool
    source: str
    execution_status: str
    stdout: str | None
    stderr: str | None
    exit_code: int | None
    error_type: str | None
    error_message: str | None
    repairable: bool
    validation_results: dict | None
    environment_details: dict | None
    repair_diagnosis: str | None
    duration_seconds: float | None
    peak_memory_mb: float | None
    created_at: datetime

    model_config = {"from_attributes": True}


class IterationOut(BaseModel):
    id: str
    iteration_number: int
    input_version: int
    status: str
    validation_status: str | None
    change_summary: str | None
    improvement_rationale: str | None
    no_change_reason: str | None
    methodology_adherence: list | None
    methodology_conflicts: list | None
    carried_in_errors: list | None
    unresolved_errors: list | None
    resolved_errors: list | None
    diff_stats: dict | None = None
    metrics: dict | None
    llm_error: str | None
    started_at: datetime
    completed_at: datetime | None
    attempts: list[AttemptOut] = []


class IterationsOut(BaseModel):
    baseline: AttemptOut | None
    iterations: list[IterationOut]


class VersionOut(BaseModel):
    version: int
    key: str
    label: str
    source: str
    validation_status: str | None


class ChangeRecordOut(BaseModel):
    id: str
    iteration_number: int
    origin: str
    change_type: str
    file_reference: str | None
    line_reference: str | None
    old_code: str | None
    new_code: str | None
    explanation: str | None
    rationale: str | None

    model_config = {"from_attributes": True}


class HistoryOut(BaseModel):
    changes: list[ChangeRecordOut]
    diffs: list[dict[str, Any]]   # per-iteration diffs plus original → final


class ReportOut(BaseModel):
    session_id: str
    status: str
    report_markdown: str | None
    report_content: dict | None
    recommendations: list | None
    error_message: str | None
    has_pdf: bool
    updated_at: datetime | None


class StartResponse(BaseModel):
    session_id: str
    status: str
    message: str
