"""C/C++ preprocessor expansion adapter (``clang -E`` / ``gcc -E``) for ``:VicePreprocess``."""

from __future__ import annotations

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
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.preprocess import parse_preprocessed_output as parse_preprocessed_output
from vice_core.schema import CommandSpec, CompileRequest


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
