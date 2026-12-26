"""Trust-gated ``compile_commands.json`` loader, flag sanitizer, and cache.

Key guarantees:
- NEVER applies POSIX ``shlex.split(..., posix=True)`` to Windows paths (which
  would strip backslashes from ``-IC:\\proj\\inc``).
- Expands ``@response.rsp`` files safely relative to entry ``directory``.
- Drops code-loading / output-redirecting flags (``-fplugin``, ``-B``, ``-specs``,
  ``--config``, ``-wrapper``, ``--output``; see ``flag_policy.GNU_CC_PROJECT_DENIED``).
- Strips build-only / assembly-breaking flags (``-c``, ``-o``, ``-MF/-MD/-MMD``,
  ``-flto``, ``-Werror``, ``-g0``, ``-save-temps``).
- Caches parsed compilation databases by ``(canonical_path, st_mtime_ns, st_size)``
  plus the trusted digest, so unchanged databases are not re-read or re-hashed.
- Enforces :class:`WorkspaceTrustStore` before returning flags.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vice_core.config import WorkspaceTrustStore, canonical_key, is_symlink_path
from vice_core.flag_policy import GNU_CC_PROJECT_DENIED, match_denied_flag

MAX_RSP_BYTES: int = 1 * 1024 * 1024
MAX_DB_CACHE_ENTRIES: int = 64
MAX_DB_CACHE_BYTES: int = 64 * 1024 * 1024
#: Upper bound for a trusted ``compile_commands.json`` (large monorepo DBs are legitimate).
MAX_DB_BYTES: int = 256 * 1024 * 1024


class CompileDbTooLargeError(ValueError):
    """Raised when a ``compile_commands.json`` exceeds :data:`MAX_DB_BYTES`."""

    def __init__(self, db_path: Path, size: int) -> None:
        self.db_path = db_path
        self.size = size
        super().__init__(
            f"compile_commands.json too large ({size / (1024 * 1024):.1f} MiB > "
            f"{MAX_DB_BYTES // (1024 * 1024)} MiB limit): {db_path}"
        )


# Flags that take a separate argument whose value must NOT be mistaken for a source file.
_KEEP_FLAGS_WITH_ARG: frozenset[str] = frozenset(
    {
        "-I",
        "-isystem",
        "-iquote",
        "-include",
        "-imacros",
        "-D",
        "-U",
        "-x",
        "-target",
        "-arch",
        "-sysroot",
        "--sysroot",
        "-isysroot",
        "-F",
    }
)

# Flags taking a single separate argument that must be removed for assembly output.
_FLAGS_WITH_ARG: frozenset[str] = frozenset(
    {
        "-o",
        "-MF",
        "-MT",
        "-MQ",
        "-MJ",
        "-serialize-diagnostics",
    }
)

# Standalone flags that must be removed.
_STANDALONE_STRIP_FLAGS: frozenset[str] = frozenset(
    {
        "-c",
        "-S",
        "-E",
        "-M",
        "-MM",
        "-MD",
        "-MMD",
        "-MP",
        "-MG",
        "-flto",
        "-Werror",
        "-g0",
        "-save-temps",
        "-fcolor-diagnostics",
        "-fno-diagnostics-color",
    }
)

# Prefixes for attached-value flags to strip.
_STRIP_PREFIXES: tuple[str, ...] = (
    "-flto=",
    "-Werror=",
    "-save-temps=",
    "-fdiagnostics-color=",
    "-MF",
    "-MT",
    "-MQ",
)


@dataclass(frozen=True)
class CompileDbMatch:
    """Sanitized compiler flags and working directory for one translation unit."""

    directory: str
    args: tuple[str, ...]
    db_path: Path


@dataclass
class _CachedDb:
    mtime_ns: int
    size: int
    content_hash: str
    entries_by_file: dict[str, dict[str, Any]]


_DB_CACHE: OrderedDict[str, _CachedDb] = OrderedDict()
_DB_CACHE_BYTES: int = 0
_DB_CACHE_LOCK = threading.Lock()


def _evict_db_cache_locked() -> None:
    global _DB_CACHE_BYTES
    while _DB_CACHE and (
        len(_DB_CACHE) > MAX_DB_CACHE_ENTRIES or _DB_CACHE_BYTES > MAX_DB_CACHE_BYTES
    ):
        _k, evicted = _DB_CACHE.popitem(last=False)
        _DB_CACHE_BYTES = max(0, _DB_CACHE_BYTES - evicted.size)


def clear_compile_db_cache() -> None:
    """Clear the in-memory ``compile_commands.json`` cache (useful for tests)."""
    global _DB_CACHE_BYTES
    with _DB_CACHE_LOCK:
        _DB_CACHE.clear()
        _DB_CACHE_BYTES = 0


def _split_windows_command_line(cmd: str) -> list[str]:
    """Tokenize a Windows command string preserving path backslashes (MSVCRT rules)."""
    tokens: list[str] = []
    current: list[str] = []
    in_quotes = False
    i = 0
    n = len(cmd)

    while i < n:
        ch = cmd[i]
        if ch.isspace() and not in_quotes:
            if current:
                tokens.append("".join(current))
                current = []
            i += 1
            continue

        if ch == "\\":
            bs_count = 0
            while i < n and cmd[i] == "\\":
                bs_count += 1
                i += 1
            if i < n and cmd[i] == '"':
                current.append("\\" * (bs_count // 2))
                if bs_count % 2 == 1:
                    current.append('"')
                else:
                    in_quotes = not in_quotes
                i += 1
            else:
                current.append("\\" * bs_count)
            continue

        if ch == '"':
            if in_quotes and i + 1 < n and cmd[i + 1] == '"':
                current.append('"')
                i += 2
            else:
                in_quotes = not in_quotes
                i += 1
            continue

        current.append(ch)
        i += 1

    if current:
        tokens.append("".join(current))
    return tokens


def split_command_line(cmd: str, *, is_windows: bool | None = None) -> list[str]:
    """Split a compilation command string safely for the target OS."""
    use_win = (sys.platform == "win32") if is_windows is None else is_windows
    if use_win:
        return _split_windows_command_line(cmd)
    return shlex.split(cmd, posix=True)


def _is_within_any_root(candidate: Path, roots: tuple[Path, ...]) -> bool:
    try:
        resolved = candidate.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
            return True
        except ValueError:
            continue
        except OSError:
            continue
    return False


def _expand_response_files(
    tokens: list[str],
    directory: Path,
    *,
    is_windows: bool | None = None,
    trust_store: WorkspaceTrustStore | None = None,
    allowed_roots: tuple[Path, ...] | None = None,
    untrusted_out: list[Path] | None = None,
    depth: int = 0,
) -> list[str]:
    if depth > 4:
        return [tok for tok in tokens if not (tok.startswith("@") and len(tok) > 1)]
    roots = allowed_roots if allowed_roots is not None else (directory,)
    expanded: list[str] = []
    for tok in tokens:
        if tok.startswith("@") and len(tok) > 1:
            rsp_raw = tok[1:]
            rsp_path = Path(rsp_raw)
            if not rsp_path.is_absolute():
                rsp_path = directory / rsp_path
            # Security: block path traversal outside allowed project/build roots.
            if not _is_within_any_root(rsp_path, roots):
                if untrusted_out is not None:
                    untrusted_out.append(rsp_path)
                continue
            if not rsp_path.is_file():
                continue
            if trust_store is not None:
                trusted_bytes = trust_store.read_trusted_bytes(rsp_path, max_bytes=MAX_RSP_BYTES)
                if trusted_bytes is None:
                    if untrusted_out is not None:
                        untrusted_out.append(rsp_path.resolve())
                    continue
                content = trusted_bytes.decode("utf-8", errors="replace")
            else:
                try:
                    if rsp_path.stat().st_size > MAX_RSP_BYTES:
                        continue
                    content = rsp_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
            sub_tokens = split_command_line(content, is_windows=is_windows)
            expanded.extend(
                _expand_response_files(
                    sub_tokens,
                    directory,
                    is_windows=is_windows,
                    trust_store=trust_store,
                    allowed_roots=roots,
                    untrusted_out=untrusted_out,
                    depth=depth + 1,
                )
            )
            continue
        expanded.append(tok)
    return expanded


def _norm_compare(path_str: str, base_dir: Path) -> str:
    p = Path(path_str)
    if not p.is_absolute():
        p = base_dir / p
    norm = str(p.resolve()) if p.exists() else str(p)
    norm = norm.replace("\\", "/")
    if sys.platform == "win32":
        return norm.lower()
    return norm


def sanitize_compile_db_args(
    raw_args: list[str],
    *,
    source_file: str,
    directory: Path,
    is_windows: bool | None = None,
    trust_store: WorkspaceTrustStore | None = None,
    allowed_roots: tuple[Path, ...] | None = None,
    untrusted_out: list[Path] | None = None,
) -> tuple[str, ...]:
    """Strip compiler executable, input file, and incompatible build flags."""
    if not raw_args:
        return ()

    # Drop argv[0] (the compiler executable itself).
    tokens = _expand_response_files(
        raw_args[1:],
        directory,
        is_windows=is_windows,
        trust_store=trust_store,
        allowed_roots=allowed_roots,
        untrusted_out=untrusted_out,
    )
    target_norm = _norm_compare(source_file, directory)
    target_name = Path(source_file).name.lower()

    sanitized: list[str] = []
    idx = 0
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]

        # Defence in depth: drop flags that load code or redirect outputs/helpers.
        denied_len = match_denied_flag(tokens, idx, GNU_CC_PROJECT_DENIED)
        if denied_len:
            idx += denied_len
            continue

        if tok in _FLAGS_WITH_ARG:
            idx += 2
            continue

        if tok in _KEEP_FLAGS_WITH_ARG and idx + 1 < n:
            sanitized.append(tok)
            sanitized.append(tokens[idx + 1])
            idx += 2
            continue

        if tok in _STANDALONE_STRIP_FLAGS:
            idx += 1
            continue

        # Handle attached forms like -ofoo.o or -flto=thin without stripping -O2 or -objc*.
        if (tok.startswith("-o") and len(tok) > 2 and not tok.startswith("-obj")) or any(
            tok.startswith(prefix) and len(tok) > len(prefix) for prefix in _STRIP_PREFIXES
        ):
            idx += 1
            continue

        # Skip positional source file argument matching the entry's file.
        if not tok.startswith("-"):
            cand_norm = _norm_compare(tok, directory)
            if cand_norm == target_norm or Path(tok).name.lower() == target_name:
                idx += 1
                continue

        sanitized.append(tok)
        idx += 1

    return tuple(sanitized)


_COMPILE_DB_REL_CANDIDATES: tuple[str, ...] = (
    "compile_commands.json",
    "build/compile_commands.json",
    "build-debug/compile_commands.json",
    "build-release/compile_commands.json",
    "cmake-build-debug/compile_commands.json",
    "cmake-build-release/compile_commands.json",
)


def _has_symlink_subdir(base: Path, target: Path) -> bool:
    """Return True if any intermediate directory between ``base`` and ``target`` is a symlink."""
    try:
        rel = target.relative_to(base)
    except ValueError:
        return True
    cur = base
    for part in rel.parts[:-1]:
        cur = cur / part
        if is_symlink_path(cur):
            return True
    return False


def find_all_compile_commands(start_path: Path) -> list[Path]:
    """Walk upward from ``start_path`` to locate all ``compile_commands.json`` files."""
    cur = start_path.resolve()
    if cur.is_file():
        cur = cur.parent
    found: list[Path] = []
    seen: set[str] = set()

    def _add(cand: Path, base: Path) -> None:
        if _has_symlink_subdir(base, cand):
            return
        if cand.is_file():
            key = canonical_key(cand)
            if key not in seen:
                seen.add(key)
                found.append(cand)

    for parent in (cur, *cur.parents):
        for rel in _COMPILE_DB_REL_CANDIDATES:
            _add(parent / rel, parent)
        out_dir = parent / "out"
        out_build = out_dir / "build"
        if not is_symlink_path(out_dir) and not is_symlink_path(out_build) and out_build.is_dir():
            try:
                children = sorted(out_build.iterdir())
            except OSError:
                children = []
            for child in children:
                try:
                    if not is_symlink_path(child) and child.is_dir():
                        _add(child / "compile_commands.json", parent)
                except OSError:
                    continue
    return found


def find_compile_commands(start_path: Path) -> Path | None:
    """Walk upward from ``start_path`` to locate the nearest ``compile_commands.json``."""
    matches = find_all_compile_commands(start_path)
    return matches[0] if matches else None


def _lexical_key(path_str: str, base_dir: str) -> str:
    """Cheap lexical (no filesystem I/O) normalized key for index lookups."""
    norm = os.path.normpath(os.path.join(base_dir, path_str)).replace("\\", "/")
    if sys.platform == "win32":
        return norm.lower()
    return norm


def _build_index(trusted_bytes: bytes) -> dict[str, dict[str, Any]]:
    raw = json.loads(trusted_bytes.decode("utf-8"))
    if not isinstance(raw, list):
        raise ValueError("compile_commands.json root must be a JSON array")

    index: dict[str, dict[str, Any]] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        file_val = entry.get("file")
        dir_val = entry.get("directory")
        if not isinstance(file_val, str) or not isinstance(dir_val, str):
            continue
        index[_lexical_key(file_val, dir_val)] = entry
    return index


def _load_trusted_index(
    db_path: Path, store: WorkspaceTrustStore
) -> dict[str, dict[str, Any]] | None:
    """Return the parsed index of a TRUSTED database, or ``None`` when untrusted.

    Fast path: when ``(path, st_mtime_ns, st_size)`` and the recorded trusted digest
    are unchanged since the last successful load, the cached index is reused without
    re-reading or re-hashing the file.
    """
    if is_symlink_path(db_path):
        # A symlinked DB would borrow the trust (and cache entry) of its target.
        return None
    key = canonical_key(db_path)
    st = db_path.stat()
    if st.st_size > MAX_DB_BYTES:
        raise CompileDbTooLargeError(db_path, st.st_size)
    expected = store.trusted_digest(db_path)
    if not expected:
        return None
    with _DB_CACHE_LOCK:
        cached = _DB_CACHE.get(key)
        if (
            cached is not None
            and cached.mtime_ns == st.st_mtime_ns
            and cached.size == st.st_size
            and cached.content_hash == expected
        ):
            _DB_CACHE.move_to_end(key)
            return cached.entries_by_file

    trusted_bytes = store.read_trusted_bytes(db_path, max_bytes=MAX_DB_BYTES)
    if trusted_bytes is None:
        return None
    index = _build_index(trusted_bytes)
    # Only cache under ``expected`` if the trust record did not change mid-read.
    if st.st_size <= MAX_DB_CACHE_BYTES and store.trusted_digest(db_path) == expected:
        global _DB_CACHE_BYTES
        with _DB_CACHE_LOCK:
            previous = _DB_CACHE.pop(key, None)
            if previous is not None:
                _DB_CACHE_BYTES = max(0, _DB_CACHE_BYTES - previous.size)
            _DB_CACHE[key] = _CachedDb(
                mtime_ns=st.st_mtime_ns,
                size=st.st_size,
                content_hash=expected,
                entries_by_file=index,
            )
            _DB_CACHE_BYTES += st.st_size
            _evict_db_cache_locked()
    return index


def _lookup_keys(source_path: Path) -> list[str]:
    """Lexical key for ``source_path`` plus its resolved form (only the lookup path is resolved)."""
    absolute = source_path if source_path.is_absolute() else Path.cwd() / source_path
    keys = [_lexical_key(str(absolute), "")]
    with contextlib.suppress(OSError, RuntimeError):
        resolved = _lexical_key(str(source_path.resolve()), "")
        if resolved not in keys:
            keys.append(resolved)
    return keys


def compile_db_rsp_roots(db_path: Path) -> tuple[Path, ...]:
    """Directories that may contain ``@file.rsp`` response files for ``db_path``.

    Only the database's own directory and the project root it was discovered from
    (e.g. ``proj`` for ``proj/build/compile_commands.json``) qualify. The entry's
    ``directory`` field is deliberately NOT a root: it is controlled by the DB
    content and could name ``/``.
    """
    db_path = db_path.resolve()
    parent = db_path.parent
    roots = [parent]
    posix = db_path.as_posix()
    for rel in _COMPILE_DB_REL_CANDIDATES:
        if "/" in rel and posix.endswith("/" + rel):
            root = db_path
            for _ in rel.split("/"):
                root = root.parent
            if root not in roots:
                roots.append(root)
            break
    return tuple(roots)


def lookup_compile_flags(
    source_path: Path,
    *,
    trust_store: WorkspaceTrustStore | None = None,
    db_path: Path | None = None,
) -> tuple[CompileDbMatch | None, Path | None]:
    """Look up sanitized flags for ``source_path`` from a TRUSTED ``compile_commands.json``.

    Returns ``(match, untrusted_path)``. Any referenced ``@file.rsp`` response
    files must also reside inside the project/build directory and be trusted.

    Without an explicit ``db_path`` every database from
    :func:`find_all_compile_commands` is searched (nearest first) until one
    contains an entry for ``source_path``. If none matches, the first problem
    encountered is reported: an untrusted database is returned as
    ``untrusted_path``; an oversized (:class:`CompileDbTooLargeError`) or
    malformed database is raised.
    """
    candidates = [db_path] if db_path is not None else find_all_compile_commands(source_path)
    store = trust_store or WorkspaceTrustStore()
    lookup_keys = _lookup_keys(source_path)
    first_issue: Path | Exception | None = None

    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            entries = _load_trusted_index(cand, store)
        except (OSError, ValueError) as exc:  # includes JSON errors and too-large DBs
            if first_issue is None:
                first_issue = exc
            continue
        if entries is None:
            if first_issue is None:
                first_issue = cand.resolve()
            continue
        entry = next((entries[k] for k in lookup_keys if k in entries), None)
        if entry is not None:
            return _match_from_entry(entry, cand, store)

    if isinstance(first_issue, Exception):
        raise first_issue
    return None, first_issue


def _match_from_entry(
    entry: dict[str, Any], resolved_db: Path, store: WorkspaceTrustStore
) -> tuple[CompileDbMatch | None, Path | None]:
    directory = Path(str(entry["directory"]))
    if isinstance(entry.get("arguments"), list):
        raw_args = [str(a) for a in entry["arguments"]]
    elif isinstance(entry.get("command"), str):
        raw_args = split_command_line(entry["command"])
    else:
        return None, None

    untrusted_rsps: list[Path] = []
    sanitized = sanitize_compile_db_args(
        raw_args,
        source_file=str(entry["file"]),
        directory=directory,
        trust_store=store,
        allowed_roots=compile_db_rsp_roots(resolved_db),
        untrusted_out=untrusted_rsps,
    )
    if untrusted_rsps:
        return None, untrusted_rsps[0]
    return (
        CompileDbMatch(
            directory=str(directory),
            args=sanitized,
            db_path=resolved_db,
        ),
        None,
    )
