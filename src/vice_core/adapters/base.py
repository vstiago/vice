"""Compiler adapter protocol and metadata descriptors."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from vice_core.parsers._common import ParsedAssembly
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic

if TYPE_CHECKING:
    import subprocess
    import threading

    from vice_core.demangle import Demangler
    from vice_core.flag_policy import FlagPolicy
    from vice_core.parsers.opt_remarks import RawRemark
    from vice_core.runner import RunResult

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


@runtime_checkable
class ExecutableAdapter(Protocol):
    """Optional hook for adapters that run their own compilation pipeline."""

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult: ...


class ProjectArgsExecutableAdapter(Protocol):
    """Static contract for ``execute()`` implementations that also accept ``project_args``.

    Intentionally not ``@runtime_checkable`` because Python only checks method
    presence (not parameter names) at runtime; dispatch callers must identify
    implementations explicitly rather than via ``isinstance(..., ProjectArgsExecutableAdapter)``.
    """

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        project_args: Sequence[str] = (),
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult: ...


@runtime_checkable
class FlagPolicyAdapter(Protocol):
    """Optional hook declaring an untrusted-caller flag allowlist policy."""

    def flag_policy(self) -> FlagPolicy | None: ...


@runtime_checkable
class RemarksAdapter(Protocol):
    """Optional hook for adapters that parse compiler optimization remarks."""

    def parse_remarks(
        self, remarks_text: str, stderr: str, req: CompileRequest
    ) -> list[RawRemark]: ...


@runtime_checkable
class SupportsRemarksFlag(Protocol):
    """Optional class/instance flag indicating whether remarks are supported."""

    supports_remarks: bool


@runtime_checkable
class RemarksUnsupportedInfo(Protocol):
    """Optional human-readable explanation when remarks are not supported."""

    remarks_unsupported_reason: str


@runtime_checkable
class ProjectNoticesAdapter(Protocol):
    """Optional hook returning diagnostic notices about project trust context."""

    def project_notices(
        self, req: CompileRequest, *, trusted_root: Path | None = None
    ) -> tuple[Diagnostic, ...]: ...


class TrustedRootBuildCommand(Protocol):
    """Static contract for ``build_command()`` implementations accepting ``trusted_root``.

    Intentionally not ``@runtime_checkable`` because Python only checks method
    presence (not parameter names) at runtime; dispatch callers must identify
    implementations explicitly rather than via ``isinstance(..., TrustedRootBuildCommand)``.
    """

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
        trusted_root: Path | None = None,
    ) -> CommandSpec: ...


@runtime_checkable
class DemanglerAware(Protocol):
    """Optional hook exposing an adapter's configured symbol demangler."""

    @property
    def demangler(self) -> Demangler | None: ...


@runtime_checkable
class UntrustedSafetyAware(Protocol):
    """Optional class/instance flag indicating safety for untrusted callers."""

    safe_for_untrusted: bool


def is_safe_for_untrusted(adapter: object) -> bool:
    """Return whether ``adapter`` is permitted in untrusted caller contexts (MCP / CI)."""
    if isinstance(adapter, UntrustedSafetyAware):
        return adapter.safe_for_untrusted is True
    return True
