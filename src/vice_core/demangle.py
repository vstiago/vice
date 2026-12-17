"""Batched, cached, cross-platform symbol demangling service.

Fallback chain: MSVC ``dbghelp.dll`` -> ``llvm-undname`` -> ``undname`` (``?`` symbols),
then ``llvm-cxxfilt`` -> ``c++filt`` -> identity. The in-memory cache is a bounded LRU.
Demangles all unique uncached mangled symbols in a single subprocess invocation
to avoid per-symbol process-spawn overhead on Windows.
"""

from __future__ import annotations

import ctypes
import re
import shutil
import subprocess
import sys
import threading
from collections import OrderedDict
from collections.abc import Sequence
from typing import Any

from vice_core.process_utils import creation_flags, find_llvm_tool
from vice_core.schema import AbiKind

MAX_DEMANGLE_CACHE_ENTRIES: int = 16_384
_DBGHELP_LOCK = threading.Lock()
_DBGHELP_FN: Any = None
_DBGHELP_INIT = False
# dbghelp output buffer: start at 4 KiB, grow x4 on truncation, at most twice (64 KiB).
_DBGHELP_BUF_SIZES: tuple[int, ...] = (4096, 16_384, 65_536)

# Itanium C++: `_Z` (ELF/COFF), `__Z` (Mach-O adds one `_`), `___Z`/`____Z` (Clang blocks).
_ITANIUM_PREFIXES: tuple[str, ...] = ("_Z", "__Z", "___Z", "____Z")
# Rust v0: `_R` [decimal instantiating-crate count] then a path tag (crate root C, nested N,
# impls M/X/Y, generic args I); v0 identifiers always carry decimal lengths. This rejects
# C/Win32 names that merely start with `_R` (e.g. `_RtlCaptureContext`, `_Reset`).
_RUST_V0_RE = re.compile(r"^_R[0-9]*[CNMXYI](?=[A-Za-z0-9_]*[0-9])[A-Za-z0-9_]+(?:\..*)?$")


def is_mangled(symbol: str) -> bool:
    """Return True if ``symbol`` looks like an Itanium C++, MSVC, or Rust mangled name."""
    if not symbol:
        return False
    return (
        symbol.startswith(_ITANIUM_PREFIXES)
        or symbol.startswith("?")
        or bool(_RUST_V0_RE.match(symbol))
    )


def detect_abi(symbol: str) -> AbiKind:
    """Infer symbol mangling ABI from its prefix."""
    if symbol.startswith("?"):
        return "msvc"
    if _RUST_V0_RE.match(symbol):
        return "rust"
    if symbol.startswith(_ITANIUM_PREFIXES):
        return "itanium"
    return "auto"


def _strip_macho_underscore(symbol: str) -> str:
    """Drop the extra Mach-O ``_`` (``__Z`` -> ``_Z``, ``____Z`` -> ``___Z``) for demanglers.

    ``c++filt`` (and ``llvm-cxxfilt`` without ``-_``) only understand the ELF spelling.
    ``___Z`` is already the ELF form of a Clang block-invocation symbol and is left alone.
    """
    if symbol.startswith("____Z") or (symbol.startswith("__Z") and not symbol.startswith("___")):
        return symbol[1:]
    return symbol


def _parse_undname_lines(text: str, batch: Sequence[str]) -> list[str] | None:
    """Parse ``llvm-undname`` stdin output.

    LLVM 18 echoes each input line, prints the result (or ``error: ...``), then a blank
    line; other versions print only the result. Both layouts are accepted.
    """
    lines = [line.strip() for line in text.replace("\r\n", "\n").splitlines() if line.strip()]
    out: list[str] = []
    pos = 0
    for sym in batch:
        if pos < len(lines) and lines[pos] == sym:
            pos += 1  # echoed input
        if pos >= len(lines):
            return None
        value = lines[pos]
        pos += 1
        out.append(sym if value.startswith("error:") else value)
    return out if pos == len(lines) else None


def _creation_flags() -> int:
    return creation_flags()


def _find_executable(name: str) -> str | None:
    if name in ("llvm-cxxfilt", "llvm-undname"):
        return find_llvm_tool((name,))
    return shutil.which(name)


def _get_dbghelp_undecorate() -> Any:
    global _DBGHELP_FN, _DBGHELP_INIT
    if _DBGHELP_INIT:
        return _DBGHELP_FN
    with _DBGHELP_LOCK:
        if _DBGHELP_INIT:
            return _DBGHELP_FN
        try:
            windll: Any = getattr(ctypes, "windll", None)
            if windll is not None:
                fn = windll.dbghelp.UnDecorateSymbolName
                fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_uint32]
                fn.restype = ctypes.c_uint32
                _DBGHELP_FN = fn
        except (AttributeError, OSError):
            _DBGHELP_FN = None
        _DBGHELP_INIT = True
        return _DBGHELP_FN


def _undecorate_msvc_win32(batch: list[str]) -> list[str] | None:
    """Demangle MSVC ``?`` symbols in-process via Windows ``dbghelp.dll``."""
    if sys.platform != "win32":
        return None
    undecorate = _get_dbghelp_undecorate()
    if undecorate is None:
        return None

    # UNDNAME_NO_MS_KEYWORDS (0x0002) strips __cdecl / __ptr64 noise for readable signatures.
    flags = 0x0002
    out: list[str] = []
    with _DBGHELP_LOCK:
        for sym in batch:
            encoded = sym.encode("utf-8", errors="ignore")
            value = ""
            for size in _DBGHELP_BUF_SIZES:
                buf = ctypes.create_string_buffer(size)
                length = int(undecorate(encoded, buf, size, flags))
                if length <= 0:
                    value = ""
                    break
                value = buf.value.decode("utf-8", errors="replace").strip()
                # A result filling the whole buffer was truncated: retry with a larger one.
                if length < size - 1:
                    break
            out.append(value or sym)
    return out


class Demangler:
    """Stateful batched demangler with an in-memory ``(abi, symbol)`` cache."""

    def __init__(
        self,
        *,
        llvm_cxxfilt: str | None = None,
        cpp_filt: str | None = None,
        llvm_undname: str | None = None,
        undname: str | None = None,
        use_win32_dbghelp: bool | None = None,
        auto_discover: bool = True,
    ) -> None:
        self._llvm_cxxfilt = (
            llvm_cxxfilt
            if llvm_cxxfilt is not None
            else (_find_executable("llvm-cxxfilt") if auto_discover else None)
        )
        self._cpp_filt = (
            cpp_filt
            if cpp_filt is not None
            else (_find_executable("c++filt") if auto_discover else None)
        )
        self._llvm_undname = (
            llvm_undname
            if llvm_undname is not None
            else (_find_executable("llvm-undname") if auto_discover else None)
        )
        self._undname = (
            undname
            if undname is not None
            else (_find_executable("undname") if auto_discover else None)
        )
        self._use_win32_dbghelp = (
            use_win32_dbghelp
            if use_win32_dbghelp is not None
            else (auto_discover and sys.platform == "win32")
        )
        # LRU cache: hits move to the end, the oldest entries are evicted first.
        self._cache: OrderedDict[tuple[AbiKind, str], str] = OrderedDict()
        self._lock = threading.Lock()

    @property
    def available_tools(self) -> dict[str, str | None]:
        return {
            "llvm-cxxfilt": self._llvm_cxxfilt,
            "c++filt": self._cpp_filt,
            "llvm-undname": self._llvm_undname,
            "undname": self._undname,
            "win32-dbghelp": "dbghelp.dll" if self._use_win32_dbghelp else None,
        }

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def demangle(self, symbol: str, *, abi: AbiKind = "auto") -> str:
        """Demangle a single symbol (uses cache)."""
        return self.demangle_many((symbol,), abi=abi).get(symbol, symbol)

    def demangle_many(
        self,
        symbols: Sequence[str],
        *,
        abi: AbiKind = "auto",
    ) -> dict[str, str]:
        """Demangle a batch of symbols using at most one subprocess call per ABI group."""
        result: dict[str, str] = {}
        pending_by_abi: dict[AbiKind, list[str]] = {}
        seen_pending: set[tuple[AbiKind, str]] = set()

        with self._lock:
            for sym in symbols:
                if not is_mangled(sym):
                    result[sym] = sym
                    continue
                eff_abi: AbiKind = detect_abi(sym) if abi == "auto" else abi
                cache_key = (eff_abi, sym)
                cached = self._cache.get(cache_key)
                if cached is not None:
                    self._cache.move_to_end(cache_key)
                    result[sym] = cached
                    continue
                if cache_key not in seen_pending:
                    seen_pending.add(cache_key)
                    pending_by_abi.setdefault(eff_abi, []).append(sym)

        for eff_abi, batch in pending_by_abi.items():
            demangled_batch = self._run_batch(batch, eff_abi)
            with self._lock:
                for sym, demangled in zip(batch, demangled_batch, strict=True):
                    self._cache[(eff_abi, sym)] = demangled
                    self._cache.move_to_end((eff_abi, sym))
                    result[sym] = demangled
                while len(self._cache) > MAX_DEMANGLE_CACHE_ENTRIES:
                    self._cache.popitem(last=False)

        return result

    def _run_batch(self, batch: list[str], abi: AbiKind) -> list[str]:
        if not batch:
            return []

        if abi == "msvc":
            if self._use_win32_dbghelp:
                win_out = _undecorate_msvc_win32(batch)
                if win_out is not None:
                    return win_out
            if self._llvm_undname:
                out = self._exec_llvm_undname(batch)
                if out is not None:
                    return out
            if self._undname:
                out = self._exec_undname(batch)
                if out is not None:
                    return out

        # Feed demanglers the ELF spelling of Mach-O `__Z` symbols.
        tool_batch = [_strip_macho_underscore(sym) for sym in batch]
        if self._llvm_cxxfilt:
            out = self._exec_line_tool([self._llvm_cxxfilt], tool_batch)
            if out is not None:
                return self._restore_unchanged(out, tool_batch, batch)

        if abi in ("itanium", "rust", "auto") and self._cpp_filt:
            out = self._exec_line_tool([self._cpp_filt], tool_batch)
            if out is not None:
                return self._restore_unchanged(out, tool_batch, batch)

        return list(batch)

    @staticmethod
    def _restore_unchanged(out: list[str], sent: list[str], batch: list[str]) -> list[str]:
        """Map symbols the tool could not demangle back to their original spelling."""
        return [
            orig if res == tool_sym else res
            for res, tool_sym, orig in zip(out, sent, batch, strict=True)
        ]

    def _exec_llvm_undname(self, batch: list[str]) -> list[str] | None:
        if self._llvm_undname is None:
            return None
        payload = ("\n".join(batch) + "\n").encode("utf-8")
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
                [self._llvm_undname],
                input=payload,
                capture_output=True,
                timeout=5.0,
                shell=False,
                creationflags=_creation_flags(),
            )
        except (OSError, subprocess.SubprocessError):
            return None
        # llvm-undname exits 1 if ANY symbol is invalid but still reports every symbol.
        return _parse_undname_lines(proc.stdout.decode("utf-8", errors="replace"), batch)

    def _exec_line_tool(self, argv: list[str], batch: list[str]) -> list[str] | None:
        payload = ("\n".join(batch) + "\n").encode("utf-8")
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
                argv,
                input=payload,
                capture_output=True,
                timeout=5.0,
                shell=False,
                creationflags=_creation_flags(),
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        lines = proc.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n").splitlines()
        if len(lines) != len(batch):
            return None
        return [line.strip() or orig for line, orig in zip(lines, batch, strict=True)]

    def _exec_undname(self, batch: list[str]) -> list[str] | None:
        if self._undname is None:
            return None
        out: list[str] = []
        # undname accepts symbols on argv; chunk to keep Windows command-line length safe.
        chunk_size = 64
        for idx in range(0, len(batch), chunk_size):
            chunk = batch[idx : idx + chunk_size]
            try:
                proc = subprocess.run(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
                    [self._undname, *chunk],
                    capture_output=True,
                    timeout=5.0,
                    shell=False,
                    creationflags=_creation_flags(),
                )
            except (OSError, subprocess.SubprocessError):
                return None
            if proc.returncode != 0:
                return None
            parsed: list[str] = []
            for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
                marker = "is :- "
                if marker in line:
                    val = line.split(marker, 1)[1].strip()
                    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
                        val = val[1:-1]
                    parsed.append(val)
            if len(parsed) != len(chunk):
                return None
            out.extend(parsed)
        return out


_DEFAULT_DEMANGLER: Demangler | None = None
_DEFAULT_DEMANGLER_LOCK = threading.Lock()


def get_default_demangler() -> Demangler:
    """Return the process-wide cached default :class:`Demangler`."""
    global _DEFAULT_DEMANGLER
    if _DEFAULT_DEMANGLER is None:
        with _DEFAULT_DEMANGLER_LOCK:
            if _DEFAULT_DEMANGLER is None:
                _DEFAULT_DEMANGLER = Demangler()
    return _DEFAULT_DEMANGLER
