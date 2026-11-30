"""
Language detection and source-file validation for the Code Improvement Studio.

Supported in this version: Python (.py), JavaScript (.js/.mjs/.cjs), TypeScript (.ts).
Validation here is purely static (decode + parse) and never executes the code.
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
from dataclasses import dataclass, field

LANGUAGES: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
}

# Extensions users commonly try, with a clear reason why they are rejected.
_REJECTION_REASONS: dict[str, str] = {
    ".ipynb": "Jupyter notebooks are not supported in this version. Export the notebook as a .py script first.",
    ".tsx": "TSX/JSX components need a bundler/React runtime and are not supported in this version.",
    ".jsx": "TSX/JSX components need a bundler/React runtime and are not supported in this version.",
    ".zip": "Archives and whole projects are not supported. Upload a single source file.",
    ".exe": "Binary executables are never accepted.",
    ".dll": "Binary libraries are never accepted.",
    ".so": "Binary libraries are never accepted.",
}

LANGUAGE_LABELS = {"python": "Python", "javascript": "JavaScript", "typescript": "TypeScript"}

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


class SourceValidationError(ValueError):
    """Raised when an uploaded source file is rejected. `status_code` maps to HTTP."""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class SourceInfo:
    filename: str
    language: str
    extension: str
    source: str
    size_bytes: int
    line_count: int
    sha256: str
    module_type: str = "script"          # python: script | JS: commonjs | module
    parse_ok: bool = True
    parse_error: str | None = None
    warnings: list[str] = field(default_factory=list)


def sanitize_filename(name: str) -> str:
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    base = _SAFE_NAME.sub("_", base).strip("._") or "upload"
    return base[:200]


def detect_language(filename: str) -> str:
    ext = os.path.splitext(filename.lower())[1]
    if ext in LANGUAGES:
        return LANGUAGES[ext]
    reason = _REJECTION_REASONS.get(ext)
    allowed = ", ".join(sorted(LANGUAGES))
    if reason:
        raise SourceValidationError(f"Unsupported file type '{ext}'. {reason} Allowed: {allowed}")
    raise SourceValidationError(
        f"Unsupported file type '{ext or '(none)'}'. Supported source files: {allowed}"
    )


def detect_js_module_type(source: str, extension: str) -> str:
    if extension == ".mjs":
        return "module"
    if extension == ".cjs":
        return "commonjs"
    if re.search(r"^\s*(import\s[^(]|export\s)", source, re.MULTILINE):
        return "module"
    return "commonjs"


def python_syntax_error(source: str, filename: str = "<upload>") -> str | None:
    try:
        ast.parse(source, filename=filename)
        return None
    except SyntaxError as e:
        return f"SyntaxError: {e.msg} (line {e.lineno}, column {e.offset})"
    except ValueError as e:  # e.g. null bytes
        return f"ValueError: {e}"


# Patterns for credentials that would otherwise be sent to the LLM provider.
_SECRET_PATTERNS = [
    (re.compile(r"AKIA[0-9A-Z]{16}"), "an AWS access key"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{35}"), "a Google API key"),
    (re.compile(r"\bgsk_[0-9A-Za-z]{20,}"), "a Groq API key"),
    (re.compile(r"\bsk-[0-9A-Za-z_\-]{20,}"), "an API secret key"),
    (re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"), "a private key"),
    (re.compile(r"(?i)\b(password|passwd|secret|api_?key|token)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"),
     "a hard-coded credential"),
]


def scan_for_secrets(source: str) -> list[str]:
    found = []
    for pattern, label in _SECRET_PATTERNS:
        m = pattern.search(source)
        if m:
            line = source.count("\n", 0, m.start()) + 1
            found.append(
                f"Line {line} appears to contain {label}. The source is sent to the configured "
                "LLM provider during improvement; remove secrets before starting."
            )
    return found


def inspect_source(filename: str, raw: bytes, max_kb: int, max_lines: int) -> SourceInfo:
    """Validate an uploaded file and return its metadata. Raises SourceValidationError."""
    safe_name = sanitize_filename(filename)
    language = detect_language(safe_name)
    ext = os.path.splitext(safe_name.lower())[1]

    if len(raw) == 0:
        raise SourceValidationError("The uploaded file is empty.")
    if len(raw) > max_kb * 1024:
        raise SourceValidationError(
            f"File too large ({len(raw) / 1024:.1f} KB). Maximum allowed: {max_kb} KB.", status_code=413
        )
    if b"\x00" in raw:
        raise SourceValidationError("The file contains binary (NUL) bytes and is not a text source file.")
    try:
        source = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise SourceValidationError("The file is not valid UTF-8 text.")
    if not source.strip():
        raise SourceValidationError("The uploaded file contains only whitespace.")

    source = source.replace("\r\n", "\n").replace("\r", "\n")
    lines = source.count("\n") + (0 if source.endswith("\n") else 1)
    if lines > max_lines:
        raise SourceValidationError(
            f"File has {lines} lines. Maximum supported: {max_lines} lines (larger files exceed the "
            "LLM context budget).", status_code=413
        )
    longest = max((len(l) for l in source.split("\n")), default=0)

    info = SourceInfo(
        filename=safe_name,
        language=language,
        extension=ext,
        source=source,
        size_bytes=len(raw),
        line_count=lines,
        sha256=hashlib.sha256(raw).hexdigest(),
    )
    if longest > 5000:
        info.warnings.append(
            f"The file contains a {longest}-character line; it may be minified, which makes improvement unreliable."
        )

    if language == "python":
        err = python_syntax_error(source, safe_name)
        if err:
            info.parse_ok = False
            info.parse_error = err
            info.warnings.append(f"The original file does not parse ({err}). Iteration 1 will prioritise fixing it.")
    else:
        info.module_type = detect_js_module_type(source, ext)

    info.warnings.extend(scan_for_secrets(source))
    return info
