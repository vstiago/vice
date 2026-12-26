"""C/C++ preprocessor expansion adapter (``clang -E`` / ``gcc -E``) for ``:VicePreprocess``."""

from __future__ import annotations

import re
import shutil
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.c_cpp import (
    ClangAdapter,
    GccAdapter,
    infer_c_cpp_language,
)
from vice_core.demangle import Demangler
from vice_core.flag_policy import PREPROCESS_POLICY, FlagPolicy
from vice_core.parsers.gas import ParsedAssembly
from vice_core.schema import AsmLine, CommandSpec, CompileRequest, LineKind, LineMappings

# Standard GCC/Clang preprocessor linemarker: `# 12 "path/to/file.cpp" 1 3`
_LINEMARKER_RE = re.compile(
    r'^#\s+(?P<line>\d+)\s+"(?P<file>(?:[^"\\]|\\.)*)"(?:\s+(?P<flags>.*))?$'
)


def _unescape_path(raw: str) -> str:
    return raw.replace("\\\\", "\\").replace('\\"', '"')


def _is_primary_file(path: str, primary_file: str) -> bool:
    norm = path.replace("\\", "/")
    if norm in ("<stdin>", "<command-line>", "<built-in>"):
        return norm == "<stdin>"
    if primary_file and primary_file != "<stdin>":
        p_norm = primary_file.replace("\\", "/")
        if norm == p_norm or norm.endswith("/" + Path(p_norm).name):
            return True
    return False


def parse_preprocessed_output(
    raw_text: str,
    *,
    primary_file: str = "<stdin>",
    filter_system_headers: bool = True,
    max_lines: int = 50_000,
) -> ParsedAssembly:
    """Parse ``clang -E`` / ``gcc -E`` output into Schema v1 ``ParsedAssembly``."""
    files: list[str] = [primary_file]
    file_to_id: dict[str, int] = {primary_file: 0}

    cur_file_id: int | None = 0
    cur_line: int | None = 1
    in_system_header = False
    skipped_system_lines = 0
    truncated = False
    out_lines: list[AsmLine] = []

    def _file_id(path: str) -> int:
        if _is_primary_file(path, primary_file):
            return 0
        existing = file_to_id.get(path)
        if existing is not None:
            return existing
        fid = len(files)
        files.append(path)
        file_to_id[path] = fid
        return fid

    def _flush_skipped() -> None:
        nonlocal skipped_system_lines
        if skipped_system_lines > 0 and len(out_lines) < max_lines:
            out_lines.append(
                AsmLine(
                    asm_line=len(out_lines) + 1,
                    text=f"// ... ({skipped_system_lines} system header lines omitted)",
                    kind="comment",
                    source_file_id=None,
                    source_line=None,
                )
            )
            skipped_system_lines = 0

    for raw in raw_text.replace("\r\n", "\n").splitlines():
        m = _LINEMARKER_RE.match(raw)
        if m is not None:
            line_num = int(m.group("line"))
            fname = _unescape_path(m.group("file"))
            flags = set((m.group("flags") or "").split())
            is_builtin = fname in ("<built-in>", "<command-line>")
            in_system_header = is_builtin or ("3" in flags)
            if not in_system_header:
                _flush_skipped()
                if line_num > 0:
                    cur_file_id = _file_id(fname)
                    cur_line = line_num
                else:
                    cur_file_id = None
                    cur_line = None
            else:
                cur_file_id = None
                cur_line = None
            continue

        if filter_system_headers and in_system_header:
            if raw.strip():
                skipped_system_lines += 1
            continue

        if len(out_lines) >= max_lines:
            truncated = True
            break

        text = raw.rstrip()
        if not text and (not out_lines or out_lines[-1].text == ""):
            if cur_line is not None:
                cur_line += 1
            continue

        kind: LineKind = "comment" if text.lstrip().startswith("//") else "instruction"
        out_lines.append(
            AsmLine(
                asm_line=len(out_lines) + 1,
                text=text,
                kind=kind,
                source_file_id=cur_file_id if cur_line is not None and cur_line > 0 else None,
                source_line=(
                    cur_line
                    if cur_file_id is not None and cur_line is not None and cur_line > 0
                    else None
                ),
            )
        )
        if cur_line is not None:
            cur_line += 1

    _flush_skipped()
    lines_tuple = tuple(out_lines)
    return ParsedAssembly(
        files=tuple(files),
        lines=lines_tuple,
        mappings=LineMappings.from_lines(lines_tuple, primary_file_id=0),
        instruction_count=sum(
            1 for ln in lines_tuple if ln.kind == "instruction" and ln.text.strip()
        ),
        truncated=truncated,
    )


class PreprocessAdapter(ClangAdapter):
    """Runs C/C++ preprocessor (``clang -E`` or fallback ``gcc -E``) for live macro inspection."""

    #: Preprocessing runs no optimization passes.
    supports_remarks = False
    remarks_unsupported_reason = "the preprocess view runs no optimization passes"

    def __init__(
        self,
        *,
        adapter_id: str = "preprocess",
        default_lang: str = "c++",
        executable_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        super().__init__(
            adapter_id=adapter_id,
            default_lang=default_lang,
            executable_override=executable_override,
            demangler=demangler,
        )
        self._name = "C/C++ Preprocessor (-E)"

    def _resolve_driver(self, lang: str) -> str:
        exe = super()._resolve_driver(lang)
        if shutil.which(exe) or Path(exe).is_file():
            return exe
        gcc = GccAdapter(default_lang=lang)
        gcc_exe = gcc._resolve_driver(lang)
        if shutil.which(gcc_exe) or Path(gcc_exe).is_file():
            return gcc_exe
        return exe

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return PREPROCESS_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        lang = infer_c_cpp_language(
            filetype=req.filetype,
            source_path=req.source_path,
            default_lang=self._default_lang,
        )
        exe = self._resolve_driver(lang)
        version, default_target = self._get_version_and_target(exe)
        combined = [*project_args, *req.extra_args]
        if version or self._version_override:
            is_clang = self._is_clang(version=version, exe=exe)
        else:
            is_clang = "clang" in Path(exe).stem.lower()
        no_color = "-fno-color-diagnostics" if is_clang else "-fdiagnostics-color=never"

        argv: list[str] = [exe, "-E", no_color]
        source_dir: str | None = None
        if req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                source_dir = str(parent)
                argv.extend(["-iquote", source_dir])

        argv.extend(combined)
        if "-x" not in combined:
            argv.extend(["-x", lang])
        argv.extend(["-", "-o", "-"])

        return CommandSpec(
            argv=tuple(argv),
            input_mode="stdin",
            output_mode="stdout",
            cwd=cwd_override or req.cwd or source_dir,
            stdin_filename="<stdin>",
            target=default_target,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_preprocessed_output(
            raw_text,
            primary_file="<stdin>",
            filter_system_headers=req.filter_directives,
            max_lines=req.max_lines,
        )
