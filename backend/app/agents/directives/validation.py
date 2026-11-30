"""
Data-aware validation of interpreted directives — deterministic, no LLM.

Resolves column names against the real dataset, checks column types, group and level
counts, and parameter types/ranges. Each directive ends up accepted, adjusted (with notes),
rejected (with a reason and, where possible, a suggested alternative) or best_effort.
"""

from __future__ import annotations

import difflib
import re
from typing import Any

from app.agents.directives.catalog import (
    AGENTS, BY_KEY, MODEL_TRAINING_REASON, Method, Param, resolve_method,
)

MAX_DIRECTIVES = 15
CATEGORICAL_MAX_LEVELS = 20      # a numeric column with at most this many values can act as a category
_DATE_NAME = re.compile(r"(date|time|month|year|day|week|period|timestamp|quarter)", re.I)
FIELD_AGENTS = {"eda_methods": "eda", "stat_tests": "statistician", "charts": "visualizer"}


def compact_schema(profile: dict) -> list[dict]:
    """The column facts validation needs, small enough to store with the session."""
    return [
        {
            "name": str(c.get("name")),
            "col_type": c.get("col_type", "text"),
            "unique_count": int(c.get("unique_count") or 0),
            "null_count": int(c.get("null_count") or 0),
        }
        for c in profile.get("columns_meta", [])
    ]


# ── Columns ───────────────────────────────────────────────────────────────────

def _key(name: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(name).lower())


def resolve_column(name: Any, schema: list[dict]) -> tuple[dict | None, str | None]:
    """Return (column, note). Exact match → no note; normalised/close match → note; none → (None, None)."""
    if name is None:
        return None, None
    raw = str(name).strip()
    for c in schema:
        if c["name"] == raw:
            return c, None
    by_key = {_key(c["name"]): c for c in schema}
    if _key(raw) in by_key:
        c = by_key[_key(raw)]
        return c, f"'{raw}' matched to column '{c['name']}'"
    close = difflib.get_close_matches(_key(raw), list(by_key), n=1, cutoff=0.85)
    if close:
        c = by_key[close[0]]
        return c, f"'{raw}' assumed to mean column '{c['name']}'"
    return None, None


def is_numeric(c: dict) -> bool:
    return c["col_type"] == "numeric"


def is_categorical(c: dict) -> bool:
    if c["col_type"] in ("text", "boolean"):
        return True
    return c["col_type"] == "numeric" and 0 < c["unique_count"] <= CATEGORICAL_MAX_LEVELS


def is_datetime(c: dict) -> bool:
    return c["col_type"] == "datetime" or (c["col_type"] == "text" and bool(_DATE_NAME.search(c["name"])))


def _kind_ok(c: dict, kind: str) -> bool:
    if kind == "numeric":
        return is_numeric(c)
    if kind == "categorical":
        return is_categorical(c)
    return True


def _type_word(c: dict) -> str:
    return {"numeric": "numeric", "text": "text", "boolean": "boolean", "datetime": "date/time"}.get(
        c["col_type"], c["col_type"])


def _available(schema: list[dict]) -> str:
    names = [c["name"] for c in schema]
    return ", ".join(names[:15]) + (f" (+{len(names) - 15} more)" if len(names) > 15 else "")


def _levels_text(lo: int, hi: int | None) -> str:
    if hi is None:
        return f"at least {lo}"
    return f"exactly {lo}" if lo == hi else f"{lo}–{hi}"


# ── Parameters ────────────────────────────────────────────────────────────────

_TRUE = {"true", "yes", "y", "1", "on"}
_FALSE = {"false", "no", "n", "0", "off"}
_CHOICE_SYNONYMS = {
    "two sided": "two-sided", "two tailed": "two-sided", "twosided": "two-sided", "both": "two-sided",
    "one sided greater": "greater", "upper": "greater", "one sided less": "less", "lower": "less",
    "h": "horizontal", "horiz": "horizontal", "v": "vertical", "vert": "vertical",
    "average": "mean", "avg": "mean", "total": "sum",
}


def _find_param(method: Method, name: str) -> Param | None:
    n = _key(name)
    for p in method.params:
        if _key(p.name) == n or any(_key(a) == n for a in p.aliases):
            return p
    return None


def _to_number(value: Any) -> tuple[float | None, bool]:
    """(number, was_percent)"""
    if isinstance(value, bool):
        return None, False
    if isinstance(value, (int, float)):
        return float(value), False
    s = str(value).strip().lower().replace(",", "")
    pct = s.endswith("%")
    try:
        return float(s.rstrip("%").strip()), pct
    except ValueError:
        return None, False


def coerce_param(method: Method, raw_name: str, value: Any) -> tuple[str | None, Any, str | None, str | None]:
    """Return (canonical_name, value, note, error)."""
    p = _find_param(method, raw_name)
    if p is None:
        supported = ", ".join(x.name for x in method.params) or "none"
        return None, None, f"ignored parameter '{raw_name}' (not supported by {method.label}; supported: {supported})", None
    if p.kind in ("float", "int"):
        num, pct = _to_number(value)
        if num is None:
            return p.name, None, None, f"{p.name} must be a number (got '{value}')"
        note = None
        if p.name == "alpha":
            if _key(raw_name) == "confidence":  # "95% confidence" → alpha 0.05
                num = 1 - (num / 100 if pct or num > 1 else num)
                note = f"confidence {value} converted to alpha={round(num, 6)}"
            elif pct or num > p.max:  # "1%" or "5" → fraction
                num = num / 100
                note = f"alpha {value} read as {round(num, 6)}"
        elif pct:
            num = num / 100
        if p.kind == "int":
            if num != int(num):
                return p.name, None, None, f"{p.name} must be a whole number (got '{value}')"
            num = int(num)
        else:
            num = round(num, 10)
        if (p.min is not None and num < p.min) or (p.max is not None and num > p.max):
            return p.name, None, None, f"{p.name}={value} is outside the allowed range {p.min:g}–{p.max:g}"
        return p.name, num, note, None
    if p.kind == "bool":
        if isinstance(value, bool):
            return p.name, value, None, None
        s = str(value).strip().lower()
        if s in _TRUE:
            return p.name, True, None, None
        if s in _FALSE:
            return p.name, False, None, None
        return p.name, None, None, f"{p.name} must be true or false (got '{value}')"
    s = re.sub(r"[\s_\-]+", " ", str(value).strip().lower())
    s = _CHOICE_SYNONYMS.get(s, s)
    for choice in p.choices:
        if s == choice or s.replace(" ", "-") == choice:
            return p.name, choice, None, None
    return p.name, None, None, f"{p.name} must be one of: {', '.join(p.choices)} (got '{value}')"


# ── Directive validation ──────────────────────────────────────────────────────

def _as_list(v: Any) -> list[str]:
    if v is None or v == "":
        return []
    if isinstance(v, str):
        return [v]
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v if x is not None and str(x).strip()]
    return [str(v)]


def _blank(raw: dict, field_agent: str | None) -> dict:
    agent = raw.get("agent") if raw.get("agent") in AGENTS else (field_agent or "eda")
    return {
        "id": "",
        "agent": agent,
        "method": None,
        "method_label": "Custom request",
        "columns": [],
        "group_by": None,
        "target": None,
        "datetime_column": None,
        "parameters": {},
        "source_text": str(raw.get("source_text") or "").strip()[:500],
        "source_field": raw.get("source_field") if raw.get("source_field") in ("query", *FIELD_AGENTS) else "query",
        "validation": "accepted",
        "notes": [],
        "reason": None,
        "outcome": "pending",
        "outcome_reason": None,
        "finding_ids": [],
        "checks": {},
        "repair_attempted": False,
    }


def _reject(d: dict, reason: str, raw: dict | None = None) -> dict:
    if raw is not None and not d["columns"]:  # keep what was asked for, so the rejection reads in context
        d["columns"] = _as_list(raw.get("columns"))[:10]
        d["group_by"] = (_as_list(raw.get("group_by")) or [None])[0]
        d["target"] = (_as_list(raw.get("target")) or [None])[0]
    d["validation"] = "rejected"
    d["reason"] = reason
    d["outcome"] = "rejected"
    d["outcome_reason"] = reason
    return d


def _group_example(method: Method, schema: list[dict]) -> str:
    """An example request built from the real columns, e.g. ' (e.g. "Mann-Whitney U test of salary by gender")'."""
    lo, hi = method.needs.group_levels
    value = next((c["name"] for c in schema if is_numeric(c) and not is_categorical(c)), None) \
        or next((c["name"] for c in schema if is_numeric(c)), None)
    groups = [c for c in schema if is_categorical(c) and c["name"] != value]
    fitting = [c for c in groups if c["unique_count"] >= lo and (hi is None or c["unique_count"] <= hi)]
    group = (fitting or groups or [None])[0]
    if not value or not group:
        return ""
    return f' (e.g. "{method.label} of {value} by {group["name"]}")'


def _suggest(method: Method) -> str:
    alt = BY_KEY.get(method.alternative or "")
    return f" Use {alt.label} instead." if alt else ""


def validate_one(raw: dict, schema: list[dict], field_agent: str | None = None) -> dict:
    d = _blank(raw, field_agent)

    def reject(reason: str) -> dict:
        return _reject(d, reason, raw)

    if raw.get("model_training"):
        d["method_label"] = "Model training"
        return _reject(d, MODEL_TRAINING_REASON)  # columns of a model request add nothing here

    method = resolve_method(raw.get("method"))
    if method:
        d["method"], d["method_label"], d["agent"] = method.key, method.label, method.agent

    # resolve every column reference against the real dataset
    resolved: dict[str, Any] = {}
    for role in ("columns", "group_by", "target", "datetime_column"):
        cols: list[dict] = []
        for name in _as_list(raw.get(role)):
            c, note = resolve_column(name, schema)
            if c is None:
                return reject(f"Column '{name}' was not found in the dataset. Available columns: {_available(schema)}.")
            if note:
                d["notes"].append(note)
            if c not in cols:
                cols.append(c)
        resolved[role] = cols if role == "columns" else (cols[0] if cols else None)

    columns: list[dict] = resolved["columns"]
    group: dict | None = resolved["group_by"]
    target: dict | None = resolved["target"]
    dt: dict | None = resolved["datetime_column"]

    if method is None:  # not in the catalog: passed to the agent as a best-effort request
        if not d["source_text"]:
            return reject("The request could not be interpreted.")
        d["validation"] = "best_effort"
        d["columns"] = [c["name"] for c in columns]
        d["group_by"] = group["name"] if group else None
        d["target"] = target["name"] if target else None
        d["parameters"] = {str(k)[:40]: v for k, v in dict(raw.get("parameters") or {}).items()
                           if isinstance(v, (int, float, str, bool))}
        return d

    needs = method.needs
    for c in [x for x in (group, target, dt) if x]:
        if c in columns:
            columns.remove(c)

    # target: take it from the columns when the request did not name one
    if needs.target != "none" and target is None and columns:
        target = columns.pop(0)
        d["notes"].append(f"'{target['name']}' used as the dependent (target) variable")
    if needs.target == "none" and target is not None:
        columns.insert(0, target)
        target = None

    # grouping column
    if needs.group == "none" and group is not None:
        # e.g. "correlation between a and b": the parser's group is just another column here
        if _kind_ok(group, needs.kind) and (needs.max_columns is None or len(columns) < needs.max_columns):
            columns.append(group)
            group = None
        else:
            return reject(f"{method.label} does not use a grouping column, but '{group['name']}' was given as one.")
    if needs.group != "none" and group is None:
        limit = needs.max_columns if needs.max_columns is not None else 10**6
        if needs.group == "required" or len(columns) > limit:
            n_numeric = sum(is_numeric(c) for c in columns)

            def eligible(c: dict) -> bool:  # never take a numeric column the method still needs
                return is_categorical(c) and not (needs.kind == "numeric" and is_numeric(c) and n_numeric <= needs.min_columns)

            candidates = ([c for c in reversed(columns) if eligible(c) and not is_numeric(c)]
                          + [c for c in reversed(columns) if eligible(c) and is_numeric(c)])
            if candidates:
                group = candidates[0]
                columns.remove(group)
                d["notes"].append(f"'{group['name']}' used as the grouping column")
    if needs.group == "required" and group is None:
        return reject(f"{method.label} needs a value column and a grouping column{_group_example(method, schema)}.")

    # date/time column
    if needs.datetime and dt is None:
        candidates = [c for c in schema if is_datetime(c)]
        if not candidates:
            return reject(f"{method.label} needs a date/time column, and none was found in the dataset.")
        dt = candidates[0]
        d["notes"].append(f"'{dt['name']}' used as the date/time column")
    if dt is not None and not is_datetime(dt):
        return reject(f"'{dt['name']}' is {_type_word(dt)}, not a date/time column.")

    # column counts and kinds
    n = len(columns)
    if n < needs.min_columns:
        want = needs.min_columns
        kind = "" if needs.kind == "any" else f"{needs.kind} "
        plural = "s" if want > 1 else ""
        return reject(f"{method.label} needs {want} {kind}column{plural}"
                          f"{'' if n == 0 else f' (got {n})'}. Name the column{plural} to use.")
    if needs.max_columns is not None and n > needs.max_columns:
        return reject(f"{method.label} takes at most {needs.max_columns} column{'s' if needs.max_columns > 1 else ''} "
                          f"(got {n}: {', '.join(c['name'] for c in columns)}).")
    for c in columns:
        if not _kind_ok(c, needs.kind):
            return reject(f"{method.label} needs {needs.kind} columns, but '{c['name']}' is {_type_word(c)}.")
        if needs.column_levels and is_categorical(c):
            lo, hi = needs.column_levels
            if c["unique_count"] < lo or (hi is not None and c["unique_count"] > hi):
                return reject(f"{method.label} needs columns with {_levels_text(lo, hi)} categories, "
                                  f"but '{c['name']}' has {c['unique_count']}.{_suggest(method)}")

    if group is not None:
        lo, hi = needs.group_levels
        levels = group["unique_count"]
        if not is_categorical(group):
            return reject(f"'{group['name']}' has {levels} distinct values, too many to use as groups.")
        if levels < lo or (hi is not None and levels > hi):
            return reject(f"{method.label} compares {_levels_text(lo, hi)} groups, "
                              f"but '{group['name']}' has {levels}.{_suggest(method)}")

    if target is not None:
        if needs.target == "numeric" and not is_numeric(target):
            return reject(f"{method.label} needs a numeric target, but '{target['name']}' is {_type_word(target)}.")
        if needs.target == "binary" and target["unique_count"] != 2:
            alt = " Use Linear regression (OLS) for a numeric target." if is_numeric(target) else ""
            return reject(f"{method.label} needs a target with exactly 2 values, "
                              f"but '{target['name']}' has {target['unique_count']}.{alt}")
    elif needs.target != "none":
        return reject(f"{method.label} needs a target (dependent) variable and at least one predictor.")

    # parameters
    for name, value in dict(raw.get("parameters") or {}).items():
        canonical, val, note, error = coerce_param(method, str(name), value)
        if error:
            return reject(f"{method.label}: {error}.")
        if note:
            d["notes"].append(note)
        if canonical is not None and val is not None:
            d["parameters"][canonical] = val

    d["columns"] = [c["name"] for c in columns]
    d["group_by"] = group["name"] if group else None
    d["target"] = target["name"] if target else None
    d["datetime_column"] = dt["name"] if dt else None
    d["validation"] = "adjusted" if d["notes"] else "accepted"
    return d


def _dedupe_key(d: dict) -> tuple:
    return (
        d["agent"], d["method"] or d["source_text"].lower(), tuple(d["columns"]), d["group_by"], d["target"],
        tuple(sorted((k, str(v)) for k, v in d["parameters"].items())), d["validation"] == "rejected",
    )


def validate_directives(raw: list[dict], schema: list[dict]) -> tuple[list[dict], list[str]]:
    """Validate, de-duplicate, cap and number directives. Returns (directives, warnings)."""
    out: list[dict] = []
    seen: set[tuple] = set()
    warnings: list[str] = []
    for r in raw:
        if not isinstance(r, dict):
            continue
        d = validate_one(r, schema, FIELD_AGENTS.get(r.get("source_field") or ""))
        key = _dedupe_key(d)
        if key in seen:
            continue
        seen.add(key)
        out.append(d)
    if len(out) > MAX_DIRECTIVES:
        warnings.append(f"Only the first {MAX_DIRECTIVES} of {len(out)} requests are used.")
        out = out[:MAX_DIRECTIVES]
    for i, d in enumerate(out, 1):
        d["id"] = f"D{i}"
    return out, warnings
