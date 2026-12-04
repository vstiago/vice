"""Trust-gated ``compile_commands.json`` loader, flag sanitizer, and cache.

Key guarantees:
- NEVER applies POSIX ``shlex.split(..., posix=True)`` to Windows paths (which
  would strip backslashes from ``-IC:\\proj\\inc``).
- Expands ``@response.rsp`` files safely relative to entry ``directory``.
- Strips build-only / assembly-breaking flags (``-c``, ``-o``, ``-MF/-MD/-MMD``,
  ``-flto``, ``-Werror``, ``-g0``, ``-save-temps``).
- Caches parsed compilation databases by ``(canonical_path, mtime_ns)``.
- Enforces :class:`WorkspaceTrustStore` before returning flags.
"""

from __future__ import annotations

import json
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vice_core.config import WorkspaceTrustStore, canonical_key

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
    "-o",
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
    entries_by_file: dict[str, dict[str, Any]]


_DB_CACHE: dict[str, _CachedDb] = {}


def clear_compile_db_cache() -> None:
    """Clear the in-memory ``compile_commands.json`` cache (useful for tests)."""
    _DB_CACHE.clear()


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


def _expand_response_files(
    tokens: list[str],
    directory: Path,
    *,
    is_windows: bool | None = None,
    depth: int = 0,
) -> list[str]:
    if depth > 4:
        return tokens
    expanded: list[str] = []
    for tok in tokens:
        if tok.startswith("@") and len(tok) > 1:
            rsp_raw = tok[1:]
            rsp_path = Path(rsp_raw)
            if not rsp_path.is_absolute():
                rsp_path = directory / rsp_path
            if rsp_path.is_file():
                content = rsp_path.read_text(encoding="utf-8", errors="replace")
                sub_tokens = split_command_line(content, is_windows=is_windows)
                expanded.extend(
                    _expand_response_files(
                        sub_tokens,
                        directory,
                        is_windows=is_windows,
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
) -> tuple[str, ...]:
    """Strip compiler executable, input file, and incompatible build flags."""
    if not raw_args:
        return ()

    # Drop argv[0] (the compiler executable itself).
    tokens = _expand_response_files(raw_args[1:], directory, is_windows=is_windows)
    target_norm = _norm_compare(source_file, directory)
    target_name = Path(source_file).name.lower()

    sanitized: list[str] = []
    idx = 0
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]

        if tok in _FLAGS_WITH_ARG:
            idx += 2
            continue

        if tok in _STANDALONE_STRIP_FLAGS:
            idx += 1
            continue

        # Handle attached forms like -ofoo.o or -flto=thin, being careful not to strip -O2!
        if any(tok.startswith(prefix) and len(tok) > len(prefix) for prefix in _STRIP_PREFIXES):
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


def find_compile_commands(start_path: Path) -> Path | None:
    """Walk upward from ``start_path`` to locate ``compile_commands.json``."""
    cur = start_path.resolve()
    if cur.is_file():
        cur = cur.parent
    for parent in (cur, *cur.parents):
        for rel in ("compile_commands.json", "build/compile_commands.json"):
            candidate = parent / rel
            if candidate.is_file():
                return candidate
    return None


def _load_cached_db(db_path: Path) -> dict[str, dict[str, Any]]:
    key = canonical_key(db_path)
    mtime_ns = db_path.stat().st_mtime_ns
    cached = _DB_CACHE.get(key)
    if cached is not None and cached.mtime_ns == mtime_ns:
        return cached.entries_by_file

    raw = json.loads(db_path.read_text(encoding="utf-8"))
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
        norm_key = _norm_compare(file_val, Path(dir_val))
        index[norm_key] = entry

    _DB_CACHE[key] = _CachedDb(mtime_ns=mtime_ns, entries_by_file=index)
    return index


def lookup_compile_flags(
    source_path: Path,
    *,
    trust_store: WorkspaceTrustStore | None = None,
    db_path: Path | None = None,
) -> tuple[CompileDbMatch | None, Path | None]:
    """Look up sanitized flags for ``source_path`` from a TRUSTED ``compile_commands.json``.

    Returns ``(match, untrusted_db_path)``.
    """
    resolved_db = db_path or find_compile_commands(source_path)
    if resolved_db is None or not resolved_db.is_file():
        return None, None

    store = trust_store or WorkspaceTrustStore()
    if not store.is_trusted(resolved_db):
        return None, resolved_db

    entries = _load_cached_db(resolved_db)
    lookup_key = _norm_compare(str(source_path), source_path.parent)
    entry = entries.get(lookup_key)
    if entry is None:
        return None, None

    directory = Path(str(entry["directory"]))
    if isinstance(entry.get("arguments"), list):
        raw_args = [str(a) for a in entry["arguments"]]
    elif isinstance(entry.get("command"), str):
        raw_args = split_command_line(entry["command"])
    else:
        return None, None

    sanitized = sanitize_compile_db_args(
        raw_args,
        source_file=str(entry["file"]),
        directory=directory,
    )
    return (
        CompileDbMatch(
            directory=str(directory),
            args=sanitized,
            db_path=resolved_db,
        ),
        None,
    )
