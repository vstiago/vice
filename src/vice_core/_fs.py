"""Shared workspace path confinement and no-follow regular-file readers.

Stdlib only; cross-platform (Linux, macOS, Windows).
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from pathlib import Path
from typing import Literal

ConfinementReason = Literal[
    "invalid",
    "escape",
    "not_accessible",
    "symlink",
    "not_regular",
    "too_large",
    "changed",
]


class PathConfinementError(ValueError):
    """Typed error raised when a path fails confinement or no-follow file checks."""

    def __init__(self, reason: ConfinementReason, message: str) -> None:
        super().__init__(message)
        self.reason: ConfinementReason = reason


def is_symlink_path(path: Path) -> bool:
    """True if the final component of ``path`` is a symbolic link (``lstat``)."""
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode)
    except OSError:
        return False


def confine_regular_file(
    raw_path: str | Path,
    workspace_root: str | Path | None,
    *,
    max_bytes: int | None = None,
) -> tuple[Path, os.stat_result]:
    """Validate that ``raw_path`` is a regular, non-symlink file inside ``workspace_root``.

    Uses symlinked-parent-safe confinement: resolves ``workspace_root`` and the
    candidate's parent directory, verifies containment lexically, checks the leaf
    with ``os.lstat`` (rejecting symlinks and non-regular files), and verifies the
    fully resolved path stays inside ``workspace_root``.
    """
    raw_str = str(raw_path)
    if not raw_str or not raw_str.strip() or "\x00" in raw_str:
        raise PathConfinementError("invalid", f"Invalid path: {raw_path!r}")
    root = Path(workspace_root).resolve() if workspace_root is not None else None
    cand = Path(raw_str)
    if not cand.is_absolute() and root is not None:
        cand = root / cand
    if cand.name in ("", ".", ".."):
        if root is not None:
            raise PathConfinementError("escape", f"Path escapes workspace root: {raw_path}")
        raise PathConfinementError("not_regular", f"Path is not a regular file: {raw_path}")
    try:
        parent_resolved = cand.parent.resolve()
    except (OSError, RuntimeError) as exc:
        raise PathConfinementError("not_accessible", f"Path is not accessible: {raw_path}") from exc
    if root is not None and not parent_resolved.is_relative_to(root):
        raise PathConfinementError("escape", f"Path escapes workspace root: {raw_path}")
    leaf = parent_resolved / cand.name
    if root is not None and not leaf.is_relative_to(root):
        raise PathConfinementError("escape", f"Path escapes workspace root: {raw_path}")
    try:
        st = os.lstat(leaf)
    except OSError as exc:
        raise PathConfinementError("not_accessible", f"Path is not accessible: {raw_path}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise PathConfinementError("symlink", f"Symlinked path disallowed: {raw_path}")
    if not stat.S_ISREG(st.st_mode):
        raise PathConfinementError("not_regular", f"Path is not a regular file: {raw_path}")
    try:
        resolved = leaf.resolve()
    except (OSError, RuntimeError) as exc:
        raise PathConfinementError("not_accessible", f"Path is not accessible: {raw_path}") from exc
    if root is not None and not resolved.is_relative_to(root):
        raise PathConfinementError("escape", f"Path escapes workspace root: {raw_path}")
    if max_bytes is not None and st.st_size > max_bytes:
        raise PathConfinementError(
            "too_large",
            f"File exceeds {max_bytes} byte limit ({st.st_size} bytes): {raw_path}",
        )
    return resolved, st


def _open_regular_file_nofollow(path: Path, *, max_bytes: int | None) -> tuple[int, os.stat_result]:
    """Open ``path`` safely with ``O_NOFOLLOW`` and verify it matches ``lstat``."""
    try:
        lst = os.lstat(path)
    except OSError as exc:
        raise PathConfinementError("not_accessible", f"File not accessible: {path.name}") from exc
    if stat.S_ISLNK(lst.st_mode):
        raise PathConfinementError("symlink", f"Symlinked file disallowed: {path.name}")
    if not stat.S_ISREG(lst.st_mode):
        raise PathConfinementError("not_regular", f"Not a regular file: {path.name}")
    if max_bytes is not None and lst.st_size > max_bytes:
        raise PathConfinementError(
            "too_large",
            f"File exceeds {max_bytes} byte limit ({lst.st_size} bytes): {path.name}",
        )
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PathConfinementError(
                "symlink", f"Symlinked file disallowed: {path.name}"
            ) from exc
        raise PathConfinementError(
            "not_accessible", f"File not readable (symlink or OS error): {path.name}"
        ) from exc
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise PathConfinementError("not_regular", f"Not a regular file: {path.name}")
        if (lst.st_ino or fst.st_ino) and (lst.st_ino, lst.st_dev) != (fst.st_ino, fst.st_dev):
            raise PathConfinementError("changed", f"File changed while opening: {path.name}")
        if max_bytes is not None and fst.st_size > max_bytes:
            raise PathConfinementError(
                "too_large",
                f"File exceeds {max_bytes} byte limit ({fst.st_size} bytes): {path.name}",
            )
    except BaseException:
        os.close(fd)
        raise
    return fd, fst


def read_regular_file_nofollow_strict(path: Path, *, max_bytes: int) -> bytes:
    """Read ``path`` as a regular, non-symlink file of at most ``max_bytes``.

    The final component is checked with ``lstat`` and opened with ``O_NOFOLLOW``
    (and ``O_BINARY`` on Windows) where the platform provides it; the opened
    descriptor must be the same regular file ``(st_ino, st_dev)`` that was
    ``lstat``-ed. Raises :class:`PathConfinementError` on failure.
    """
    fd, _fst = _open_regular_file_nofollow(path, max_bytes=max_bytes)
    try:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, max(1, max_bytes - total + 1)))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise PathConfinementError(
                    "too_large",
                    f"File exceeds {max_bytes} byte limit: {path.name}",
                )
            chunks.append(chunk)
        return b"".join(chunks)
    except PathConfinementError:
        raise
    except OSError as exc:
        raise PathConfinementError("not_accessible", f"Error reading file: {path.name}") from exc
    finally:
        os.close(fd)


def sha256_regular_file_nofollow(path: Path, *, max_bytes: int | None = None) -> str:
    """Stream-hash ``path`` with SHA-256 via a single ``O_NOFOLLOW`` file descriptor.

    Avoids buffering large files (e.g. ``compile_commands.json``) in memory while
    still rejecting symlinks, non-regular files, inode swaps, and oversized inputs.
    """
    fd, _fst = _open_regular_file_nofollow(path, max_bytes=max_bytes)
    h = hashlib.sha256()
    try:
        total = 0
        while True:
            read_sz = 65536 if max_bytes is None else min(65536, max(1, max_bytes - total + 1))
            chunk = os.read(fd, read_sz)
            if not chunk:
                break
            total += len(chunk)
            if max_bytes is not None and total > max_bytes:
                raise PathConfinementError(
                    "too_large",
                    f"File exceeds {max_bytes} byte limit: {path.name}",
                )
            h.update(chunk)
        return h.hexdigest()
    except PathConfinementError:
        raise
    except OSError as exc:
        raise PathConfinementError("not_accessible", f"Error reading file: {path.name}") from exc
    finally:
        os.close(fd)


def read_regular_file_nofollow(path: Path, *, max_bytes: int) -> bytes | None:
    """Read ``path`` only if it is a regular, non-symlinked file of at most ``max_bytes``.

    On Windows (no ``O_NOFOLLOW``) the ``lstat`` check rejects symlinks; directory
    junctions above the file are resolved like any other parent directory.
    Returns ``None`` on any error.
    """
    try:
        return read_regular_file_nofollow_strict(path, max_bytes=max_bytes)
    except PathConfinementError:
        return None
