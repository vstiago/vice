"""Safe read-only Git source retrieval for ``:ViceSnapshot git [ref]`` and ``vice diff --git``.

Enforces strict ref validation (no flag injection, no whitespace/control chars)
and confines file paths inside the discovered Git repository root. Uses
``subprocess.run(..., shell=False)`` with Windows ``CREATE_NO_WINDOW`` flags.

Zero runtime dependencies (Python stdlib only).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from vice_core.process_utils import creation_flags

# Strict allowlist for git refs (branch, tag, commit SHA, HEAD~1, origin/main, HEAD^2).
# Disallows leading '-', whitespace, ':', '..', control chars, and shell metacharacters.
_GIT_REF_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._/@^~-]{0,127}$")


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
    timeout_s = max(0.5, timeout_ms / 1000.0)
    cflags = creation_flags()

    try:
        top_proc = subprocess.run(  # noqa: S603
            [git_exe, "-C", str(parent_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
            creationflags=cflags,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitSourceError(f"Failed to locate Git repository: {exc}") from exc

    if top_proc.returncode != 0 or not top_proc.stdout.strip():
        raise GitSourceError(f"File is not inside a Git repository: {file_path}")

    repo_root = Path(top_proc.stdout.strip()).resolve()
    try:
        rel_posix = target.relative_to(repo_root).as_posix()
    except ValueError as exc:
        raise GitSourceError(
            f"File {file_path} is outside Git repository root {repo_root}"
        ) from exc

    spec = f"{safe_ref}:{rel_posix}"
    try:
        show_proc = subprocess.run(  # noqa: S603
            [git_exe, "-C", str(repo_root), "show", spec],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
            creationflags=cflags,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitSourceError(f"Failed to read {spec} from Git: {exc}") from exc

    if show_proc.returncode != 0:
        err = show_proc.stderr.strip() or f"git show {spec} failed (exit {show_proc.returncode})"
        raise GitSourceError(err)

    return show_proc.stdout, f"git:{safe_ref}"
