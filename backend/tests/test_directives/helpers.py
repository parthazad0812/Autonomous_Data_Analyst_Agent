"""Shared fixtures for user-directed analysis tests."""

from types import SimpleNamespace

SCHEMA = [
    {"name": "salary", "col_type": "numeric", "unique_count": 90, "null_count": 0},
    {"name": "department", "col_type": "text", "unique_count": 5, "null_count": 0},
    {"name": "gender", "col_type": "text", "unique_count": 2, "null_count": 0},
    {"name": "age", "col_type": "numeric", "unique_count": 40, "null_count": 0},
    {"name": "hire_date", "col_type": "text", "unique_count": 80, "null_count": 0},
    {"name": "n_projects", "col_type": "numeric", "unique_count": 8, "null_count": 0},
    {"name": "churned", "col_type": "boolean", "unique_count": 2, "null_count": 0},
]

PROFILE = {
    "rows": 100, "columns": len(SCHEMA),
    "column_names": [c["name"] for c in SCHEMA],
    "numeric_cols": ["salary", "age", "n_projects"],
    "text_cols": ["department", "gender", "hire_date"],
    "datetime_cols": [],
    "has_nulls": False,
    "columns_meta": [dict(c, dtype="object") for c in SCHEMA],
}


class ScriptedLLM:
    """Returns queued responses in order and records every call."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[tuple[list, dict]] = []

    def invoke(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        r = self.responses.pop(0) if self.responses else ""
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(content=r)


def directive(id_, agent, method, columns=(), group_by=None, parameters=None, validation="accepted", **extra):
    d = {
        "id": id_, "agent": agent, "method": method, "method_label": method or "Custom request",
        "columns": list(columns), "group_by": group_by, "target": None, "datetime_column": None,
        "parameters": parameters or {}, "source_text": f"{method} request", "source_field": "query",
        "validation": validation, "notes": [], "reason": None, "outcome": "pending",
        "outcome_reason": None, "finding_ids": [], "checks": {}, "repair_attempted": False,
    }
    d.update(extra)
    return d


def finding(fid, agent, ftype="hypothesis", evidence=None, viz=""):
    return {"finding_id": fid, "agent_name": agent, "finding_type": ftype, "title": f"Finding {fid}",
            "description": "desc", "evidence": evidence or {}, "confidence": "high", "hypothesis": "",
            "visualization_path": viz}
