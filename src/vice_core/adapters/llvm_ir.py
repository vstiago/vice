"""LLVM IR adapter (``clang -S -emit-llvm -g1``) validating the abstract View."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.c_cpp import (
    ClangAdapter,
    _has_debug_flag,
    extract_explicit_target,
    infer_c_cpp_language,
)
from vice_core.demangle import Demangler
from vice_core.flag_policy import GNU_CC_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.llvm_ir import parse_llvm_ir
from vice_core.schema import CommandSpec, CompileRequest


class LlvmIrAdapter(ClangAdapter):
    """Emits textual LLVM IR via Clang and maps ``!dbg`` locations to source lines."""

    #: Remarks are collected on the assembly pane (``clang``); the IR view stays lean.
    supports_remarks = False
    remarks_unsupported_reason = "remarks are collected by the clang assembly view"

    def __init__(
        self,
        *,
        adapter_id: str = "llvm-ir",
        default_lang: str = "c++",
        executable_override: str | None = None,
        target_override: str | None = None,
        version_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        super().__init__(
            adapter_id=adapter_id,
            default_lang=default_lang,
            executable_override=executable_override,
            target_override=target_override,
            version_override=version_override,
            demangler=demangler,
        )
        self._name = "Clang LLVM IR (-emit-llvm)"

    def flag_policy(self) -> FlagPolicy:
        """Allowlist for flags from untrusted callers (see vice_core.flag_policy)."""
        return GNU_CC_POLICY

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
        _, default_target = self._get_version_and_target(exe)

        combined_user_args = [*project_args, *req.extra_args]
        effective_target = extract_explicit_target(combined_user_args) or default_target

        argv: list[str] = [exe, "-S", "-emit-llvm"]
        if not _has_debug_flag(combined_user_args):
            argv.append("-g1")
        argv.append("-fno-color-diagnostics")

        source_dir: str | None = None
        if req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                source_dir = str(parent)
                argv.extend(["-iquote", source_dir])

        argv.extend(combined_user_args)
        if "-x" not in combined_user_args:
            argv.extend(["-x", lang])
        argv.extend(["-", "-o", "-"])

        cwd = cwd_override or req.cwd or source_dir
        return CommandSpec(
            argv=tuple(argv),
            input_mode="stdin",
            output_mode="stdout",
            cwd=cwd,
            stdin_filename="<stdin>",
            target=effective_target,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        return parse_llvm_ir(
            raw_text,
            source_path="<stdin>",
            demangle=req.demangle,
            demangler=self._demangler,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            max_lines=req.max_lines,
        )
