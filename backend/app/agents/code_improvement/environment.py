"""
Static environment inspection: imports, runtime requirements, entry points and
dependency availability against the sandbox image manifest. Never executes code.
"""

from __future__ import annotations

import ast
import re
import sys

# Node.js built-in modules (stable list; `node:` prefixed imports are always built-in).
NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants", "crypto",
    "dgram", "diagnostics_channel", "dns", "domain", "events", "fs", "http", "http2", "https",
    "inspector", "module", "net", "os", "path", "perf_hooks", "process", "punycode", "querystring",
    "readline", "repl", "stream", "string_decoder", "sys", "timers", "tls", "trace_events", "tty",
    "url", "util", "v8", "vm", "wasi", "worker_threads", "zlib", "test",
}

# Import name -> distribution name, for common cases where they differ.
PY_IMPORT_TO_DIST = {
    "sklearn": "scikit-learn", "cv2": "opencv-python", "PIL": "pillow", "yaml": "pyyaml",
    "bs4": "beautifulsoup4", "dateutil": "python-dateutil", "statsmodels": "statsmodels",
}

_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[\w*{}\s,]+\s+from\s+)?|export\s+[\w*{}\s,]+\s+from\s+|require\(\s*|import\(\s*)['"]([^'"]+)['"]"""
)


def python_imports(source: str) -> list[str]:
    """Top-level module names imported by Python source (best effort if it does not parse)."""
    names: list[str] = []
    try:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names += [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names.append(node.module.split(".")[0])
    except (SyntaxError, ValueError):
        for m in re.finditer(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", source, re.MULTILINE):
            names.append((m.group(1) or m.group(2)).split(".")[0])
    return sorted(set(names))


def js_imports(source: str) -> list[str]:
    names = set()
    for m in _JS_IMPORT_RE.finditer(source):
        spec = m.group(1)
        if spec.startswith((".", "/")):
            names.add(spec)  # relative import — a local file that is not available
            continue
        if spec.startswith("node:"):
            names.add(spec)
            continue
        parts = spec.split("/")
        names.add("/".join(parts[:2]) if spec.startswith("@") else parts[0])
    return sorted(names)


def imports_for(language: str, source: str) -> list[str]:
    return python_imports(source) if language == "python" else js_imports(source)


def classify_imports(language: str, imports: list[str], manifest: dict | None) -> dict:
    """Split imports into standard-library, available third-party, missing and local."""
    stdlib, available, missing, local, unknown = [], [], [], [], []
    manifest = manifest or {}
    if language == "python":
        std = set(sys.stdlib_module_names)
        installed = {n.lower() for n in manifest.get("python_modules", [])}
        for name in imports:
            if name in std or name == "__future__":
                stdlib.append(name)
            elif not manifest:
                unknown.append(name)  # sandbox manifest unavailable: availability cannot be verified
            elif name.lower() in installed:
                available.append(name)
            else:
                missing.append(name)
    else:
        installed = set(manifest.get("node_packages", []))
        for name in imports:
            if name.startswith(("./", "../", "/")):
                local.append(name)
            elif name.startswith("node:") or name in NODE_BUILTINS:
                stdlib.append(name)
            elif not manifest:
                unknown.append(name)
            elif name in installed:
                available.append(name)
            else:
                missing.append(name)
    return {
        "standard_library": stdlib,
        "third_party_available": available,
        "missing": missing,
        "unverified": unknown,
        "local_imports": local,
        "manifest_known": bool(manifest),
    }


def detect_entry_point(language: str, source: str) -> dict:
    """Does the file do something when run, or only define functions/classes?"""
    if language == "python":
        has_main_guard = bool(re.search(r"""if\s+__name__\s*==\s*['"]__main__['"]""", source))
        top_level_calls = 0
        try:
            tree = ast.parse(source)
            for node in tree.body:
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    top_level_calls += 1
        except (SyntaxError, ValueError):
            pass
        executes = has_main_guard or top_level_calls > 0
        return {
            "has_main_guard": has_main_guard,
            "top_level_calls": top_level_calls,
            "executes_on_run": executes,
            "note": None if executes else
                "The file only defines code; running it verifies imports and definitions, not behaviour.",
        }
    has_calls = bool(re.search(r"^(?!\s*(function|class|const|let|var|import|export|//|/\*|\*|}))\s*[\w.$]+\(",
                               source, re.MULTILINE))
    return {
        "has_main_guard": "require.main === module" in source,
        "top_level_calls": int(has_calls),
        "executes_on_run": has_calls,
        "note": None if has_calls else
            "No top-level calls detected; running the file verifies loading, not behaviour.",
    }


def detect_test_functions(language: str, source: str) -> bool:
    if language == "python":
        return bool(re.search(r"^def\s+test_\w+\s*\(", source, re.MULTILINE))
    return "node:test" in source


def detect_data_files(source: str) -> list[str]:
    """Literal file paths the code reads (data inputs that will not exist in the sandbox)."""
    pattern = re.compile(r"""['"]([\w./\\-]+\.(?:csv|xlsx?|json|parquet|txt|tsv|pkl|db|sqlite))['"]""", re.I)
    return sorted(set(pattern.findall(source)))[:20]


def required_runtime(language: str) -> str:
    return {"python": "Python 3.12", "javascript": "Node.js 22", "typescript": "Node.js 22 + TypeScript"}[language]
