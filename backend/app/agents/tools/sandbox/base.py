"""
Sandbox interface for the Code Improvement Studio.

A sandbox executes untrusted code in isolation and returns structured check
results. Implementations:
  - DockerSandbox       — real isolated execution (app/agents/tools/sandbox/docker_sandbox.py)
  - UnavailableSandbox  — used when isolation is not possible; it NEVER runs code and
                          reports execution-dependent checks as "unavailable".
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Protocol


@dataclass
class SandboxJob:
    language: str
    filename: str
    code: str
    module_type: str = "script"
    run_tests: bool = False
    runtime_timeout: int = 60

    def to_dict(self) -> dict:
        return asdict(self)


class SandboxBackend(Protocol):
    name: str

    def availability(self) -> tuple[bool, str]:
        """(available, human-readable reason)."""
        ...

    def manifest(self) -> dict | None:
        """Runtimes, tool versions and installed packages of the sandbox, or None."""
        ...

    def run(self, job: SandboxJob) -> dict:
        """
        Execute the job. Returns:
          {"available": bool, "reason": str|None, "checks": {name: CheckResult},
           "metrics": {...}, "runner_error": str|None, "total_seconds": float}
        """
        ...


def unavailable_result(reason: str) -> dict:
    return {"available": False, "reason": reason, "checks": {}, "metrics": {},
            "runner_error": None, "total_seconds": 0.0}


class UnavailableSandbox:
    name = "unavailable"

    def __init__(self, reason: str = "Sandbox execution is disabled."):
        self.reason = reason

    def availability(self) -> tuple[bool, str]:
        return False, self.reason

    def manifest(self) -> dict | None:
        return None

    def run(self, job: SandboxJob) -> dict:
        return unavailable_result(self.reason)
