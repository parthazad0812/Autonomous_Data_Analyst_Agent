"""
Verification that requested analyses were actually performed.

Outcomes come from the executed code (method calls, column names, parameter values — via the AST)
and from the agent's output (a finding tagged with the directive id, with the expected evidence or
a saved chart), never from the agent's own claims. When unsure the outcome is partially_fulfilled,
never a false fulfilled.
"""

from __future__ import annotations

import ast
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from langchain_core.messages import HumanMessage

from app.agents.directives.catalog import BY_KEY, Method, Signature
from app.agents.directives.prompting import directives_for, repair_message
from app.agents.utils import extract_code_block, extract_text_from_response

NOT_PERFORMED_TYPE = "directive_not_performed"
_MISSING = "missing"   # internal: neither the method call nor a tagged result was found


# ── Code facts ────────────────────────────────────────────────────────────────

@dataclass
class CodeFacts:
    calls: list[tuple[str, dict]] = field(default_factory=list)  # (final name, {keyword: constant or None})
    call_names: set[str] = field(default_factory=set)
    strings: set[str] = field(default_factory=set)
    numbers: list[float] = field(default_factory=list)
    attributes: set[str] = field(default_factory=set)


def _const(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant) \
            and isinstance(node.operand.value, (int, float)):
        return -node.operand.value
    return None


def code_facts(code: str) -> CodeFacts:
    facts = CodeFacts()
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        # executed code always parses; this only guards odd inputs
        for m in re.finditer(r"\.?(\w+)\s*\(", code or ""):
            facts.calls.append((m.group(1), {}))
            facts.call_names.add(m.group(1))
        facts.strings.update(re.findall(r"['\"]([^'\"\n]{1,200})['\"]", code or ""))
        return facts
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
            if name:
                facts.calls.append((name, {k.arg: _const(k.value) for k in node.keywords if k.arg}))
                facts.call_names.add(name)
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                facts.strings.add(node.value)
            elif isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                facts.numbers.append(float(node.value))
        elif isinstance(node, ast.UnaryOp) and isinstance(_const(node), (int, float)):
            facts.numbers.append(float(_const(node)))  # negative literals, e.g. popmean=-2.5
        elif isinstance(node, ast.Attribute):
            facts.attributes.add(node.attr)
    return facts


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    return str(a).strip().lower() == str(b).strip().lower()


def _signature_found(sig: Signature, facts: CodeFacts) -> bool:
    for name, kwargs in facts.calls:
        if name != sig.call:
            continue
        if sig.kwarg is None:
            return True
        if sig.kwarg in kwargs and (sig.value is None or _same(kwargs[sig.kwarg], sig.value)):
            return True
    return False


def method_called(method: Method, facts: CodeFacts) -> bool:
    return any(_signature_found(s, facts) for s in method.signatures)


def _column_in_code(name: str, facts: CodeFacts) -> bool:
    key = re.sub(r"[^a-z0-9]+", "", name.lower())
    return name in facts.attributes or any(re.sub(r"[^a-z0-9]+", "", s.lower()) == key for s in facts.strings)


def _regression_line(value: Any, f: CodeFacts) -> bool:
    if not value:
        return True
    return bool(f.call_names & {"regplot", "lmplot", "polyfit", "linregress"}) or \
        any("trendline" in kw or "fit_reg" in kw for _, kw in f.calls)


def _orientation(value: Any, f: CodeFacts) -> bool:
    if value != "horizontal":
        return True
    return "barh" in f.call_names or any(_same(kw.get("orient"), "h") or _same(kw.get("kind"), "barh")
                                         for _, kw in f.calls)


_SPECIAL_PARAMS: dict[str, Callable[[Any, CodeFacts], bool]] = {
    "regression_line": _regression_line,
    "orientation": _orientation,
}


def _param_verified(method: Method, name: str, value: Any, facts: CodeFacts) -> bool:
    if name in _SPECIAL_PARAMS:
        return _SPECIAL_PARAMS[name](value, facts)
    param = next((p for p in method.params if p.name == name), None)
    if param and param.kwarg:
        if any(param.kwarg in kw and _same(kw[param.kwarg], value) for _, kw in facts.calls):
            return True
        if param.kind == "bool":
            return False
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return any(_same(n, value) for n in facts.numbers)
    return any(_same(s, value) for s in facts.strings) or str(value) in facts.call_names


# ── Output facts ──────────────────────────────────────────────────────────────

def _evidence_key(k: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(k).lower())


def tagged_findings(findings: list[dict], directive_id: str) -> list[dict]:
    out = []
    for f in findings:
        ev = f.get("evidence") or {}
        if isinstance(ev, dict) and str(ev.get("directive_id", "")).strip().upper() == directive_id.upper():
            out.append(f)
    return out


def _chart_stems(chart_files: list[str] | None) -> set[str]:
    return {os.path.splitext(os.path.basename(p))[0].lower() for p in chart_files or []}


def _result_ok(method: Method | None, agent: str, f: dict, stems: set[str]) -> bool:
    if agent == "visualizer":
        ids = {os.path.splitext(os.path.basename(str(f.get("visualization_path") or "")))[0].lower(),
               str(f.get("finding_id") or "").lower()}
        return bool(ids & stems)
    if method is None or not method.evidence_any:
        return True
    keys = {_evidence_key(k) for k in (f.get("evidence") or {})}
    return any(_evidence_key(e) in keys for e in method.evidence_any)


# ── Evaluation ────────────────────────────────────────────────────────────────

def _failure_line(stderr: str) -> str:
    lines = [ln.strip() for ln in (stderr or "").strip().splitlines() if ln.strip()]
    return lines[-1][:240] if lines else "unknown error"


def _declined_reason(f: dict) -> str:
    return (f.get("description") or f.get("title") or "No reason given.")[:400]


def evaluate(directives: list[dict], agent: str, code: str, findings: list[dict],
             exec_success: bool, stderr: str = "", chart_files: list[str] | None = None) -> list[dict]:
    """One outcome record per directive. Outcome 'missing' means nothing was found (repairable)."""
    facts = code_facts(code) if exec_success else CodeFacts()
    stems = _chart_stems(chart_files)
    outcomes = []
    for d in directives:
        method = BY_KEY.get(d.get("method") or "")
        tagged = tagged_findings(findings, d["id"])
        declined = [f for f in tagged if f.get("finding_type") == NOT_PERFORMED_TYPE]
        results = [f for f in tagged if f.get("finding_type") != NOT_PERFORMED_TYPE]
        rec: dict = {"id": d["id"], "outcome": _MISSING, "reason": None,
                     "finding_ids": [f.get("finding_id") for f in results], "checks": {}}
        if not exec_success:
            rec.update(outcome="failed", reason=f"The {agent} agent's code failed: {_failure_line(stderr)}")
            outcomes.append(rec)
            continue

        result_ok = any(_result_ok(method, agent, f, stems) for f in results)
        if method is None:  # best effort: we can only see whether something was reported
            rec["checks"] = {"result": bool(results)}
            if results:
                rec.update(outcome="unverified",
                           reason="Custom request outside the method catalog: the agent reported a result, "
                                  "but the system cannot verify how it was produced.")
            elif declined:
                rec.update(outcome="not_performed", reason=_declined_reason(declined[0]))
            outcomes.append(rec)
            continue

        called = method_called(method, facts)
        missing_cols = [c for c in d.get("columns", []) + [d.get("group_by"), d.get("target"), d.get("datetime_column")]
                        if c and not _column_in_code(c, facts)]
        params = {k: ("verified" if _param_verified(method, k, v, facts) else "not found")
                  for k, v in (d.get("parameters") or {}).items()}
        rec["checks"] = {"method_call": called, "columns_missing_in_code": missing_cols,
                         "parameters": params, "result": result_ok}

        if declined and not results:
            rec.update(outcome="not_performed", reason=_declined_reason(declined[0]))
        elif called and result_ok and not missing_cols and all(v == "verified" for v in params.values()):
            rec["outcome"] = "fulfilled"
        elif called or results:
            gaps = []
            if not called:
                gaps.append(f"no {method.label} call was found in the code")
            if not results:
                gaps.append("no result was reported for it")
            elif not result_ok:
                gaps.append("the chart file was not found" if agent == "visualizer"
                            else "the result lacks the expected statistics")
            if missing_cols:
                gaps.append(f"column(s) {', '.join(missing_cols)} not referenced in the code")
            unverified = [k for k, v in params.items() if v != "verified"]
            if unverified:
                gaps.append(f"parameter(s) {', '.join(unverified)} could not be confirmed in the code")
            text = "; ".join(gaps)
            rec.update(outcome="partially_fulfilled", reason=text[:1].upper() + text[1:] + ".")
        outcomes.append(rec)
    return outcomes


def _needs_repair(o: dict) -> bool:
    return o["outcome"] == _MISSING or (o["outcome"] == "partially_fulfilled" and not o["checks"].get("result"))


def _score(outcomes: list[dict]) -> int:
    weights = {"fulfilled": 3, "unverified": 2, "partially_fulfilled": 1, "not_performed": 1}
    return sum(weights.get(o["outcome"], 0) for o in outcomes)


def finalize(outcomes: list[dict]) -> list[dict]:
    for o in outcomes:
        if o["outcome"] == _MISSING:
            o["outcome"] = "not_performed"
            o["reason"] = "The agent did not perform this analysis."
            if o.get("repair_attempted"):
                o["reason"] = "The agent did not perform this analysis, even after being asked again."
    return outcomes


# ── Enforcement (used by the agents) ──────────────────────────────────────────

@dataclass
class Enforcement:
    code: str
    exec_result: dict
    findings: list
    outcomes: list[dict]
    llm_calls: int = 0
    repaired: bool = False


def enforce(*, agent: str, directives: list[dict] | None, llm: Any, messages: list, response: Any,
            code: str, exec_result: dict, execute: Callable[[str], dict],
            parse: Callable[[dict], list]) -> Enforcement:
    """
    Check this agent's directives against its final code and output. If any required item is
    missing, ask once more (one extra LLM call) and keep the better of the two runs.
    With no directives for this agent the inputs are returned unchanged.
    """
    findings = parse(exec_result)
    mine = directives_for(directives, agent)
    if not mine:
        return Enforcement(code, exec_result, findings, [])

    outcomes = evaluate(mine, agent, code, findings, bool(exec_result.get("success")),
                        exec_result.get("stderr", ""), exec_result.get("chart_files"))
    to_repair = [d for d, o in zip(mine, outcomes) if _needs_repair(o)]
    if not to_repair or not exec_result.get("success") or llm is None or response is None:
        return Enforcement(code, exec_result, findings, finalize(outcomes))

    for o in outcomes:
        o["repair_attempted"] = True
    try:
        reply = llm.invoke(list(messages[:2]) + [response, HumanMessage(content=repair_message(to_repair))])
        new_code = extract_code_block(extract_text_from_response(reply.content).strip())
        new_result = execute(new_code)
    except Exception:
        return Enforcement(code, exec_result, findings, finalize(outcomes), llm_calls=1)

    new_findings = parse(new_result)
    new_outcomes = evaluate(mine, agent, new_code, new_findings, bool(new_result.get("success")),
                            new_result.get("stderr", ""), new_result.get("chart_files"))
    for o in new_outcomes:
        o["repair_attempted"] = True
    kept_before = [f for f in findings if f.get("finding_type") != NOT_PERFORMED_TYPE]
    use_new = (bool(new_result.get("success")) and _score(new_outcomes) > _score(outcomes)
               and len(new_findings) >= len(kept_before) // 2)  # never trade most default findings for one item
    if use_new:
        return Enforcement(new_code, new_result, new_findings, finalize(new_outcomes), llm_calls=1, repaired=True)
    return Enforcement(code, exec_result, findings, finalize(outcomes), llm_calls=1)


# ── Helpers for agents, reporter and service ──────────────────────────────────

def failed_outcomes(directives: list[dict] | None, agent: str, error: str) -> list[dict]:
    """Outcomes when the agent itself crashed before its code could be checked."""
    return [{"id": d["id"], "outcome": "failed", "reason": f"The {agent} agent failed: {str(error)[:240]}",
             "finding_ids": [], "checks": {}} for d in directives_for(directives, agent)]


def outcome_note(outcomes: list[dict]) -> str:
    """Suffix for the agent's step message, e.g. ' · requested analyses: 2/3 fulfilled'."""
    if not outcomes:
        return ""
    done = sum(1 for o in outcomes if o["outcome"] == "fulfilled")
    return f" · requested analyses: {done}/{len(outcomes)} fulfilled"


def state_update(state: dict, outcomes: list[dict]) -> dict:
    """State keys to merge into an agent's return value ({} when it had no directives)."""
    if not outcomes:
        return {}
    return {"directive_outcomes": list(state.get("directive_outcomes") or []) + outcomes}


def step_data(outcomes: list[dict]) -> dict:
    """Extra step output_data ({} when the agent had no directives)."""
    return {"directive_outcomes": outcomes} if outcomes else {}


def summarize(directives: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for d in directives:
        key = d.get("outcome") or "pending"
        counts[key] = counts.get(key, 0) + 1
    return {"total": len(directives), **counts}


def merge_outcomes(directives: list[dict], outcomes: list[dict]) -> list[dict]:
    """Directives with their final outcomes; executable items without an outcome were never attempted."""
    by_id = {o["id"]: o for o in outcomes}
    merged = []
    for d in directives:
        d = dict(d)
        o = by_id.get(d["id"])
        if o:
            d.update(outcome=o["outcome"], outcome_reason=o.get("reason"),
                     finding_ids=[f for f in o.get("finding_ids", []) if f], checks=o.get("checks", {}),
                     repair_attempted=o.get("repair_attempted", False))
        elif d.get("validation") != "rejected" and d.get("outcome") in (None, "pending"):
            d.update(outcome="not_performed",
                     outcome_reason=f"The {d['agent']} step did not run or was skipped, so this was not attempted.")
        merged.append(d)
    return merged
