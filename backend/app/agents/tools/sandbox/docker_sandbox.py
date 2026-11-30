"""
Docker-based sandbox. Each job runs in a fresh, disposable container:

  --network none                  no network access
  --read-only + --tmpfs /tmp      read-only root filesystem, 256 MB scratch space
  --cap-drop ALL                  no Linux capabilities
  --security-opt no-new-privileges
  --user 65534:65534              unprivileged user (nobody)
  --memory / --memory-swap        hard memory limit, no swap
  --cpus / --pids-limit           CPU and process-count limits

The code is passed on stdin (no host volume mounts). The Docker CLI is invoked via
subprocess, so no extra Python dependency is needed.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
import uuid

from app.agents.tools.sandbox.base import SandboxJob, unavailable_result

logger = logging.getLogger(__name__)

_RESULT_PREFIX = "SANDBOX_RESULT:"


def _parse_result(stdout: str) -> dict | None:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith(_RESULT_PREFIX):
            try:
                return json.loads(line[len(_RESULT_PREFIX):])
            except ValueError:
                return None
    return None


class DockerSandbox:
    name = "docker"

    def __init__(self, image: str, memory_mb: int = 768, cpus: float = 1.0, max_concurrent: int = 2,
                 runtime_timeout: int = 60, docker_bin: str = "docker"):
        self.image = image
        self.memory_mb = memory_mb
        self.cpus = cpus
        self.runtime_timeout = runtime_timeout
        self.docker_bin = docker_bin
        self._slots = threading.BoundedSemaphore(max(1, max_concurrent))
        self._availability: tuple[float, bool, str] | None = None
        self._manifest: dict | None = None
        self._lock = threading.Lock()

    # ── availability ─────────────────────────────────────────────────────────
    def availability(self) -> tuple[bool, str]:
        with self._lock:
            if self._availability and time.time() - self._availability[0] < 60:
                return self._availability[1], self._availability[2]
            ok, reason = self._probe()
            self._availability = (time.time(), ok, reason)
            return ok, reason

    def _probe(self) -> tuple[bool, str]:
        try:
            r = subprocess.run([self.docker_bin, "version", "--format", "{{.Server.Version}}"],
                               capture_output=True, text=True, timeout=15)
        except FileNotFoundError:
            return False, "Docker CLI is not installed on the backend host."
        except subprocess.TimeoutExpired:
            return False, "Docker daemon did not respond."
        if r.returncode != 0:
            return False, "Docker daemon is not running or not reachable from the backend."
        r = subprocess.run([self.docker_bin, "image", "inspect", self.image],
                           capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            return False, (f"Sandbox image '{self.image}' is not built. Build it with: "
                           f"docker build -t {self.image} backend/code_sandbox")
        return True, f"Docker sandbox ({self.image})"

    def manifest(self) -> dict | None:
        if self._manifest is not None:
            return self._manifest
        ok, _ = self.availability()
        if not ok:
            return None
        try:
            r = subprocess.run(self._base_cmd(f"ada-sbx-describe-{uuid.uuid4().hex[:8]}") + ["--describe"],
                               capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
            self._manifest = _parse_result(r.stdout)
        except subprocess.TimeoutExpired:
            self._manifest = None
        return self._manifest

    # ── execution ────────────────────────────────────────────────────────────
    def _base_cmd(self, name: str) -> list[str]:
        mem = f"{self.memory_mb}m"
        return [
            self.docker_bin, "run", "--rm", "-i", "--name", name,
            "--network", "none",
            "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--user", "65534:65534",
            "--memory", mem, "--memory-swap", mem,
            "--cpus", str(self.cpus), "--pids-limit", "256",
            "--ulimit", "nofile=256:256",
            "--label", "ada.sandbox=1",
            self.image,
        ]

    def run(self, job: SandboxJob) -> dict:
        ok, reason = self.availability()
        if not ok:
            return unavailable_result(reason)
        job.runtime_timeout = job.runtime_timeout or self.runtime_timeout
        # Static analysis + runtime + tests share the container; allow generous headroom.
        outer_timeout = job.runtime_timeout + 360
        name = f"ada-sbx-{uuid.uuid4().hex[:12]}"
        with self._slots:
            started = time.time()
            try:
                proc = subprocess.run(
                    self._base_cmd(name), input=json.dumps(job.to_dict()), capture_output=True,
                    text=True, timeout=outer_timeout, encoding="utf-8", errors="replace",
                )
            except subprocess.TimeoutExpired:
                subprocess.run([self.docker_bin, "kill", name], capture_output=True, timeout=30)
                return {
                    "available": True, "reason": None, "metrics": {}, "runner_error": None,
                    "total_seconds": round(time.time() - started, 2),
                    "checks": {"runtime": {
                        "status": "failed", "error_count": None,
                        "summary": f"The sandbox exceeded its overall {outer_timeout}s limit and was killed.",
                        "details": {"timed_out": True, "exit_code": None, "stdout": "", "stderr": ""},
                    }},
                }

        result = _parse_result(proc.stdout)
        if result is None:
            # The container itself failed (e.g. killed by the memory limit before reporting).
            oom = proc.returncode == 137
            logger.warning("sandbox produced no result (exit=%s): %s", proc.returncode, proc.stderr[-500:])
            return {
                "available": True, "reason": None, "metrics": {}, "total_seconds": round(time.time() - started, 2),
                "runner_error": None if oom else f"Sandbox runner failed (exit {proc.returncode}): {proc.stderr[-1000:]}",
                "checks": {"runtime": {
                    "status": "failed", "error_count": None,
                    "summary": "The sandbox was killed by its memory limit." if oom
                    else "The sandbox did not return a result.",
                    "details": {"exit_code": proc.returncode, "killed_signal": 9 if oom else None,
                                "timed_out": False, "stdout": "", "stderr": proc.stderr[-4000:]},
                }},
            }
        result.setdefault("checks", {})
        result.setdefault("metrics", {})
        result["available"] = True
        result["reason"] = None
        return result
