"""
Measured source diffs (independent of any LLM description of the changes).

compute_diff() returns:
  blocks  — every opcode range including unchanged ones (lets the UI render side-by-side
            views from the two full texts without storing them twice)
  hunks   — only changed ranges, typed added | removed | modified, with their code
  stats   — line counts
  unified — standard unified diff text
"""

from __future__ import annotations

import difflib

_MAX_HUNK_LINES = 80
_MAX_UNIFIED_CHARS = 200_000


def _lines(text: str) -> list[str]:
    return text.split("\n") if text else []


def compute_diff(old: str, new: str, from_label: str, to_label: str) -> dict:
    a, b = _lines(old), _lines(new)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    blocks, hunks = [], []
    added = removed = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        blocks.append({"tag": tag, "old_start": i1, "old_end": i2, "new_start": j1, "new_end": j2})
        if tag == "equal":
            continue
        kind = {"insert": "added", "delete": "removed", "replace": "modified"}[tag]
        removed += i2 - i1
        added += j2 - j1
        hunks.append({
            "type": kind,
            "old_start": i1 + 1, "old_end": i2,      # 1-based inclusive line numbers
            "new_start": j1 + 1, "new_end": j2,
            "old_code": "\n".join(a[i1:min(i2, i1 + _MAX_HUNK_LINES)]),
            "new_code": "\n".join(b[j1:min(j2, j1 + _MAX_HUNK_LINES)]),
            "truncated": (i2 - i1) > _MAX_HUNK_LINES or (j2 - j1) > _MAX_HUNK_LINES,
        })
    unified = "\n".join(difflib.unified_diff(a, b, fromfile=from_label, tofile=to_label, lineterm=""))
    return {
        "from": from_label,
        "to": to_label,
        "identical": old == new,
        "blocks": blocks,
        "hunks": hunks,
        "stats": {
            "lines_added": added,
            "lines_removed": removed,
            "hunks_added": sum(1 for h in hunks if h["type"] == "added"),
            "hunks_removed": sum(1 for h in hunks if h["type"] == "removed"),
            "hunks_modified": sum(1 for h in hunks if h["type"] == "modified"),
            "similarity": round(sm.ratio(), 4),
        },
        "unified": unified[:_MAX_UNIFIED_CHARS],
    }


def parse_line_range(text: str | None) -> tuple[int, int] | None:
    """Parse '12', '12-30' or 'L12-L30' into (12, 30)."""
    if not text:
        return None
    import re
    nums = [int(n) for n in re.findall(r"\d+", str(text))[:2]]
    if not nums:
        return None
    return (nums[0], nums[-1]) if nums[-1] >= nums[0] else (nums[-1], nums[0])


def hunks_overlapping(diff: dict, line_range: tuple[int, int] | None) -> list[int]:
    """Indexes of hunks whose new-version line span overlaps the range."""
    if not line_range:
        return []
    lo, hi = line_range
    out = []
    for idx, h in enumerate(diff.get("hunks", [])):
        start, end = h["new_start"], max(h["new_end"], h["new_start"])
        if start <= hi and end >= lo:
            out.append(idx)
    return out


def compact_diff_summary(diff: dict, max_chars: int = 4000) -> str:
    """Short unified diff for LLM prompts."""
    if diff.get("identical"):
        return "(no changes)"
    text = diff.get("unified", "")
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n... [diff truncated, {len(diff['unified']) - max_chars} more characters]"
    return text
