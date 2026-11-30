from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.directives.parser import MAX_FIELD_CHARS


class DirectiveOut(BaseModel):
    id: str
    agent: str
    method: str | None
    method_label: str
    columns: list[str] = []
    group_by: str | None = None
    target: str | None = None
    datetime_column: str | None = None
    parameters: dict[str, Any] = {}
    source_text: str = ""
    source_field: str = "query"
    validation: str                      # accepted | adjusted | rejected | best_effort
    notes: list[str] = []
    reason: str | None = None            # why it was rejected
    outcome: str = "pending"             # pending | fulfilled | partially_fulfilled | unverified | not_performed | failed | rejected
    outcome_reason: str | None = None
    finding_ids: list[str] = []
    checks: dict[str, Any] = {}
    repair_attempted: bool = False


class DirectivesDocOut(BaseModel):
    input: dict[str, str] = {}
    scope: str = "augment"
    interpreter: str | None = None       # llm | rules
    interpreted_at: str | None = None
    warnings: list[str] = []
    directives: list[DirectiveOut] = []
    summary: dict[str, int] | None = None
    editable: bool = False


class DirectivesIn(BaseModel):
    query: str | None = Field(default=None, max_length=MAX_FIELD_CHARS,
                              description="Free-text goal; omit to keep the session's current one")
    eda_methods: str = Field(default="", max_length=MAX_FIELD_CHARS)
    stat_tests: str = Field(default="", max_length=MAX_FIELD_CHARS)
    charts: str = Field(default="", max_length=MAX_FIELD_CHARS)
    scope: Literal["augment", "only"] = "augment"
