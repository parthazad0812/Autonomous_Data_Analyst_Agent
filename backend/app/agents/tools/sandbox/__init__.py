"""Isolated execution backends for the Code Improvement Studio."""

from app.agents.tools.sandbox.base import SandboxBackend, SandboxJob, UnavailableSandbox, unavailable_result
from app.agents.tools.sandbox.docker_sandbox import DockerSandbox

_default = None


def get_default_sandbox():
    """Process-wide sandbox built from settings (Docker, or Unavailable when disabled)."""
    global _default
    if _default is None:
        from app.config import settings
        if not settings.sandbox_enabled:
            _default = UnavailableSandbox("Sandbox execution is disabled (SANDBOX_ENABLED=false).")
        else:
            _default = DockerSandbox(
                image=settings.sandbox_image,
                memory_mb=settings.code_sandbox_memory_mb,
                cpus=settings.code_sandbox_cpus,
                max_concurrent=settings.code_sandbox_max_concurrent,
                runtime_timeout=settings.sandbox_timeout_seconds,
            )
    return _default


__all__ = ["SandboxBackend", "SandboxJob", "UnavailableSandbox", "DockerSandbox",
           "unavailable_result", "get_default_sandbox"]
