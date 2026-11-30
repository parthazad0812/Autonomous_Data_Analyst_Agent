"""
Runtime dependencies of a Code Improvement Studio run, injected into the graph nodes.

Injecting the LLM factory, sandbox, persistence store and event emitter keeps the
workflow testable (scripted LLM / sandbox doubles) and independent of the analysis
pipeline's globals.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from app.agents.code_improvement.llm_io import LLMUnavailable, invoke

logger = logging.getLogger(__name__)


class StudioStore(Protocol):
    """Persistence used by the workflow. Implementations must never raise."""

    def update_session(self, **fields) -> None: ...
    def start_iteration(self, iteration_number: int, input_version: int, input_source: str,
                        carried_in_errors: list) -> str | None: ...
    def complete_iteration(self, iteration_id: str | None, **fields) -> None: ...
    def record_attempt(self, iteration_id: str | None, attempt: dict, is_baseline: bool = False) -> None: ...
    def add_change_records(self, iteration_id: str | None, iteration_number: int, records: list[dict],
                           filename: str) -> None: ...
    def save_version_file(self, version: int, source: str, filename: str) -> str | None: ...
    def save_report(self, **fields) -> None: ...
    def save_report_pdf(self, pdf_bytes: bytes, filename: str) -> str | None: ...


class NullStore:
    """Store that persists nothing (used when a caller only needs the in-memory result)."""

    def update_session(self, **fields): pass
    def start_iteration(self, *a, **k): return None
    def complete_iteration(self, *a, **k): pass
    def record_attempt(self, *a, **k): pass
    def add_change_records(self, *a, **k): pass
    def save_version_file(self, *a, **k): return None
    def save_report(self, **fields): pass
    def save_report_pdf(self, *a, **k): return None


@dataclass
class StudioContext:
    llm_factory: Callable[[bool], Any]
    sandbox: Any
    store: Any = field(default_factory=NullStore)
    emitter: Callable[[dict], None] | None = None
    runtime_timeout: int = 60
    pdf_builder: Callable[[dict], bytes] | None = None
    llm_timeout: float | None = None
    llm_calls: int = 0

    def llm_text(self, system: str, user: str, light: bool = False) -> str:
        try:
            llm = self.llm_factory(light)
        except Exception as e:  # e.g. no API keys configured
            raise LLMUnavailable(str(e)) from e
        self.llm_calls += 1
        self.store.update_session(total_llm_calls=self.llm_calls)
        text = invoke(llm, system, user, timeout=self.llm_timeout)
        if not text:
            logger.warning("LLM returned an empty response (call #%d)", self.llm_calls)
        return text

    def emit(self, event: str, message: str, status: str = "running", iteration: int | None = None,
             attempt: int | None = None, data: dict | None = None) -> None:
        if not self.emitter:
            return
        try:
            self.emitter({
                "type": "code_improvement",
                "event": event,
                "status": status,
                "message": message,
                "iteration": iteration,
                "attempt": attempt,
                "data": data or {},
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
        except Exception as e:  # live events are best effort; the DB is the source of truth
            logger.debug("event emit failed: %s", e)
