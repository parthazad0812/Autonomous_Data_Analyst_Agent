"""
LLM call + response parsing helpers for the Code Improvement Studio.

Code is exchanged in delimited sections rather than inside JSON, because escaping
source code inside JSON is a frequent source of malformed LLM output:

    <<<CODE>>>
    ...complete source...
    <<<END_CODE>>>
    <<<META>>>
    {"changes": [...], ...}
    <<<END_META>>>
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.utils import extract_code_block, extract_text_from_response

# Tolerant markers. Observed model variants: "<<< CODE >>>", "<<<CODE>", "<<<END CODE>>>", "<<<END_CODE>".
# Markers only count at the start of a line, so marker text quoted inside META strings or code is ignored.
_O, _C = r"<{2,3}\s*", r"\s*>{1,3}"
_CODE_START = re.compile(rf"^[ \t]*{_O}CODE{_C}[ \t]*\n?", re.I | re.M)
_CODE_END = re.compile(rf"\n?^[ \t]*{_O}END[_ ]?CODE{_C}", re.I | re.M)
_META_START = re.compile(rf"^[ \t]*{_O}META{_C}", re.I | re.M)
_META_RE = re.compile(rf"^[ \t]*{_O}META{_C}\s*(.*?)\s*(?:^[ \t]*{_O}END[_ ]?META{_C}|\Z)", re.S | re.I | re.M)
_NO_CHANGE_RE = re.compile(rf"^[ \t]*{_O}NO[_ ]?CHANGE{_C}", re.I | re.M)
NO_CHANGE = "<<<NO_CHANGE>>>"


class LLMUnavailable(RuntimeError):
    """Every configured LLM provider failed for this call."""


def invoke(llm, system: str, user: str, timeout: float | None = None) -> str:
    """Call the model. `timeout` is passed per request to each provider in the fallback chain,
    so a hung provider fails over instead of blocking the session."""
    kwargs = {"timeout": timeout} if timeout else {}
    try:
        response = llm.invoke([SystemMessage(content=system), HumanMessage(content=user)], **kwargs)
    except Exception as e:
        raise LLMUnavailable(f"{type(e).__name__}: {str(e)[:500]}") from e
    return extract_text_from_response(response.content).strip()


def _loads_dict(text: str) -> dict | None:
    for candidate in (text, re.sub(r",\s*([}\]])", r"\1", text)):  # second pass: drop trailing commas
        try:
            v = json.loads(candidate)
            return v if isinstance(v, dict) else None
        except ValueError:
            continue
    return None


def parse_json_object(text: str) -> dict | None:
    """Lenient JSON object extraction (strips fences / prose around the object, trailing commas)."""
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```\s*$", "", t)
    v = _loads_dict(t)
    if v is not None:
        return v
    start, end = t.find("{"), t.rfind("}")
    if start != -1 and end > start:
        return _loads_dict(t[start:end + 1])
    return None


def excerpt(text: str, n: int = 240) -> str:
    t = (text or "").strip().replace("\n", " \\n ")  # ASCII only: safe for any console/log encoding
    return t if len(t) <= n else t[: n // 2] + " ... " + t[-n // 2:]


@dataclass
class GeneratedVersion:
    code: str | None
    meta: dict = field(default_factory=dict)
    no_change: bool = False
    parse_error: str | None = None
    raw: str = ""


def _strip_fences(code: str) -> str:
    s = code.strip("\n")
    if s.lstrip().startswith("```"):
        s = extract_code_block(s)
    return s.rstrip() + "\n"


def parse_generation(text: str) -> GeneratedVersion:
    text = text or ""
    if not text.strip():
        return GeneratedVersion(code=None, raw=text, parse_error="The model returned an empty response.")
    meta_m = _META_RE.search(text)
    meta = (parse_json_object(meta_m.group(1)) if meta_m else None) or {}

    start = _CODE_START.search(text)
    if _NO_CHANGE_RE.search(text) and not start:
        return GeneratedVersion(code=None, meta=meta, no_change=True, raw=text)

    if start:
        rest = text[start.end():]
        end = _CODE_END.search(rest)
        if end:
            body = rest[:end.start()]
        else:
            # No end marker: the output was probably cut off. Keep what is there (up to META if present);
            # validation will report it if the code is incomplete.
            meta_start = _META_START.search(rest)
            body = rest[:meta_start.start()] if meta_start else rest
            meta.setdefault("parser_note", "The <<<END_CODE>>> marker was missing; the output may be truncated.")
        code = _strip_fences(body)
    elif "```" in text:
        code = _strip_fences(extract_code_block(text))  # tolerate fenced output without markers
    else:
        return GeneratedVersion(code=None, meta=meta, raw=text,
                                parse_error="The response did not contain a <<<CODE>>> section. "
                                            f"Response excerpt: {excerpt(text)}")
    if not code.strip():
        return GeneratedVersion(code=None, meta=meta, raw=text,
                                parse_error=f"The returned code section was empty. Response excerpt: {excerpt(text)}")
    return GeneratedVersion(code=code, meta=meta, raw=text)


def as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def as_text(value, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, (list, tuple)):
        return "\n".join(f"- {v}" if not isinstance(v, dict) else f"- {json.dumps(v)}" for v in value)
    if isinstance(value, dict):
        return json.dumps(value)
    return str(value)
