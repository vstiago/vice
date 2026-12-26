"""Static Python bytecode disassembler and pure parser (stdlib ``compile`` + ``dis`` only).

Security invariant: NEVER calls ``eval()`` or ``exec()``. User Python source is
only statically compiled into ``types.CodeType`` objects and inspected with
``dis.Bytecode``.
"""

from __future__ import annotations

import dis
import re
import threading
import types
from collections.abc import Sequence

from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import AsmLine, LineMappings

_HEADER_FILE_RE = re.compile(r"^;\s*file:\s*(?P<file>.+?)\s*$")
_SECTION_RE = re.compile(r"^(?P<label>.+?):(?:\s*;\s*@line\s+(?P<line>\d+))?\s*$")
_INSTR_RE = re.compile(r"^\s*(?:(?P<line>\d+)(?::(?P<col>\d+))?|-)\s*\| (?P<text>.+?)\s*$")


def parse_optimize_level(args: Sequence[str]) -> int:
    """Extract Python bytecode optimization level (0, 1, or 2) from compiler flags."""
    level = 0
    for arg in args:
        if arg in ("-O0", "--optimize=0"):
            level = 0
        elif arg in ("-O", "-O1", "--optimize=1"):
            level = 1
        elif arg in ("-OO", "-O2", "--optimize=2"):
            level = 2
    return level


def _format_instruction(instr: dis.Instruction) -> str:
    marker = ">>" if instr.is_jump_target else "  "
    if instr.argval is not None or instr.arg is not None:
        arg_part = (
            instr.argrepr if instr.argrepr else (str(instr.arg) if instr.arg is not None else "")
        )
        if arg_part:
            return f"{marker} {instr.offset:4d}  {instr.opname:<24s} {arg_part}"
    return f"{marker} {instr.offset:4d}  {instr.opname}"


def _emit_code_object(
    code_obj: types.CodeType,
    out_lines: list[str],
    *,
    seen: set[int],
    depth: int = 0,
    max_lines: int | None = None,
    cancel_event: threading.Event | None = None,
    _emitted: list[int] | None = None,
) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Compilation cancelled")
    obj_id = id(code_obj)
    if obj_id in seen or depth > 32:
        return
    emitted = _emitted if _emitted is not None else [0]
    if max_lines is not None and emitted[0] >= max_lines:
        return
    seen.add(obj_id)

    qualname = getattr(code_obj, "co_qualname", code_obj.co_name) or code_obj.co_name
    first_line = code_obj.co_firstlineno
    if qualname == "<module>":
        out_lines.append("<module>:")
    elif first_line and first_line >= 1:
        out_lines.append(f"{qualname}: ; @line {first_line}")
    else:
        out_lines.append(f"{qualname}:")
    emitted[0] += 1

    last_line: int | None = None
    for instr in dis.Bytecode(code_obj):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Compilation cancelled")
        if max_lines is not None and emitted[0] >= max_lines:
            return
        lineno: int | None = None
        col: int | None = None
        positions = getattr(instr, "positions", None)
        if positions is not None:
            if positions.lineno is not None and positions.lineno >= 1:
                lineno = int(positions.lineno)
            if positions.col_offset is not None and positions.col_offset >= 0:
                col = int(positions.col_offset) + 1
        if lineno is None and instr.starts_line is not None and instr.starts_line >= 1:
            lineno = int(instr.starts_line)
        if lineno is not None:
            last_line = lineno
        effective_line = lineno if lineno is not None else last_line

        if effective_line is not None and col is not None:
            loc_prefix = f"{effective_line}:{col}"
        elif effective_line is not None:
            loc_prefix = f"{effective_line}"
        else:
            loc_prefix = "-"
        out_lines.append(f"  {loc_prefix} | {_format_instruction(instr)}")
        emitted[0] += 1

    # Recursively emit nested functions, classes, lambdas, and comprehensions.
    for const in code_obj.co_consts:
        if max_lines is not None and emitted[0] >= max_lines:
            return
        if isinstance(const, types.CodeType):
            out_lines.append("")
            _emit_code_object(
                const,
                out_lines,
                seen=seen,
                depth=depth + 1,
                max_lines=max_lines,
                cancel_event=cancel_event,
                _emitted=emitted,
            )


def disassemble_python_to_text(
    source_text: str,
    *,
    filename: str = "<stdin>",
    optimize: int = 0,
    max_lines: int | None = None,
    cancel_event: threading.Event | None = None,
) -> str:
    """Statically compile and disassemble Python source to annotated text.

    Raises ``SyntaxError`` (including ``IndentationError``) on invalid Python.
    Never executes any user code.
    """
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Compilation cancelled")
    code_obj = compile(source_text, filename, "exec", optimize=optimize)
    lines: list[str] = [
        f"; file: {filename}",
        f"; optimize: {optimize}",
    ]
    _emit_code_object(
        code_obj,
        lines,
        seen=set(),
        max_lines=max_lines,
        cancel_event=cancel_event,
        _emitted=[0],
    )
    return "\n".join(lines) + "\n"


def parse_python_bytecode(
    raw_text: str,
    *,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Pure parser converting annotated Python bytecode text into ``ParsedAssembly``."""
    files: list[str] = ["<stdin>"]
    asm_lines: list[AsmLine] = []
    instruction_count = 0
    truncated = False

    for raw_line in raw_text.replace("\r\n", "\n").splitlines():
        if len(asm_lines) >= max_lines:
            truncated = True
            break

        stripped = raw_line.strip()
        if not stripped:
            continue

        file_match = _HEADER_FILE_RE.match(stripped)
        if file_match:
            files = [file_match.group("file").strip()]
            continue

        if stripped.startswith(";"):
            continue

        instr_match = _INSTR_RE.match(raw_line)
        if instr_match:
            line_str = instr_match.group("line")
            col_str = instr_match.group("col")
            src_line = int(line_str) if line_str is not None else None
            src_col = int(col_str) if col_str is not None else None
            if src_line is not None and src_line < 1:
                src_line = None
            if src_col is not None and src_col < 1:
                src_col = None

            asm_idx = len(asm_lines) + 1
            text = "  " + instr_match.group("text").rstrip()
            asm_lines.append(
                AsmLine(
                    asm_line=asm_idx,
                    text=text,
                    source_file_id=0 if src_line is not None else None,
                    source_line=src_line,
                    source_col=src_col,
                    kind="instruction",
                )
            )
            instruction_count += 1
            continue

        sec_match = _SECTION_RE.match(stripped)
        if sec_match:
            label_name = sec_match.group("label").strip()
            line_str = sec_match.group("line")
            src_line = int(line_str) if line_str is not None else None
            if src_line is not None and src_line < 1:
                src_line = None
            asm_idx = len(asm_lines) + 1
            asm_lines.append(
                AsmLine(
                    asm_line=asm_idx,
                    text=f"{label_name}:",
                    source_file_id=0 if src_line is not None else None,
                    source_line=src_line,
                    source_col=None,
                    kind="label",
                )
            )

    lines_tuple = tuple(asm_lines)
    return ParsedAssembly(
        files=tuple(files),
        lines=lines_tuple,
        mappings=LineMappings.from_lines(lines_tuple, primary_file_id=0),
        instruction_count=instruction_count,
        truncated=truncated,
    )
