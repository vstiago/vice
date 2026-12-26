"""Built-in Swift compiler adapter (``swiftc -emit-assembly -g``) (#309)."""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import replace

from vice_core.adapters.base import CompilerDescriptor
from vice_core.demangle import Demangler
from vice_core.flag_policy import SWIFT_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.process_utils import creation_flags
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

_SWIFT_MANGLED_RE = re.compile(r"^(?:_?\$[sS]|_T)[A-Za-z0-9_$]+$")
_LABEL_TEXT_RE = re.compile(r"^([A-Za-z_.$][A-Za-z0-9_.$]*):$")


def demangle_swift_symbols(
    symbols: Sequence[str],
    *,
    executable_override: str | None = None,
) -> dict[str, str]:
    """Batch-demangle Swift symbols via ``swift-demangle --compact`` when available."""
    unique = list(dict.fromkeys(s for s in symbols if _SWIFT_MANGLED_RE.match(s)))
    if not unique:
        return {}
    exe = executable_override or shutil.which("swift-demangle")
    if exe is None:
        return {}
    try:
        proc = subprocess.run(  # noqa: S603 - argv list, shell=False
            [exe, "--compact"],
            input="\n".join(unique) + "\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
            check=False,
            shell=False,
            creationflags=creation_flags(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    out_lines = proc.stdout.splitlines()
    mapping: dict[str, str] = {}
    for sym, dem in zip(unique, out_lines, strict=False):
        cleaned = dem.strip()
        if cleaned and cleaned != sym:
            mapping[sym] = cleaned
    return mapping


def _apply_swift_demangle(parsed: ParsedAssembly, demangle_map: dict[str, str]) -> ParsedAssembly:
    if not demangle_map:
        return parsed
    new_lines = []
    changed = False
    for ln in parsed.lines:
        if ln.kind == "label":
            m = _LABEL_TEXT_RE.match(ln.text.strip())
            if m and m.group(1) in demangle_map:
                new_lines.append(replace(ln, text=f"{demangle_map[m.group(1)]}:"))
                changed = True
                continue
        new_lines.append(ln)
    return replace(parsed, lines=tuple(new_lines)) if changed else parsed


class SwiftAdapter:
    """Compiles Swift sources via ``swiftc -emit-assembly -g -o {output} {input}``."""

    def __init__(
        self,
        *,
        adapter_id: str = "swift",
        executable_override: str | None = None,
        demangle_exe_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        self._id = adapter_id
        self._exe_override = executable_override
        self._demangle_exe_override = demangle_exe_override
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "Swift (swiftc -emit-assembly)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("swift",)

    def flag_policy(self) -> FlagPolicy:
        return SWIFT_POLICY

    def detect(self) -> CompilerDescriptor:
        resolved = self._exe_override or shutil.which("swiftc")
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=resolved or "swiftc",
            languages=self.languages,
            available=resolved is not None,
            target="swift",
            source="builtin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._exe_override or shutil.which("swiftc") or "swiftc"
        combined = (*project_args, *req.extra_args)
        opt_flag = () if any(a.startswith("-O") for a in combined) else ("-O",)
        argv = (
            exe,
            "-emit-assembly",
            "-g",
            *opt_flag,
            *combined,
            "-o",
            CommandSpec.output_placeholder,
            CommandSpec.input_placeholder,
        )
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="file",
            temp_suffix=".swift",
            cwd=cwd_override or req.cwd,
            target="swift",
            template_indices=(len(argv) - 2, len(argv) - 1),
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        parsed = parse_gas_assembly(
            raw_text,
            source_path=req.source_path,
            demangle=False,
            demangler=self._demangler,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            filter_unused_labels=req.filter_unused_labels,
            max_lines=req.max_lines,
        )
        if req.demangle:
            syms = [
                m.group(1)
                for ln in parsed.lines
                if ln.kind == "label" and (m := _LABEL_TEXT_RE.match(ln.text.strip()))
            ]
            dmap = demangle_swift_symbols(syms, executable_override=self._demangle_exe_override)
            parsed = _apply_swift_demangle(parsed, dmap)
        return parsed

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0] if spec.argv else "swiftc",
            target="swift",
            args=spec.argv[1:],
        )
