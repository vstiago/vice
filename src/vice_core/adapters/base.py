"""Compiler adapter protocol and metadata descriptors."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from vice_core.parsers.gas import ParsedAssembly
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

AdapterSource = Literal["builtin", "user", "plugin"]


@dataclass(frozen=True)
class CompilerDescriptor:
    """Discovery metadata for an installed or configured compiler adapter."""

    id: str
    name: str
    executable: str
    languages: tuple[str, ...]
    available: bool
    version: str = ""
    target: str = ""
    source: AdapterSource = "builtin"

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "executable": self.executable,
            "languages": list(self.languages),
            "available": self.available,
            "version": self.version,
            "target": self.target,
            "source": self.source,
        }


class CompilerAdapter(Protocol):
    """Contract implemented by built-in and custom compiler adapters."""

    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...

    @property
    def languages(self) -> tuple[str, ...]: ...

    def detect(self) -> CompilerDescriptor: ...

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec: ...

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly: ...

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]: ...

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo: ...
