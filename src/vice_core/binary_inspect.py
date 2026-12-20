"""Direct compiled binary symbol listing and single-symbol disassembly (``.o``/``.so``/``.a``/ELF/Mach-O/PE).

Supports:
- Pure parsing of ``nm -S --defined-only`` / ``llvm-nm -S --defined-only`` output
- Safe ``shell=False`` symbol listing and single-symbol disassembly via
  ``llvm-objdump`` / ``objdump --disassemble=<symbol>``
- Strict symbol validation (blocks leading ``-`` flag injection & control chars)

Zero runtime dependencies (Python stdlib only).
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.parsers.objdump import parse_objdump_disassembly
from vice_core.process_utils import creation_flags, find_llvm_tool
from vice_core.schema import AsmLine

InspectMode = Literal["symbols", "disasm"]

# Matches `0000000000000000 000000000000002a T _Z6squarei` or `00000000 T main`
_NM_LINE_RE = re.compile(
    r"^\s*(?P<addr>[0-9a-fA-F]+)(?:\s+(?P<size>[0-9a-fA-F]+))?\s+(?P<stype>[A-Za-z?])\s+(?P<name>\S+)\s*$"
)
_FUNC_SYM_TYPES: frozenset[str] = frozenset({"T", "t", "W", "w"})
_MAX_SYMBOL_LEN = 512


class BinaryInspectError(ValueError):
    """Raised when binary inspection inputs are invalid or disallowed."""


@dataclass(frozen=True)
class BinarySymbol:
    """Single function/code symbol in a compiled binary or object file."""

    name: str
    demangled: str
    address: str
    size: int | None
    sym_type: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "demangled": self.demangled,
            "address": self.address,
            "size": self.size,
            "sym_type": self.sym_type,
        }


@dataclass(frozen=True)
class BinaryInspectResult:
    """Structured result for ``inspect_binary`` RPC, CLI ``vice inspect``, and MCP."""

    ok: bool
    path: str
    mode: InspectMode
    symbols: tuple[BinarySymbol, ...] = ()
    lines: tuple[AsmLine, ...] = ()
    symbol: str | None = None
    truncated: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "path": self.path,
            "mode": self.mode,
            "symbol": self.symbol,
            "symbols": [s.to_dict() for s in self.symbols],
            "lines": [ln.to_dict() for ln in self.lines],
            "truncated": self.truncated,
            "error": self.error,
        }


def validate_symbol_name(symbol: str) -> str:
    """Validate a symbol name passed to ``--disassemble=<symbol>``."""
    cleaned = symbol.strip()
    if not cleaned:
        raise BinaryInspectError("Symbol name must not be empty.")
    if len(cleaned) > _MAX_SYMBOL_LEN:
        raise BinaryInspectError(f"Symbol name exceeds {_MAX_SYMBOL_LEN} characters.")
    if cleaned.startswith("-") or any(ch in cleaned for ch in ("\x00", "\n", "\r")):
        raise BinaryInspectError(f"Unsafe symbol name: {symbol!r}")
    return cleaned


def parse_nm_symbols(
    raw_text: str,
    *,
    demangle: bool = True,
    demangler: Demangler | None = None,
    functions_only: bool = True,
    max_symbols: int = 2000,
) -> tuple[BinarySymbol, ...]:
    """Pure parser for ``nm -S --defined-only`` / ``llvm-nm`` symbol tables."""
    raw_entries: list[tuple[str, str, int | None, str]] = []
    for line in raw_text.replace("\r\n", "\n").splitlines():
        m = _NM_LINE_RE.match(line)
        if m is None:
            continue
        stype = m.group("stype")
        if functions_only and stype not in _FUNC_SYM_TYPES:
            continue
        name = m.group("name")
        addr = m.group("addr")
        size_hex = m.group("size")
        size = int(size_hex, 16) if size_hex else None
        raw_entries.append((name, addr, size, stype))
        if len(raw_entries) >= max_symbols:
            break

    demangled_map: dict[str, str] = {}
    if demangle and raw_entries:
        mangled = [name for name, _, _, _ in raw_entries if is_mangled(name)]
        if mangled:
            svc = demangler if demangler is not None else get_default_demangler()
            demangled_map = svc.demangle_many(mangled)

    out: list[BinarySymbol] = []
    for name, addr, size, stype in raw_entries:
        dem = demangled_map.get(name, name)
        out.append(
            BinarySymbol(
                name=name,
                demangled=dem,
                address=addr,
                size=size,
                sym_type=stype,
            )
        )
    return tuple(out)


def list_binary_symbols(
    bin_path: str | Path,
    *,
    demangle: bool = True,
    max_symbols: int = 2000,
    timeout_ms: int = 10_000,
    nm_override: str | None = None,
) -> BinaryInspectResult:
    """List defined function symbols in a compiled binary via ``llvm-nm`` / ``nm``."""
    target = Path(bin_path).resolve()
    if not target.is_file():
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="symbols",
            error=f"Binary file not found: {target}",
        )

    nm_exe = nm_override or find_llvm_tool(("llvm-nm", "nm"))
    if nm_exe is None:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="symbols",
            error="Neither `llvm-nm` nor `nm` found on PATH.",
        )

    import sys

    if sys.platform == "darwin" and "llvm-nm" not in Path(nm_exe).name.lower():
        argv = [nm_exe, "-U", str(target)]
    else:
        argv = [nm_exe, "--defined-only", "-S", str(target)]
    try:
        proc = subprocess.run(  # noqa: S603
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1.0, timeout_ms / 1000.0),
            check=False,
            creationflags=creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="symbols",
            error=f"Failed to run {nm_exe}: {exc}",
        )

    if proc.returncode != 0:
        err = proc.stderr.strip() or f"{nm_exe} exited with status {proc.returncode}"
        return BinaryInspectResult(ok=False, path=str(target), mode="symbols", error=err)

    syms = parse_nm_symbols(proc.stdout, demangle=demangle, max_symbols=max_symbols)
    return BinaryInspectResult(
        ok=True,
        path=str(target),
        mode="symbols",
        symbols=syms,
        truncated=len(syms) >= max_symbols,
    )


def disassemble_binary_symbol(
    bin_path: str | Path,
    symbol: str | None = None,
    *,
    syntax: str = "intel",
    demangle: bool = True,
    max_lines: int = 10_000,
    timeout_ms: int = 15_000,
    objdump_override: str | None = None,
) -> BinaryInspectResult:
    """Disassemble a single symbol (or full binary when ``symbol='*'``) via objdump."""
    target = Path(bin_path).resolve()
    if not target.is_file():
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="disasm",
            symbol=symbol,
            error=f"Binary file not found: {target}",
        )

    objd_exe = objdump_override or find_llvm_tool(("llvm-objdump", "objdump"))
    if objd_exe is None:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="disasm",
            symbol=symbol,
            error="Neither `llvm-objdump` nor `objdump` found on PATH.",
        )

    import sys

    argv: list[str] = [objd_exe]
    if symbol and symbol != "*":
        safe_sym = validate_symbol_name(symbol)
        if "llvm-objdump" in Path(objd_exe).name.lower() or sys.platform == "darwin":
            argv.extend(["-d", f"--disassemble-symbols={safe_sym}"])
        else:
            argv.append(f"--disassemble={safe_sym}")
    else:
        argv.append("-d")

    argv.append("-l")
    if demangle:
        argv.append("--demangle")
    if syntax == "intel":
        import platform

        if platform.machine().lower() in ("x86_64", "amd64", "x64", "i386", "i686"):
            argv.extend(["-M", "intel"])
    argv.append(str(target))

    try:
        proc = subprocess.run(  # noqa: S603
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1.0, timeout_ms / 1000.0),
            check=False,
            creationflags=creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="disasm",
            symbol=symbol,
            error=f"Failed to run {objd_exe}: {exc}",
        )

    if proc.returncode != 0:
        err = proc.stderr.strip() or f"{objd_exe} exited with status {proc.returncode}"
        return BinaryInspectResult(
            ok=False, path=str(target), mode="disasm", symbol=symbol, error=err
        )

    parsed = parse_objdump_disassembly(
        proc.stdout,
        source_path=str(target),
        demangle=demangle,
        max_lines=max_lines,
    )
    return BinaryInspectResult(
        ok=True,
        path=str(target),
        mode="disasm",
        symbol=symbol,
        lines=parsed.lines,
        truncated=parsed.truncated,
    )
