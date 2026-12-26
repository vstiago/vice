"""Safe read-only Git source retrieval for ``:ViceSnapshot git [ref]`` and ``vice diff --git``.

Enforces strict ref validation (no flag injection, no whitespace/control chars)
and confines file paths inside the discovered Git repository root. Uses
:func:`vice_core.runner.run_captured_subprocess` (``shell=False``, capped pipes,
``ProcessTree`` cleanup, Windows ``CREATE_NO_WINDOW``).

Zero runtime dependencies (Python stdlib only).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from vice_core.runner import run_captured_subprocess

# Strict allowlist for git refs (branch, tag, commit SHA, HEAD~1, origin/main, HEAD^2).
# Disallows leading '-', whitespace, ':', '..', control chars, and shell metacharacters.
_GIT_REF_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._/@^~-]{0,127}$")
_MAX_GIT_TOPLEVEL_BYTES = 64 * 1024
_MAX_GIT_STDOUT_BYTES = 16 * 1024 * 1024
_MAX_GIT_STDERR_BYTES = 1 * 1024 * 1024


class GitSourceError(ValueError):
    """Raised when a Git ref is invalid or a historical file cannot be retrieved."""


def validate_git_ref(ref: str) -> str:
    """Validate and return a safe Git ref string (rejects flag injection & invalid refs)."""
    cleaned = ref.strip()
    if not cleaned:
        raise GitSourceError("Git ref must not be empty.")
    if cleaned.startswith("-") or ".." in cleaned or "@{" in cleaned or cleaned.endswith("."):
        raise GitSourceError(f"Unsafe or unsupported Git ref: {ref!r}")
    if _GIT_REF_RE.fullmatch(cleaned) is None:
        raise GitSourceError(f"Invalid Git ref: {ref!r}")
    return cleaned


def read_file_at_git_ref(
    file_path: str | Path,
    ref: str = "HEAD",
    *,
    timeout_ms: int = 5_000,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
) -> tuple[str, str]:
    """Read ``file_path`` as it existed at ``ref`` in its enclosing Git repository.

    Returns ``(source_text, label)`` where ``label`` is ``f"git:{ref}"``.
    """
    safe_ref = validate_git_ref(ref)
    git_exe = shutil.which("git")
    if git_exe is None:
        raise GitSourceError("`git` executable not found on PATH.")

    target = Path(file_path).resolve()
    parent_dir = target.parent if target.parent.is_dir() else Path.cwd()
    effective_timeout_ms = max(500, timeout_ms)

    top_res = run_captured_subprocess(
        [
            git_exe,
            "-C",
            str(parent_dir),
            "-c",
            "core.fsmonitor=false",
            "rev-parse",
            "--show-toplevel",
        ],
        timeout_ms=effective_timeout_ms,
        max_output_bytes=_MAX_GIT_TOPLEVEL_BYTES,
        max_stderr_bytes=_MAX_GIT_STDERR_BYTES,
        cancel_event=cancel_event,
        on_process_start=on_process_start,
    )
    if top_res.cancelled:
        raise GitSourceError("Git snapshot cancelled")
    if top_res.not_found or top_res.error:
        raise GitSourceError(f"Failed to locate Git repository: {top_res.error}")
    if top_res.timed_out:
        raise GitSourceError(
            f"Failed to locate Git repository: timed out after {effective_timeout_ms}ms"
        )
    if top_res.stdout_truncated:
        raise GitSourceError("Git repository root output exceeded size limit")

    top_stdout = top_res.stdout_text
    if top_res.exit_code != 0 or not top_stdout.strip():
        raise GitSourceError(f"File is not inside a Git repository: {file_path}")

    repo_root = Path(top_stdout.strip()).resolve()
    try:
        rel_posix = target.relative_to(repo_root).as_posix()
    except ValueError as exc:
        raise GitSourceError(
            f"File {file_path} is outside Git repository root {repo_root}"
        ) from exc

    spec = f"{safe_ref}:{rel_posix}"
    show_res = run_captured_subprocess(
        [
            git_exe,
            "-C",
            str(repo_root),
            "-c",
            "core.fsmonitor=false",
            "show",
            "--no-textconv",
            spec,
        ],
        timeout_ms=effective_timeout_ms,
        max_output_bytes=_MAX_GIT_STDOUT_BYTES,
        max_stderr_bytes=_MAX_GIT_STDERR_BYTES,
        cancel_event=cancel_event,
        on_process_start=on_process_start,
    )
    if show_res.cancelled:
        raise GitSourceError("Git snapshot cancelled")
    if show_res.not_found or show_res.error:
        raise GitSourceError(f"Failed to read {spec} from Git: {show_res.error}")
    if show_res.timed_out:
        raise GitSourceError(
            f"Failed to read {spec} from Git: timed out after {effective_timeout_ms}ms"
        )
    if show_res.stdout_truncated:
        raise GitSourceError(f"Git output for {spec} exceeded {_MAX_GIT_STDOUT_BYTES} byte limit")

    if show_res.exit_code != 0:
        err = show_res.stderr_text.strip() or f"git show {spec} failed (exit {show_res.exit_code})"
        raise GitSourceError(err)

    return show_res.stdout_text, f"git:{safe_ref}"
