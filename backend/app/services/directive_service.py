"""
Directive service — interprets a session's method requests and shapes the stored document for the API.
"""

from __future__ import annotations

import os

from app.agents.directives.parser import interpret
from app.agents.directives.validation import compact_schema
from app.agents.llm_client import get_llm
from app.agents.tools.data_tools import cleanup_temp_files, download_dataset_to_temp
from app.models.session import AnalysisSession
from app.services.upload_service import load_dataframe, profile_dataframe

EDITABLE_STATUSES = ("pending", "failed")


def _light_llm():
    return get_llm(light=True)


def interpret_requests(inputs: dict[str, str], profile: dict, scope: str = "augment") -> dict | None:
    """Interpret upload-time requests against the dataset profile. Never raises."""
    return interpret(inputs, compact_schema(profile), scope, llm_factory=_light_llm)


def schema_for_session(session: AnalysisSession) -> list[dict]:
    """Column schema stored with the directives, or re-profiled from the stored dataset."""
    doc = session.analysis_directives or {}
    if doc.get("schema"):
        return doc["schema"]
    if not session.dataset_path:
        return []
    local = download_dataset_to_temp(session.dataset_path)
    try:
        with open(local, "rb") as fh:
            df = load_dataframe(fh.read(), session.dataset_filename or os.path.basename(local))
        return compact_schema(profile_dataframe(df))
    finally:
        cleanup_temp_files(local)


def reinterpret(session: AnalysisSession, inputs: dict[str, str], scope: str) -> dict | None:
    return interpret(inputs, schema_for_session(session), scope, llm_factory=_light_llm)


def document_view(session: AnalysisSession) -> dict:
    """API view of a session's directives (the stored column schema is internal)."""
    doc = session.analysis_directives or {}
    return {
        "input": doc.get("input") or {},
        "scope": doc.get("scope") or "augment",
        "interpreter": doc.get("interpreter"),
        "interpreted_at": doc.get("interpreted_at"),
        "warnings": doc.get("warnings") or [],
        "directives": doc.get("directives") or [],
        "summary": doc.get("summary"),
        "editable": session.status in EDITABLE_STATUSES,
    }
