"""User configuration, project `.vice.toml`, and workspace trust security model.

Security boundary (non-negotiable):
- Custom compiler executables and command templates are loaded EXCLUSIVELY from
  user-owned ``compilers.toml`` (``~/.config/vice/compilers.toml`` or
  ``%APPDATA%\\vice\\compilers.toml``).
- Project-local ``.vice.toml`` files can NEVER define compilers/executables;
  even project flags require explicit workspace trust keyed by canonical path
  and SHA-256 content hash.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeVar, cast

from vice_core.schema import VALID_INPUT_MODES, VALID_OUTPUT_MODES, InputMode, OutputMode

ParserPreset = Literal["gas", "llvm-ir", "passthrough"]
VALID_PARSER_PRESETS: frozenset[str] = frozenset({"gas", "llvm-ir", "passthrough"})


class SecurityBoundaryError(ValueError):
    """Raised when an untrusted or project-scoped file attempts forbidden config."""


@dataclass(frozen=True)
class CustomCompilerConfig:
    """Declarative compiler definition loaded ONLY from user-owned ``compilers.toml``."""

    id: str
    name: str
    executable: str
    args: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    input_mode: InputMode = "stdin"
    output_mode: OutputMode = "stdout"
    parser: ParserPreset = "gas"
    temp_suffix: str = ".c"
    target: str = ""
    #: Opt-in allowlist for flags from untrusted callers (MCP). ``None`` = reject all.
    mcp_allowed_args: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ProjectConfig:
    """Safe project-level defaults loaded from a TRUSTED repository ``.vice.toml``."""

    default_compiler: str | None = None
    flags: tuple[str, ...] = ()
    source_file: Path | None = None


def default_user_config_dir() -> Path:
    """Return user-owned config directory for ``compilers.toml``."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "vice"
        return Path.home() / "AppData" / "Roaming" / "vice"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "vice"
    return Path.home() / ".config" / "vice"


def default_user_state_dir() -> Path:
    """Return user-owned state directory for ``trust.json``."""
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local) / "vice"
        return Path.home() / "AppData" / "Local" / "vice"
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg:
        return Path(xdg) / "vice"
    return Path.home() / ".local" / "state" / "vice"


def bytes_sha256(data: bytes) -> str:
    """Compute SHA-256 hex digest of an in-memory byte buffer."""
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file's bytes."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_symlink_path(path: Path) -> bool:
    """True if the final component of ``path`` is a symbolic link (``lstat``)."""
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode)
    except OSError:
        return False


def read_regular_file_nofollow(path: Path, *, max_bytes: int) -> bytes | None:
    """Read ``path`` only if it is a regular, non-symlinked file of at most ``max_bytes``.

    The final component is checked with ``lstat`` and opened with ``O_NOFOLLOW``
    where the platform provides it; the opened descriptor must be the same file
    that was ``lstat``-ed, so it cannot be swapped for a link in between. On
    Windows (no ``O_NOFOLLOW``) the ``lstat`` check rejects symlinks; directory
    junctions above the file are resolved like any other parent directory.
    Returns ``None`` on any error.
    """
    try:
        lst = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(lst.st_mode) or lst.st_size > max_bytes:
        return None
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            return None
        if lst.st_ino and fst.st_ino and (lst.st_ino, lst.st_dev) != (fst.st_ino, fst.st_dev):
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def canonical_key(path: Path) -> str:
    """Canonical path string for stable cross-platform trust map keys."""
    resolved = str(path.resolve())
    if sys.platform == "win32":
        return resolved.lower()
    return resolved


_T = TypeVar("_T")

# Budget for retrying transient Windows sharing violations on trust.json I/O.
_TRUST_IO_RETRY_INITIAL_S = 0.005
_TRUST_IO_RETRY_BUDGET_S = 2.0
# Budget for acquiring the cross-process trust-store lock on Windows.
_TRUST_LOCK_TIMEOUT_S = 30.0

_PROCESS_LOCKS: dict[str, threading.Lock] = {}
_PROCESS_LOCKS_GUARD = threading.Lock()


def _process_lock_for(lock_path: Path) -> threading.Lock:
    """Return the process-wide :class:`threading.Lock` guarding ``lock_path``."""
    key = os.path.normcase(os.path.abspath(lock_path))
    with _PROCESS_LOCKS_GUARD:
        lock = _PROCESS_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PROCESS_LOCKS[key] = lock
        return lock


def _msvcrt_lock_with_backoff(fileno: int, seek: Callable[[int], object]) -> None:
    """Acquire a 1-byte ``msvcrt`` lock by polling ``LK_NBLCK`` with short backoff.

    ``msvcrt.LK_LOCK`` sleeps a full second between its 10 internal retries and
    then raises ``OSError``; polling ``LK_NBLCK`` reacts within milliseconds and
    honors a longer overall budget for slow cross-process holders.
    """
    if sys.platform != "win32":  # pragma: no cover - Windows-only helper
        raise RuntimeError("_msvcrt_lock_with_backoff is Windows-only")
    import msvcrt

    delay = 0.002
    deadline = time.monotonic() + _TRUST_LOCK_TIMEOUT_S
    while True:
        seek(0)
        try:
            msvcrt.locking(fileno, msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.05)


def _retry_transient_oserror(func: Callable[[], _T]) -> _T:
    """Run ``func`` retrying transient Windows sharing violations with short backoff.

    On Windows, antivirus scanners, the search indexer, or a concurrent reader can
    briefly hold ``trust.json`` open, making ``open()``/``os.replace()`` fail with
    ``PermissionError`` (sharing violation). Those are transient and must not be
    mistaken for a missing/empty store. POSIX never hits this path in practice.
    """
    delay = _TRUST_IO_RETRY_INITIAL_S
    deadline = time.monotonic() + _TRUST_IO_RETRY_BUDGET_S
    while True:
        try:
            return func()
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.1)


class WorkspaceTrustStore:
    """Persistent allow-list mapping canonical config file path -> trusted SHA-256 hash."""

    def __init__(self, store_path: Path | None = None) -> None:
        self._path = store_path or (default_user_state_dir() / "trust.json")

    @property
    def path(self) -> Path:
        return self._path

    def _load(self, *, strict: bool = False) -> dict[str, str]:
        """Load the allow-list.

        Non-strict loads (read-only queries) fail closed to ``{}``. Strict loads are
        used inside read-modify-write cycles: an existing but unreadable store raises
        instead of returning ``{}``, so a transient read failure can never cause
        ``_save()`` to silently drop previously trusted entries.
        """
        if not self._path.is_file():
            return {}
        try:
            text = _retry_transient_oserror(lambda: self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except OSError:
            if strict:
                raise
            return {}
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v) for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)}

    def _save(self, entries: dict[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(entries, indent=2, sort_keys=True) + "\n"
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._path.parent,
                prefix=".trust_",
                suffix=".tmp",
                delete=False,
            ) as fh:
                tmp_path = Path(fh.name)
                fh.write(payload)
                fh.flush()
            src = tmp_path
            _retry_transient_oserror(lambda: os.replace(src, self._path))
        finally:
            if tmp_path is not None and tmp_path.exists():
                with contextlib.suppress(OSError):
                    tmp_path.unlink()

    def read_trusted_bytes(
        self, config_file: Path, *, max_bytes: int = 8 * 1024 * 1024
    ) -> bytes | None:
        """Read ``config_file`` once and return its exact bytes ONLY if its SHA-256 is trusted.

        Eliminates TOCTOU windows between trust verification and parsing. Symlinked
        files are refused (see :func:`read_regular_file_nofollow`), so a repository
        cannot borrow the trust of a config file that lives elsewhere.
        """
        entries = self._load()
        expected = entries.get(canonical_key(config_file))
        if not expected:
            return None
        data = read_regular_file_nofollow(config_file, max_bytes=max_bytes)
        if data is None or bytes_sha256(data) != expected:
            return None
        return data

    def is_trusted(self, config_file: Path) -> bool:
        """Return True iff ``config_file`` exists and its exact SHA-256 hash is trusted."""
        return self.read_trusted_bytes(config_file) is not None

    def trusted_digest(self, config_file: Path) -> str | None:
        """Return the recorded trusted SHA-256 for ``config_file`` (without reading it)."""
        return self._load().get(canonical_key(config_file))

    @contextlib.contextmanager
    def _file_lock(self) -> Iterator[None]:
        """Acquire an exclusive lock around trust-store read-modify-write.

        Two layers:

        * A process-local :class:`threading.Lock` (shared by every store instance
          pointing at the same file) serializes threads cheaply. Without it, threads
          in one process contend on the OS file lock, and on Windows
          ``msvcrt.LK_LOCK`` polls only once per second (giving up with ``OSError``
          after 10 attempts), which made concurrent ``trust()`` calls slow and flaky.
        * An OS file lock (``fcntl.flock`` / ``msvcrt.locking``) serializes processes.
          On Windows we poll ``LK_NBLCK`` with short backoff instead of ``LK_LOCK``.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        with _process_lock_for(lock_path), lock_path.open("a+b") as lock_fh:
            if sys.platform == "win32":
                import msvcrt

                lock_fh.seek(0)
                if lock_fh.tell() == 0 and lock_path.stat().st_size == 0:
                    lock_fh.write(b"\0")
                    lock_fh.flush()
                _msvcrt_lock_with_backoff(lock_fh.fileno(), lock_fh.seek)
                try:
                    yield
                finally:
                    lock_fh.seek(0)
                    with contextlib.suppress(OSError):
                        msvcrt.locking(lock_fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    with contextlib.suppress(OSError):
                        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def trust(self, config_file: Path) -> str:
        """Record ``config_file``'s current SHA-256 hash as trusted and return the digest."""
        if is_symlink_path(config_file):
            raise SecurityBoundaryError(
                f"Refusing to trust a symlinked config file: {config_file} "
                "(trust the real file instead)"
            )
        if not config_file.is_file():
            raise FileNotFoundError(f"Cannot trust missing file: {config_file}")
        digest = file_sha256(config_file)
        with self._file_lock():
            entries = self._load(strict=True)
            entries[canonical_key(config_file)] = digest
            self._save(entries)
        return digest

    def revoke(self, config_file: Path) -> bool:
        """Remove ``config_file`` from the trust allow-list."""
        with self._file_lock():
            entries = self._load(strict=True)
            key = canonical_key(config_file)
            if key not in entries:
                return False
            del entries[key]
            self._save(entries)
        return True

    def list_trusted(self) -> dict[str, str]:
        return self._load()


def load_user_compilers(config_path: Path | None = None) -> list[CustomCompilerConfig]:
    """Load user-defined compilers from user-owned ``compilers.toml``."""
    path = config_path or (default_user_config_dir() / "compilers.toml")
    if not path.is_file():
        return []

    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    compilers_table = raw.get("compilers", {})
    if not isinstance(compilers_table, dict):
        raise ValueError("[compilers] in compilers.toml must be a table")

    out: list[CustomCompilerConfig] = []
    for comp_id, entry in compilers_table.items():
        if not isinstance(entry, dict):
            raise ValueError(f"[compilers.{comp_id}] must be a table")
        exe = entry.get("executable")
        if not isinstance(exe, str) or not exe.strip():
            raise ValueError(f"[compilers.{comp_id}].executable must be a non-empty string")
        name = entry.get("name", comp_id)
        if not isinstance(name, str):
            raise ValueError(f"[compilers.{comp_id}].name must be a string")

        args_raw = entry.get("args", [])
        if not isinstance(args_raw, list) or not all(isinstance(a, str) for a in args_raw):
            raise ValueError(f"[compilers.{comp_id}].args must be a list of strings")

        langs_raw = entry.get("languages", [])
        if not isinstance(langs_raw, list) or not all(isinstance(lang, str) for lang in langs_raw):
            raise ValueError(f"[compilers.{comp_id}].languages must be a list of strings")

        in_mode = entry.get("input_mode", "stdin")
        if in_mode not in VALID_INPUT_MODES:
            raise ValueError(f"[compilers.{comp_id}].input_mode invalid: {in_mode!r}")

        out_mode = entry.get("output_mode", "stdout")
        if out_mode not in VALID_OUTPUT_MODES:
            raise ValueError(f"[compilers.{comp_id}].output_mode invalid: {out_mode!r}")

        parser = entry.get("parser", "gas")
        if parser not in VALID_PARSER_PRESETS:
            raise ValueError(f"[compilers.{comp_id}].parser invalid: {parser!r}")

        temp_suffix = entry.get("temp_suffix", ".c")
        if not isinstance(temp_suffix, str):
            raise ValueError(f"[compilers.{comp_id}].temp_suffix must be a string")

        target = entry.get("target", "")
        if not isinstance(target, str):
            raise ValueError(f"[compilers.{comp_id}].target must be a string")

        mcp_allowed_raw = entry.get("mcp_allowed_args")
        if mcp_allowed_raw is not None and (
            not isinstance(mcp_allowed_raw, list)
            or not all(isinstance(a, str) and a.strip("*") for a in mcp_allowed_raw)
        ):
            raise ValueError(
                f"[compilers.{comp_id}].mcp_allowed_args must be a list of non-empty strings"
            )

        out.append(
            CustomCompilerConfig(
                id=str(comp_id),
                name=name,
                executable=exe,
                args=tuple(args_raw),
                languages=tuple(lang.lower() for lang in langs_raw),
                input_mode=cast(InputMode, in_mode),
                output_mode=cast(OutputMode, out_mode),
                parser=cast(ParserPreset, parser),
                temp_suffix=temp_suffix,
                target=target,
                mcp_allowed_args=(tuple(mcp_allowed_raw) if mcp_allowed_raw is not None else None),
            )
        )
    return out


def find_project_config_file(start_dir: Path) -> Path | None:
    """Walk upward from ``start_dir`` to locate the nearest ``.vice.toml``."""
    cur = start_dir.resolve()
    if cur.is_file():
        cur = cur.parent
    for parent in (cur, *cur.parents):
        candidate = parent / ".vice.toml"
        if candidate.is_file():
            return candidate
    return None


@dataclass(frozen=True)
class MatrixPresetConfig:
    """User-owned ``[[matrix]]`` preset loaded strictly from ``compilers.toml``."""

    name: str
    compilers: tuple[str, ...]
    extra_args: tuple[str, ...] = ()


def load_user_matrix_presets(config_path: Path | None = None) -> list[MatrixPresetConfig]:
    """Load ``[[matrix]]`` presets from user-owned ``compilers.toml``."""
    path = config_path or (default_user_config_dir() / "compilers.toml")
    if not path.is_file():
        return []
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = raw.get("matrix", [])
    if not isinstance(entries, list):
        raise ValueError("[[matrix]] in compilers.toml must be an array of tables")
    out: list[MatrixPresetConfig] = []
    for idx, item in enumerate(entries):
        if not isinstance(item, dict):
            raise ValueError(f"[[matrix]][{idx}] must be a table")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"[[matrix]][{idx}].name must be a non-empty string")
        comps = item.get("compilers")
        if (
            not isinstance(comps, list)
            or not comps
            or not all(isinstance(c, str) and c.strip() for c in comps)
        ):
            raise ValueError(f"[[matrix]][{idx}].compilers must be a non-empty list of strings")
        args_raw = item.get("args", [])
        if not isinstance(args_raw, list) or not all(isinstance(a, str) for a in args_raw):
            raise ValueError(f"[[matrix]][{idx}].args must be a list of strings")
        out.append(
            MatrixPresetConfig(
                name=name.strip(),
                compilers=tuple(c.strip() for c in comps),
                extra_args=tuple(args_raw),
            )
        )
    return out


def load_project_config(
    start_dir: Path,
    *,
    trust_store: WorkspaceTrustStore | None = None,
) -> tuple[ProjectConfig | None, Path | None]:
    """Load nearest ``.vice.toml`` ONLY if trusted.

    Returns ``(config, untrusted_path)``. If a ``.vice.toml`` exists but is NOT
    trusted, returns ``(None, path)`` so callers can prompt ``:ViceTrust``.
    Raises :class:`SecurityBoundaryError` if a project ``.vice.toml`` attempts
    to define custom compilers/executables.
    """
    cfg_path = find_project_config_file(start_dir)
    if cfg_path is None:
        return None, None

    store = trust_store or WorkspaceTrustStore()
    trusted_bytes = store.read_trusted_bytes(cfg_path)
    if trusted_bytes is None:
        return None, cfg_path

    raw = tomllib.loads(trusted_bytes.decode("utf-8"))

    # Hard security boundary: repository .vice.toml may NEVER define compilers or executables.
    forbidden_keys = {
        "compilers",
        "compiler_command",
        "executable",
        "command",
        "commands",
        "matrix",
    }
    present_forbidden = forbidden_keys.intersection(raw.keys())
    if present_forbidden:
        names = ", ".join(sorted(present_forbidden))
        raise SecurityBoundaryError(
            f"Project .vice.toml cannot define custom compilers or executables ({names}); "
            "move compiler definitions to user-owned compilers.toml."
        )

    default_compiler = raw.get("default_compiler")
    if default_compiler is not None and not isinstance(default_compiler, str):
        raise ValueError(".vice.toml default_compiler must be a string")

    flags_raw = raw.get("flags", [])
    if not isinstance(flags_raw, list) or not all(isinstance(f, str) for f in flags_raw):
        raise ValueError(".vice.toml flags must be a list of strings")

    return (
        ProjectConfig(
            default_compiler=default_compiler,
            flags=tuple(flags_raw),
            source_file=cfg_path,
        ),
        None,
    )
