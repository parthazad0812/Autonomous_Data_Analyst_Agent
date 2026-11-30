"""
CodeImprovementState — the state passed between Code Improvement Studio graph nodes.
Completely separate from AnalysisState; the analysis pipeline never sees it.
"""

from typing import TypedDict


class CheckResult(TypedDict, total=False):
    status: str          # passed | failed | skipped | unavailable
    summary: str
    error_count: int | None
    details: dict


class AttemptRecord(TypedDict, total=False):
    attempt_number: int
    source: str
    status: str          # passed | failed | environment_blocked | unvalidated
    error_category: str | None
    error_message: str | None
    repairable: bool
    checks: dict[str, CheckResult]
    runtime: dict
    environment: dict
    metrics: dict
    repair_diagnosis: str | None
    duration_seconds: float


class ChangeRecord(TypedDict, total=False):
    iteration: int
    origin: str          # diff_measured | llm_described
    change_type: str
    line_reference: str | None
    old_code: str | None
    new_code: str | None
    explanation: str
    rationale: str | None


class IterationRecord(TypedDict, total=False):
    iteration: int
    db_id: str
    input_version: int
    input_source: str
    output_source: str
    status: str              # completed | failed
    validation_status: str   # passed | failed | environment_blocked | unvalidated
    attempts: list[AttemptRecord]
    summary: str
    rationale: str
    no_change_reason: str | None
    methodology_adherence: list[dict]
    conflicts: list[dict]
    remaining_limitations: list[str]
    carried_in_errors: list[dict]
    unresolved_errors: list[dict]
    resolved_errors: list[dict]
    diff: dict
    metrics: dict
    llm_error: str | None


class VersionRecord(TypedDict, total=False):
    version: int             # 0 = original, 1..3 = iterations
    label: str
    source: str
    validation: dict         # final validation of this version


class CodeImprovementState(TypedDict, total=False):
    # ── Identity & inputs (immutable) ─────────────────────────────────────────
    session_id: str
    filename: str
    language: str
    module_type: str
    original_source: str
    task_prompt: str
    technical_methodology: str
    analytical_methodology: str

    # ── Preparation ──────────────────────────────────────────────────────────
    environment: dict
    capabilities: list[dict]
    domain: str
    domain_label: str
    original_assessment: dict
    baseline: dict               # validation of the original (not counted as an attempt)

    # ── Iterations ───────────────────────────────────────────────────────────
    current_iteration: int
    versions: list[VersionRecord]
    iterations: list[IterationRecord]
    change_history: list[ChangeRecord]
    unresolved_errors: list[dict]

    # ── Results ──────────────────────────────────────────────────────────────
    comparative_metrics: dict
    final_narrative: dict
    recommendations: list[dict]
    report: dict
    final_status: str
    status: str                  # running | completed | failed
    errors: list[str]
    llm_calls: int
