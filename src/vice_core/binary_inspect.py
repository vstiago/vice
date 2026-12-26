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
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from vice_core._fs import PathConfinementError, confine_regular_file
from vice_core.demangle import Demangler, get_default_demangler, is_mangled
from vice_core.parsers.debug_lines import (
    DebugLineTable,
    parse_dwarfdump_debug_line,
    parse_objdump_line_numbers,
    parse_pdbutil_lines,
    select_primary_file,
)
from vice_core.parsers.objdump import parse_objdump_disassembly
from vice_core.process_utils import find_llvm_tool
from vice_core.runner import run_captured_subprocess
from vice_core.schema import AsmLine, LineMappings

InspectMode = Literal["symbols", "disasm"]
_ASM_ADDR_PREFIX_RE = re.compile(r"^\s*([0-9a-fA-F]+):")

# Matches `0000000000000000 000000000000002a T _Z6squarei` or `00000000 T main`
_NM_LINE_RE = re.compile(
    r"^\s*(?P<addr>[0-9a-fA-F]+)(?:\s+(?P<size>[0-9a-fA-F]+))?\s+(?P<stype>[A-Za-z?])\s+(?P<name>\S+)\s*$"
)
_FUNC_SYM_TYPES: frozenset[str] = frozenset({"T", "t", "W", "w"})
_MAX_SYMBOL_LEN = 512
_MAX_TOOL_STDOUT_BYTES = 16 * 1024 * 1024
_MAX_TOOL_STDERR_BYTES = 1 * 1024 * 1024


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
    files: tuple[str, ...] = ()
    mappings: LineMappings | None = None
    truncated: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "path": self.path,
            "mode": self.mode,
            "symbol": self.symbol,
            "symbols": [s.to_dict() for s in self.symbols],
            "lines": [ln.to_dict() for ln in self.lines],
            "files": list(self.files),
            "truncated": self.truncated,
            "error": self.error,
        }
        if self.mappings is not None:
            payload["mappings"] = self.mappings.to_dict()
        return payload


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
    timeout_ms: int = 15_000,
    nm_override: str | None = None,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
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
    effective_timeout_ms = max(1000, timeout_ms)
    res = run_captured_subprocess(
        argv,
        timeout_ms=effective_timeout_ms,
        max_output_bytes=_MAX_TOOL_STDOUT_BYTES,
        max_stderr_bytes=_MAX_TOOL_STDERR_BYTES,
        cancel_event=cancel_event,
        on_process_start=on_process_start,
    )
    if res.cancelled:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="symbols",
            error="Binary inspection cancelled",
        )
    if res.not_found or res.error:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="symbols",
            error=f"Failed to run {nm_exe}: {res.error}",
        )
    if res.timed_out:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="symbols",
            error=f"Failed to run {nm_exe}: timed out after {effective_timeout_ms}ms",
        )
    if res.stdout_truncated:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="symbols",
            error=f"{nm_exe} output exceeded {_MAX_TOOL_STDOUT_BYTES} byte limit",
        )

    if res.exit_code != 0:
        err = res.stderr_text.strip() or f"{nm_exe} exited with status {res.exit_code}"
        return BinaryInspectResult(ok=False, path=str(target), mode="symbols", error=err)

    syms = parse_nm_symbols(res.stdout_text, demangle=demangle, max_symbols=max_symbols)
    return BinaryInspectResult(
        ok=True,
        path=str(target),
        mode="symbols",
        symbols=syms,
        truncated=len(syms) >= max_symbols,
    )


def _run_tool_capture(
    argv: list[str],
    timeout_ms: int,
    *,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
) -> str:
    res = run_captured_subprocess(
        argv,
        timeout_ms=max(1000, timeout_ms),
        max_output_bytes=_MAX_TOOL_STDOUT_BYTES,
        max_stderr_bytes=_MAX_TOOL_STDERR_BYTES,
        cancel_event=cancel_event,
        on_process_start=on_process_start,
    )
    if (
        res.cancelled
        or res.not_found
        or res.error
        or res.timed_out
        or res.stdout_truncated
        or res.exit_code != 0
    ):
        return ""
    return res.stdout_text


def _is_confined_pdb(pdb_path: Path, confine_root: Path | None) -> bool:
    try:
        confine_regular_file(pdb_path, confine_root)
    except PathConfinementError:
        return False
    return True


def load_debug_line_table(
    bin_path: str | Path,
    *,
    timeout_ms: int = 15_000,
    confine_root: str | Path | None = None,
    dwarfdump_override: str | None = None,
    pdbutil_override: str | None = None,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
) -> DebugLineTable:
    """Extract a DWARF or PDB line table from ``bin_path`` (best-effort, read-only)."""
    target = Path(bin_path).resolve()
    if not target.is_file():
        return DebugLineTable()
    if cancel_event is not None and cancel_event.is_set():
        return DebugLineTable()
    root_path = Path(confine_root).resolve() if confine_root is not None else None
    suffix = target.suffix.lower()

    def _try_pdb() -> DebugLineTable:
        pdb_path = target if suffix == ".pdb" else target.with_suffix(".pdb")
        if not _is_confined_pdb(pdb_path, root_path):
            return DebugLineTable()
        pdb_exe = pdbutil_override or find_llvm_tool(("llvm-pdbutil",))
        if pdb_exe is not None:
            out = _run_tool_capture(
                [pdb_exe, "dump", "--l", str(pdb_path.resolve())],
                timeout_ms,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            if out:
                return parse_pdbutil_lines(out)
        return DebugLineTable()

    if suffix in (".exe", ".dll", ".obj", ".pdb"):
        pdb_table = _try_pdb()
        if pdb_table:
            return pdb_table

    dd_exe = dwarfdump_override or find_llvm_tool(("llvm-dwarfdump",))
    if dd_exe is not None and suffix != ".pdb":
        out = _run_tool_capture(
            [dd_exe, "--debug-line", str(target)],
            timeout_ms,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
        )
        if out:
            table = parse_dwarfdump_debug_line(out)
            if table:
                return table

    if suffix not in (".exe", ".dll", ".obj", ".pdb"):
        pdb_table = _try_pdb()
        if pdb_table:
            return pdb_table

    return DebugLineTable()


def enrich_asm_with_debug_lines(
    lines: tuple[AsmLine, ...],
    files: tuple[str, ...],
    debug_table: DebugLineTable,
    *,
    workspace_root: str | Path | None = None,
    source_path: str | None = None,
) -> tuple[tuple[AsmLine, ...], tuple[str, ...], LineMappings]:
    """Enrich unmapped disassembly lines using ``debug_table`` and normalize ``files[0]``."""
    file_list = list(files)
    file_to_id: dict[str, int] = {f: i for i, f in enumerate(file_list)}
    resolved_rows: list[tuple[AsmLine, str | None, int | None, int | None]] = []

    for ln in lines:
        fpath: str | None = None
        sline = ln.source_line
        scol = ln.source_col
        if ln.source_file_id is not None and 0 <= ln.source_file_id < len(file_list):
            fpath = file_list[ln.source_file_id]
        elif ln.kind == "instruction" and debug_table:
            addr_m = _ASM_ADDR_PREFIX_RE.match(ln.text)
            if addr_m:
                entry = debug_table.lookup(int(addr_m.group(1), 16))
                if entry is not None:
                    fpath = entry.file
                    sline = entry.line
                    scol = entry.column
                    if fpath not in file_to_id:
                        file_to_id[fpath] = len(file_list)
                        file_list.append(fpath)
        resolved_rows.append((ln, fpath, sline, scol))

    if not file_list:
        return lines, (), LineMappings.from_lines(lines)

    primary = select_primary_file(
        file_list,
        workspace_root=workspace_root,
        source_path=source_path,
    )
    ordered_files: list[str] = []
    if primary is not None:
        ordered_files.append(primary)
    for f in file_list:
        if f not in ordered_files:
            ordered_files.append(f)
    new_id_map = {f: i for i, f in enumerate(ordered_files)}

    new_lines: list[AsmLine] = []
    for ln, fpath, sline, scol in resolved_rows:
        fid = new_id_map.get(fpath) if fpath is not None else None
        out_line = sline if fid is not None else None
        out_col = scol if fid is not None else None
        new_lines.append(
            AsmLine(
                asm_line=ln.asm_line,
                text=ln.text,
                kind=ln.kind,
                source_file_id=fid,
                source_line=out_line,
                source_col=out_col,
            )
        )
    lines_tuple = tuple(new_lines)
    return lines_tuple, tuple(ordered_files), LineMappings.from_lines(lines_tuple)


def disassemble_binary_symbol(
    bin_path: str | Path,
    symbol: str | None = None,
    *,
    syntax: str = "intel",
    demangle: bool = True,
    max_lines: int = 10_000,
    timeout_ms: int = 15_000,
    source_path: str | None = None,
    workspace_root: str | Path | None = None,
    confine_root: str | Path | None = None,
    debug_lines: bool = True,
    objdump_override: str | None = None,
    dwarfdump_override: str | None = None,
    pdbutil_override: str | None = None,
    cancel_event: threading.Event | None = None,
    on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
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

    effective_timeout_ms = max(1000, timeout_ms)
    res = run_captured_subprocess(
        argv,
        timeout_ms=effective_timeout_ms,
        max_output_bytes=_MAX_TOOL_STDOUT_BYTES,
        max_stderr_bytes=_MAX_TOOL_STDERR_BYTES,
        cancel_event=cancel_event,
        on_process_start=on_process_start,
    )
    if res.cancelled:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="disasm",
            symbol=symbol,
            error="Binary inspection cancelled",
        )
    if res.not_found or res.error:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="disasm",
            symbol=symbol,
            error=f"Failed to run {objd_exe}: {res.error}",
        )
    if res.timed_out:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="disasm",
            symbol=symbol,
            error=f"Failed to run {objd_exe}: timed out after {effective_timeout_ms}ms",
        )
    if res.stdout_truncated:
        return BinaryInspectResult(
            ok=False,
            path=str(target),
            mode="disasm",
            symbol=symbol,
            error=f"{objd_exe} output exceeded {_MAX_TOOL_STDOUT_BYTES} byte limit",
        )

    if res.exit_code != 0:
        err = res.stderr_text.strip() or f"{objd_exe} exited with status {res.exit_code}"
        return BinaryInspectResult(
            ok=False, path=str(target), mode="disasm", symbol=symbol, error=err
        )

    stdout_text = res.stdout_text
    parsed = parse_objdump_disassembly(
        stdout_text,
        source_path=source_path or str(target),
        demangle=demangle,
        max_lines=max_lines,
    )
    out_lines = parsed.lines
    out_files = parsed.files
    out_mappings = parsed.mappings
    if debug_lines:
        table = load_debug_line_table(
            target,
            timeout_ms=timeout_ms,
            confine_root=confine_root,
            dwarfdump_override=dwarfdump_override,
            pdbutil_override=pdbutil_override,
            cancel_event=cancel_event,
            on_process_start=on_process_start,
        )
        if cancel_event is not None and cancel_event.is_set():
            return BinaryInspectResult(
                ok=False,
                path=str(target),
                mode="disasm",
                symbol=symbol,
                error="Binary inspection cancelled",
            )
        if not table:
            table = parse_objdump_line_numbers(stdout_text)
        out_lines, out_files, out_mappings = enrich_asm_with_debug_lines(
            out_lines,
            out_files,
            table,
            workspace_root=workspace_root,
            source_path=source_path,
        )

    return BinaryInspectResult(
        ok=True,
        path=str(target),
        mode="disasm",
        symbol=symbol,
        lines=out_lines,
        files=out_files,
        mappings=out_mappings,
        truncated=parsed.truncated,
    )
