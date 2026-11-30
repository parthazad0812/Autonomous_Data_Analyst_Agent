"""Run a command and record its exit code and peak RSS (only child of this process)."""
import json
import resource
import subprocess
import sys

meta_path = sys.argv[1]
cmd = sys.argv[3:]  # argv[2] is "--"
proc = subprocess.run(cmd)
usage = resource.getrusage(resource.RUSAGE_CHILDREN)
with open(meta_path, "w") as f:
    json.dump({"exit_code": proc.returncode, "max_rss_kb": usage.ru_maxrss}, f)
sys.exit(proc.returncode if proc.returncode >= 0 else 128 - proc.returncode)
