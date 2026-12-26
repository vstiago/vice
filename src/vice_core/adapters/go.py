"""Built-in Go compiler adapter (``go tool compile -S``)."""

from __future__ import annotations

import re
import shutil
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import GO_POLICY, FlagPolicy
from vice_core.parsers.gas import ParsedAssembly
from vice_core.parsers.plan9 import parse_plan9_assembly
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

_GO_ERR_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\r\n]+?):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?P<msg>.+?)\s*$"
)


class GoAdapter:
    """Compiles Go sources via ``go tool compile -S`` and parses Plan 9 assembly."""

    def __init__(
        self,
        *,
        adapter_id: str = "go",
        executable_override: str | None = None,
    ) -> None:
        self._id = adapter_id
        self._executable_override = executable_override

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return "Go (go tool compile -S)"

    @property
    def languages(self) -> tuple[str, ...]:
        return ("go",)

    def detect(self) -> CompilerDescriptor:
        resolved = self._executable_override or shutil.which("go")
        return CompilerDescriptor(
            id=self._id,
            name=self.name,
            executable=resolved or "go",
            languages=self.languages,
            available=resolved is not None,
            version="",
            target="",
            source="builtin",
        )

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return GO_POLICY

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._executable_override or shutil.which("go") or "go"
        argv = (exe, "tool", "compile", "-S", *project_args, *req.extra_args, "{input}")
        cwd = cwd_override or req.cwd
        if cwd is None and req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                cwd = str(parent)
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="stdout",
            cwd=cwd,
            temp_suffix=".go",
            template_indices=(len(argv) - 1,),
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_plan9_assembly(
            raw_text,
            source_path=req.source_path,
            filter_directives=req.filter_directives,
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        out: list[Diagnostic] = []
        for raw in stderr.replace("\r\n", "\n").splitlines():
            m = _GO_ERR_RE.match(raw.strip())
            if not m:
                continue
            lnum = int(m.group("line"))
            cstr = m.group("col")
            out.append(
                Diagnostic(
                    file=m.group("file").strip(),
                    line=lnum if lnum >= 1 else None,
                    col=int(cstr) if cstr and int(cstr) >= 1 else None,
                    severity="error",
                    message=m.group("msg").strip(),
                )
            )
        return tuple(out)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0],
            version="",
            target=spec.target,
            args=spec.argv[1:],
        )
