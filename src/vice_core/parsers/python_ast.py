"""Static CPython AST formatter and pure parser (stdlib ``ast.parse`` only).

Security invariant: NEVER calls ``eval()`` or ``exec()``. User Python source is
only parsed statically into AST nodes with ``ast.parse()``.
"""

from __future__ import annotations

import ast
import re
import threading

from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import AsmLine, LineKind, LineMappings

_HEADER_FILE_RE = re.compile(r"^;\s*file:\s*(?P<file>.+?)\s*$")
_NODE_LINE_RE = re.compile(
    r"^\s*(?:(?P<line>\d+)(?::(?P<col>\d+))?|-)\s*\|\s*(?P<kind>[LI])\s*\|\s*(?P<text>.*)$"
)

_LABEL_NODE_TYPES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _node_header(node: ast.AST) -> str:
    cls_name = type(node).__name__
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return f"{cls_name}({node.name}):"
    if isinstance(node, ast.Module):
        return "Module:"

    attrs: list[str] = []
    for field_name, val in ast.iter_fields(node):
        if isinstance(val, ast.AST):
            # Inline trivial operator/ctx tags (e.g. op=Mult, ctx=Load)
            if not list(ast.iter_child_nodes(val)) and not getattr(val, "_fields", ()):
                attrs.append(f"{field_name}={type(val).__name__}")
        elif isinstance(val, list):
            if not val:
                continue
            if all(not isinstance(item, ast.AST) for item in val):
                attrs.append(f"{field_name}={val!r}")
        elif val is not None:
            attrs.append(f"{field_name}={val!r}")
    if attrs:
        return f"{cls_name}({', '.join(attrs)})"
    return cls_name


def _walk_ast(
    node: ast.AST,
    out: list[str],
    *,
    depth: int = 0,
    max_nodes: int | None = None,
    cancel_event: threading.Event | None = None,
    _emitted: list[int] | None = None,
) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Compilation cancelled")
    if depth > 48:
        return
    emitted = _emitted if _emitted is not None else [0]
    if max_nodes is not None and emitted[0] >= max_nodes:
        return
    lineno = getattr(node, "lineno", None)
    col_offset = getattr(node, "col_offset", None)
    if isinstance(lineno, int) and lineno >= 1:
        loc = (
            f"{lineno}:{col_offset + 1}"
            if isinstance(col_offset, int) and col_offset >= 0
            else str(lineno)
        )
    else:
        loc = "-"

    is_label = isinstance(node, _LABEL_NODE_TYPES)
    kind_tag = "L" if is_label else "I"
    indent = "" if is_label and depth <= 1 else ("  " * depth)
    out.append(f"{loc} | {kind_tag} | {indent}{_node_header(node)}")
    emitted[0] += 1

    for child in ast.iter_child_nodes(node):
        if max_nodes is not None and emitted[0] >= max_nodes:
            return
        # Skip empty marker nodes (Load, Store, Mult, Add, etc.) already inlined above.
        if not list(ast.iter_child_nodes(child)) and not getattr(child, "_fields", ()):
            continue
        _walk_ast(
            child,
            out,
            depth=depth + 1,
            max_nodes=max_nodes,
            cancel_event=cancel_event,
            _emitted=emitted,
        )


def format_python_ast_to_text(
    source_text: str,
    *,
    filename: str = "<stdin>",
    max_nodes: int | None = None,
    cancel_event: threading.Event | None = None,
) -> str:
    """Statically parse Python source into annotated AST lines (never executes code)."""
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Compilation cancelled")
    tree = ast.parse(source_text, filename=filename)
    lines: list[str] = [f"; file: {filename}"]
    _walk_ast(
        tree,
        lines,
        depth=0,
        max_nodes=max_nodes,
        cancel_event=cancel_event,
        _emitted=[0],
    )
    return "\n".join(lines) + "\n"


def parse_python_ast_text(raw_text: str, *, max_lines: int = 50_000) -> ParsedAssembly:
    """Pure parser converting annotated Python AST text into Schema v1 ``ParsedAssembly``."""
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

        m = _NODE_LINE_RE.match(raw_line)
        if not m:
            continue
        line_str = m.group("line")
        col_str = m.group("col")
        src_line = int(line_str) if line_str is not None else None
        src_col = int(col_str) if col_str is not None else None
        if src_line is not None and src_line < 1:
            src_line = None
        if src_col is not None and src_col < 1:
            src_col = None

        kind: LineKind = "label" if m.group("kind") == "L" else "instruction"
        if kind == "instruction":
            instruction_count += 1

        asm_lines.append(
            AsmLine(
                asm_line=len(asm_lines) + 1,
                text=m.group("text").rstrip(),
                kind=kind,
                source_file_id=0 if src_line is not None else None,
                source_line=src_line,
                source_col=src_col,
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
