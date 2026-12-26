"""Built-in Haskell GHC adapters: native asm (``haskell``) & Core (``haskell-core``) (#311)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.flag_policy import HASKELL_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.ghc import parse_ghc_asm, parse_ghc_core
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo, Diagnostic


class _GhcBaseAdapter:
    """Shared GHC driver logic that confines `.hi`/`.o` outputs to a temp directory."""

    # Inline source directives can enable compile-time execution.
    safe_for_untrusted: bool = False

    def __init__(
        self,
        *,
        adapter_id: str,
        name: str,
        target: str,
        dump_flags: tuple[str, ...],
        executable_override: str | None = None,
    ) -> None:
        self._id = adapter_id
        self._name = name
        self._target = target
        self._dump_flags = dump_flags
        self._exe_override = executable_override

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._name

    @property
    def languages(self) -> tuple[str, ...]:
        return ("haskell",)

    def flag_policy(self) -> FlagPolicy:
        return HASKELL_POLICY

    def detect(self) -> CompilerDescriptor:
        resolved = self._exe_override or shutil.which("ghc")
        return CompilerDescriptor(
            id=self._id,
            name=self._name,
            executable=resolved or "ghc",
            languages=self.languages,
            available=resolved is not None,
            target=self._target,
            source="builtin",
        )

    def build_command(
        self,
        req: CompileRequest,
        *,
        project_args: Sequence[str] = (),
        cwd_override: str | None = None,
    ) -> CommandSpec:
        exe = self._exe_override or shutil.which("ghc") or "ghc"
        combined = (*project_args, *req.extra_args)
        opt = () if any(a.startswith("-O") for a in combined) else ("-O2",)
        src = req.source_path or "Main.hs"
        argv = (exe, "-fforce-recomp", *self._dump_flags, *opt, *combined, "-c", src)
        ext = ".lhs" if (req.source_path or "").lower().endswith(".lhs") else ".hs"
        return CommandSpec(
            argv=argv,
            input_mode="file",
            output_mode="stdout",
            temp_suffix=ext,
            cwd=cwd_override or req.cwd,
            target=self._target,
        )

    def _extract_extra(self, spec: CommandSpec, fallback: Sequence[str]) -> tuple[str, ...]:
        argv = list(spec.argv)
        try:
            c_idx = argv.index("-c")
            prefix_end = 2 + len(self._dump_flags)
            if prefix_end <= c_idx:
                return tuple(argv[prefix_end:c_idx])
        except ValueError:
            pass
        return tuple(fallback)

    def execute(
        self,
        req: CompileRequest,
        spec: CommandSpec,
        *,
        project_args: Sequence[str] | None = None,
        cancel_event: threading.Event | None = None,
        on_process_start: Callable[[subprocess.Popen[bytes]], None] | None = None,
    ) -> RunResult:
        exe = self._exe_override or shutil.which("ghc") or "ghc"
        if project_args is not None:
            combined = (*project_args, *req.extra_args)
            opt = () if any(a.startswith("-O") for a in combined) else ("-O2",)
            extra: tuple[str, ...] = (*opt, *combined)
        else:
            extra = self._extract_extra(spec, req.extra_args)
        ext = ".lhs" if (req.source_path or "").lower().endswith(".lhs") else ".hs"
        raw_name = Path(req.source_path).name if req.source_path else f"Main{ext}"
        stem = Path(raw_name).stem or "Main"
        if not stem.replace("_", "").isalnum():
            stem = "Main"
        with tempfile.TemporaryDirectory(prefix="vice-ghc-", ignore_cleanup_errors=True) as tmpdir:
            src_file = Path(tmpdir) / f"{stem}{ext}"
            src_file.write_text(req.source_text, encoding="utf-8")
            run_spec = CommandSpec(
                argv=(
                    exe,
                    "-fforce-recomp",
                    *self._dump_flags,
                    "-outputdir",
                    tmpdir,
                    *extra,
                    "-c",
                    str(src_file),
                ),
                input_mode="file",
                output_mode="stdout",
                cwd=tmpdir,
                target=self._target,
            )
            return run_command_spec(
                run_spec,
                req.source_text,
                timeout_ms=req.timeout_ms,
                max_output_bytes=req.max_output_bytes,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        return CompilerInfo(
            id=self._id,
            executable=spec.argv[0] if spec.argv else "ghc",
            target=self._target,
            args=spec.argv[1:],
        )


class HaskellAsmAdapter(_GhcBaseAdapter):
    """Primary Haskell adapter showing GHC native assembly (``-ddump-asm``)."""

    def __init__(
        self,
        *,
        adapter_id: str = "haskell",
        executable_override: str | None = None,
    ) -> None:
        super().__init__(
            adapter_id=adapter_id,
            name="Haskell (GHC -ddump-asm)",
            target="ghc-asm",
            dump_flags=("-ddump-asm", "-dsuppress-uniques", "-g2"),
            executable_override=executable_override,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_ghc_asm(
            raw_text,
            source_path=req.source_path,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            filter_unused_labels=req.filter_unused_labels,
            max_lines=req.max_lines,
        )


class HaskellCoreAdapter(_GhcBaseAdapter):
    """Auxiliary Haskell adapter showing GHC Core (``-ddump-simpl``)."""

    def __init__(
        self,
        *,
        adapter_id: str = "haskell-core",
        executable_override: str | None = None,
    ) -> None:
        super().__init__(
            adapter_id=adapter_id,
            name="Haskell Core (GHC -ddump-simpl)",
            target="ghc-core",
            dump_flags=("-ddump-simpl", "-dsuppress-all"),
            executable_override=executable_override,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_ghc_core(
            raw_text,
            primary_file=req.source_path or "Main.hs",
            max_lines=req.max_lines,
        )
