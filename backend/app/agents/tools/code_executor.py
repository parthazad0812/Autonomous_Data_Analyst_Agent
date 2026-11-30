"""
Safe Python code executor — runs AI-generated code in a subprocess
with a hard timeout. Captures stdout/stderr and any chart files written
to a temp directory.
"""

import ast
import os
import shutil
import sys
import json
import time
import tempfile
import subprocess
import textwrap
from pathlib import Path


# ── Dataset loader injected at top of every generated script ─────────────────
_PREAMBLE_TEMPLATE = """
import os, sys, json, warnings
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')   # non-interactive backend — MUST come before pyplot import
import matplotlib.pyplot as plt
import seaborn as sns
try:
    import scipy.stats
except ImportError:
    pass
try:
    import statsmodels.api
    import statsmodels.formula.api
except ImportError:
    pass
warnings.filterwarnings('ignore')

# ── Safe JSON serialization (handles numpy/pandas types) ──────────────────────
class _NumpyPandasEncoder(json.JSONEncoder):
    \"\"\"JSON encoder that converts numpy/pandas types to native Python types.\"\"\"
    def default(self, obj):
        if isinstance(obj, (np.integer,)):
            return int(obj)
        if isinstance(obj, (np.floating,)):
            if np.isnan(obj) or np.isinf(obj):
                return None
            return float(obj)
        if isinstance(obj, (np.bool_,)):
            return bool(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        if isinstance(obj, (pd.Timestamp,)):
            return obj.isoformat()
        if isinstance(obj, (pd.Timedelta,)):
            return str(obj)
        if hasattr(obj, 'dtype'):
            # Handles ObjectDType, CategoricalDtype, etc.
            return str(obj)
        if isinstance(obj, (set, frozenset)):
            return list(obj)
        if isinstance(obj, bytes):
            return obj.decode('utf-8', errors='replace')
        try:
            return str(obj)
        except Exception:
            return repr(obj)

def _safe_json_dumps(obj):
    \"\"\"JSON-serialize any object, converting numpy/pandas types automatically.\"\"\"
    return json.dumps(obj, cls=_NumpyPandasEncoder, ensure_ascii=False)

# Override json.dumps so even if the LLM uses json.dumps() it still works
_original_json_dumps = json.dumps
def _patched_json_dumps(obj, **kwargs):
    kwargs.setdefault('cls', _NumpyPandasEncoder)
    kwargs.setdefault('ensure_ascii', False)
    return _original_json_dumps(obj, **kwargs)
json.dumps = _patched_json_dumps

# ── Load dataset ──────────────────────────────────────────────────────────────
_DATASET_PATH = {dataset_path!r}
_CHARTS_DIR   = {charts_dir!r}
_SESSION_ID   = {session_id!r}

def _load_df():
    ext = os.path.splitext(_DATASET_PATH)[1].lower()
    if ext == '.csv':
        return pd.read_csv(_DATASET_PATH, low_memory=False)
    elif ext in ('.xlsx', '.xls'):
        return pd.read_excel(_DATASET_PATH, engine='openpyxl')
    elif ext == '.json':
        return pd.read_json(_DATASET_PATH)
    elif ext == '.parquet':
        return pd.read_parquet(_DATASET_PATH)
    raise ValueError(f"Unsupported: {{ext}}")

df = _load_df()

def save_chart(fig, chart_id: str) -> str:
    \"\"\"Save a matplotlib figure and return the file path.\"\"\"
    path = os.path.join(_CHARTS_DIR, f"{{chart_id}}.png")
    fig.savefig(path, dpi=150, bbox_inches='tight', facecolor='#0f1117')
    plt.close(fig)
    return path

def save_plotly(fig, chart_id: str) -> str:
    \"\"\"Save a plotly figure as PNG and return the file path.\"\"\"
    import plotly.io as pio
    path = os.path.join(_CHARTS_DIR, f"{{chart_id}}.png")
    try:
        pio.write_image(fig, path, width=1200, height=700)
    except Exception:
        # Fallback: save as JSON for browser rendering
        path = path.replace('.png', '.json')
        with open(path, 'w') as f:
            f.write(fig.to_json())
    return path

print(f"[OK] Dataset loaded: {{df.shape[0]}} rows x {{df.shape[1]}} cols")

# ── User code starts below ─────────────────────────────────────────────────────
"""


_PROTECTED_HELPERS = {"save_chart", "save_plotly"}


def _strip_helper_redefinitions(code: str) -> str:
    """
    LLMs sometimes redefine save_chart/save_plotly (e.g. to save into "output/charts/"),
    which shadows the preamble helpers and puts the PNGs where they are never uploaded.
    Remove such top-level definitions so the sandbox helpers are always used.
    Code that does not parse is returned unchanged (execution will report the error).
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code
    kept = [n for n in tree.body
            if not (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in _PROTECTED_HELPERS)]
    if len(kept) == len(tree.body):
        return code
    tree.body = kept
    return ast.unparse(tree)


def _place_dataset_copy(dataset_local_path: str, dataset_filename: str | None, work_dir: str) -> str | None:
    """
    Generated code often re-reads the dataset by the file name it was shown (e.g. "sales.csv")
    instead of using the preloaded `df`. Put a copy under that name in the working directory,
    so the read finds the real data instead of falling into a made-up "dummy data" branch.
    """
    name = os.path.basename(dataset_filename or "")
    if not name or not dataset_local_path or not os.path.isfile(dataset_local_path):
        return None
    if os.path.splitext(name)[1].lower() != os.path.splitext(dataset_local_path)[1].lower():
        return None
    dest = os.path.join(work_dir, name)
    try:
        shutil.copyfile(dataset_local_path, dest)
    except OSError:
        return None
    return dest


def execute_python(
    code: str,
    dataset_local_path: str,
    session_id: str,
    charts_dir: str,
    timeout: int = 120,
    dataset_filename: str | None = None,
) -> dict:
    """
    Execute AI-generated Python code safely in a subprocess.

    Returns:
        {
            "success": bool,
            "stdout": str,
            "stderr": str,
            "duration_seconds": float,
            "chart_files": list[str],   # absolute paths of any PNG files written
        }
    """
    os.makedirs(charts_dir, exist_ok=True)
    dataset_copy = _place_dataset_copy(dataset_local_path, dataset_filename, charts_dir)

    # Build the full script with preamble
    preamble = textwrap.dedent(_PREAMBLE_TEMPLATE.format(
        dataset_path=dataset_local_path,
        charts_dir=charts_dir,
        session_id=session_id,
    ))
    full_script = preamble + "\n" + _strip_helper_redefinitions(code)

    # Write to a temp file
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", delete=False, encoding="utf-8"
    ) as f:
        f.write(full_script)
        script_path = f.name

    start = time.time()
    try:
        result = subprocess.run(
            [sys.executable, script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            # Relative paths in generated code resolve inside the session's chart folder,
            # never inside the backend source tree.
            cwd=charts_dir,
        )
        duration = time.time() - start

        # Collect any chart files written during execution (PNGs also from subfolders,
        # e.g. code that saved to "output/charts/x.png" relative to the working dir)
        chart_files = []
        if os.path.isdir(charts_dir):
            chart_files = [
                str(Path(charts_dir) / f)
                for f in os.listdir(charts_dir)
                if f.endswith((".png", ".json"))
            ]
            chart_files += [str(p) for p in Path(charts_dir).rglob("*.png") if p.parent != Path(charts_dir)]
            if dataset_copy:  # a .json dataset copy is not a chart
                chart_files = [f for f in chart_files if os.path.abspath(f) != os.path.abspath(dataset_copy)]

        return {
            "success": result.returncode == 0,
            "stdout": result.stdout[:8000],   # cap at 8KB
            "stderr": result.stderr[:4000] if result.returncode != 0 else "",
            "duration_seconds": round(duration, 2),
            "chart_files": chart_files,
        }

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "stdout": "",
            "stderr": f"Code execution timed out after {timeout} seconds.",
            "duration_seconds": timeout,
            "chart_files": [],
        }
    except Exception as e:
        return {
            "success": False,
            "stdout": "",
            "stderr": str(e),
            "duration_seconds": time.time() - start,
            "chart_files": [],
        }
    finally:
        for path in (script_path, dataset_copy):
            try:
                if path:
                    os.unlink(path)
            except OSError:
                pass
