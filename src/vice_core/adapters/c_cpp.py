"""Built-in GCC/G++ and Clang/Clang++ compiler adapters.

Handles:
- Driver selection (``gcc``/``g++`` and ``clang``/``clang++``) from filetype & extension
- Unnamed buffers and ``.h``/``.hpp`` headers
- Stdin piping with ``-iquote <source_dir>`` so relative ``#include``s resolve
- Architecture-aware ``-masm=intel`` gating (x86/x86-64 targets only; never ARM64/RISC-V)
- Opt-in optimization remarks (``CompileRequest.remarks``): Clang
  ``-fsave-optimization-record -foptimization-record-file=<tmp>`` and GCC
  ``-fopt-info-all=<tmp>``, where ``<tmp>`` is always a runner-owned temp file
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.demangle import Demangler
from vice_core.flag_policy import GNU_CC_POLICY, FlagPolicy
from vice_core.parsers._common import ParsedAssembly
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import parse_gas_assembly
from vice_core.parsers.opt_remarks import (
    MAX_REMARKS,
    RawRemark,
    parse_clang_rpass,
    parse_gcc_opt_info,
    parse_optimization_records,
)
from vice_core.process_utils import creation_flags, find_llvm_tool, probe_compiler_cached
from vice_core.schema import AbiKind, CommandSpec, CompileRequest, CompilerInfo, Diagnostic

#: Placeholder substituted by the runner with a private temp record-file path.
REMARKS_PLACEHOLDER = "{remarks}"

_C_EXTENSIONS: frozenset[str] = frozenset({".c"})
_CPP_EXTENSIONS: frozenset[str] = frozenset(
    {".cc", ".cpp", ".cxx", ".c++", ".hh", ".hpp", ".hxx", ".h++", ".ipp", ".tpp"}
)
_C_FILETYPES: frozenset[str] = frozenset({"c"})
_CPP_FILETYPES: frozenset[str] = frozenset({"cpp", "c++", "cxx", "cc"})

_X86_PREFIXES: tuple[str, ...] = ("x86_64", "amd64", "i386", "i486", "i586", "i686", "x86")
_NON_X86_PREFIXES: tuple[str, ...] = (
    "aarch64",
    "arm64",
    "arm",
    "thumb",
    "riscv",
    "wasm",
    "mips",
    "powerpc",
    "ppc",
    "s390",
    "sparc",
    "loongarch",
)


def _creation_flags() -> int:
    return creation_flags()


def _find_compiler(name: str) -> str | None:
    if name in ("clang", "clang++"):
        return find_llvm_tool((name,))
    return find_llvm_tool((name,)) if name.startswith("llvm-") else _which_only(name)


def _which_only(name: str) -> str | None:
    return shutil.which(name)


def _probe_compiler(executable: str, *, allow_dumpmachine: bool = True) -> tuple[str, str]:
    """Return cached ``(version_line, target_triple)`` for a compiler executable."""
    return probe_compiler_cached(executable, allow_dumpmachine=allow_dumpmachine)


def infer_c_cpp_language(
    *,
    filetype: str | None,
    source_path: str | None,
    default_lang: str = "c++",
) -> str:
    """Infer ``'c'`` or ``'c++'`` from editor filetype and/or source file extension."""
    if filetype:
        ft = filetype.strip().lower()
        if ft in _C_FILETYPES:
            return "c"
        if ft in _CPP_FILETYPES:
            return "c++"
    if source_path:
        ext = Path(source_path).suffix.lower()
        if ext in _C_EXTENSIONS:
            return "c"
        if ext in _CPP_EXTENSIONS:
            return "c++"
    return default_lang


def extract_explicit_target(args: Sequence[str]) -> str | None:
    """Return target triple if explicitly passed via ``--target=...`` or ``-target ...``."""
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg.startswith("--target="):
            return arg.split("=", 1)[1].strip()
        if arg in ("-target", "--target") and idx + 1 < len(args):
            return args[idx + 1].strip()
        idx += 1
    return None


def is_x86_target(target: str) -> bool:
    """Return True if ``target`` is x86/x86-64 (safe for ``-masm=intel``)."""
    lowered = target.strip().lower()
    if not lowered:
        # Unknown target: fall back to host CPU check.
        return sys.platform in ("win32", "linux", "darwin") and (
            "amd64" in _host_arch() or "x86" in _host_arch() or "i686" in _host_arch()
        )
    if any(lowered.startswith(prefix) for prefix in _NON_X86_PREFIXES):
        return False
    return any(lowered.startswith(prefix) for prefix in _X86_PREFIXES)


def _host_arch() -> str:
    import platform

    return platform.machine().lower()


def _has_flag(args: Sequence[str], prefix: str) -> bool:
    return any(arg == prefix or arg.startswith(prefix) for arg in args)


def _has_debug_flag(args: Sequence[str]) -> bool:
    return any(arg == "-g" or (arg.startswith("-g") and not arg.startswith("-g0")) for arg in args)


class _GnuStyleAdapter:
    """Base adapter for GCC and Clang family compilers."""

    supports_remarks = True

    def __init__(
        self,
        *,
        adapter_id: str,
        display_name: str,
        c_driver: str,
        cpp_driver: str,
        default_lang: str = "c++",
        executable_override: str | None = None,
        target_override: str | None = None,
        version_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        self._id = adapter_id
        self._name = display_name
        self._c_driver = c_driver
        self._cpp_driver = cpp_driver
        self._default_lang = default_lang
        self._executable_override = executable_override
        self._target_override = target_override
        self._version_override = version_override
        self._demangler = demangler

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._name

    @property
    def languages(self) -> tuple[str, ...]:
        return ("c", "cpp")

    @property
    def demangler(self) -> Demangler | None:
        return self._demangler

    def _resolve_driver(self, lang: str) -> str:
        if self._executable_override:
            return self._executable_override
        preferred = self._cpp_driver if lang == "c++" else self._c_driver
        fallback = self._c_driver if lang == "c++" else self._cpp_driver
        return _find_compiler(preferred) or _find_compiler(fallback) or preferred

    def _get_version_and_target(self, executable: str) -> tuple[str, str]:
        if self._version_override is not None or self._target_override is not None:
            return (self._version_override or "", self._target_override or "")
        return _probe_compiler(executable)

    def detect(self) -> CompilerDescriptor:
        exe = self._resolve_driver(self._default_lang)
        resolved = (
            self._executable_override
            or _find_compiler(self._cpp_driver)
            or _find_compiler(self._c_driver)
        )
        available = resolved is not None
        version, target = self._get_version_and_target(exe) if available else ("", "")
        return CompilerDescriptor(
            id=self._id,
            name=self._name,
            executable=exe,
            languages=self.languages,
            available=available,
            version=version,
            target=target,
            source="builtin",
        )

    def _is_clang(self, *, version: str = "", exe: str | None = None) -> bool:
        if "clang" in self._id:
            return True
        if version:
            return "clang" in version.lower()
        if self._version_override:
            return "clang" in self._version_override.lower()
        if exe is not None:
            probed_version, _ = self._get_version_and_target(exe)
            return "clang" in probed_version.lower()
        return False

    def remark_args(
        self, req: CompileRequest, *, version: str = "", exe: str | None = None
    ) -> list[str]:
        """Return compiler flags that write optimization records to the runner temp file."""
        if req.remarks == "off":
            return []
        if self._is_clang(version=version, exe=exe):
            return [
                "-fsave-optimization-record",
                f"-foptimization-record-file={REMARKS_PLACEHOLDER}",
            ]
        return [f"-fopt-info-all={REMARKS_PLACEHOLDER}"]

    def parse_remarks(self, remarks_text: str, stderr: str, req: CompileRequest) -> list[RawRemark]:
        """Parse the optimization record file (falling back to Clang ``-Rpass*`` stderr)."""
        is_clang = self._is_clang()
        if not is_clang and not self._version_override:
            lang = infer_c_cpp_language(
                filetype=req.filetype,
                source_path=req.source_path,
                default_lang=self._default_lang,
            )
            is_clang = self._is_clang(exe=self._resolve_driver(lang))
        if is_clang:
            if remarks_text.strip():
                return parse_optimization_records(
                    remarks_text, mode=req.remarks, limit=MAX_REMARKS + 1
                )
            return parse_clang_rpass(stderr, mode=req.remarks, limit=MAX_REMARKS + 1)
        return parse_gcc_opt_info(remarks_text, mode=req.remarks, limit=MAX_REMARKS + 1)

    def _no_color_flag(self) -> str:
        return "-fno-color-diagnostics" if "clang" in self._id else "-fdiagnostics-color=never"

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
        version, default_target = self._get_version_and_target(exe)

        combined_user_args = [*project_args, *req.extra_args]
        explicit_target = extract_explicit_target(combined_user_args)
        effective_target = explicit_target or default_target

        argv: list[str] = [exe, "-S"]
        if not _has_debug_flag(combined_user_args):
            argv.append("-g1")
        argv.append(self._no_color_flag())

        # Gate -masm=intel strictly to x86/x86-64 targets (passing it on ARM64 errors).
        if (
            req.syntax in ("intel", "att")
            and not _has_flag(combined_user_args, "-masm=")
            and is_x86_target(effective_target)
        ):
            argv.append(f"-masm={req.syntax}")

        # Preserve relative `#include "..."` lookups when piping unsaved buffers via stdin.
        source_dir: str | None = None
        if req.source_path:
            parent = Path(req.source_path).parent
            if str(parent) not in ("", "."):
                source_dir = str(parent)
                argv.extend(["-iquote", source_dir])

        argv.extend(combined_user_args)
        remark_start = len(argv)
        remark_flags = self.remark_args(req, version=version, exe=exe)
        argv.extend(remark_flags)
        template_indices = tuple(range(remark_start, len(argv)))

        # Ensure `-x <lang>` is set for stdin compilation unless user explicitly overrode `-x`.
        has_x = any(
            arg == "-x" or (arg.startswith("-x") and len(arg) > 2) for arg in combined_user_args
        )
        if not has_x:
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
            remarks_placeholder=REMARKS_PLACEHOLDER if remark_flags else "",
            template_indices=template_indices,
        )

    def parse_assembly(self, raw_text: str, req: CompileRequest) -> ParsedAssembly:
        abi: AbiKind = "auto"
        return parse_gas_assembly(
            raw_text,
            source_path="<stdin>",
            demangle=req.demangle,
            abi=abi,
            demangler=self._demangler,
            filter_directives=req.filter_directives,
            filter_comments=req.filter_comments,
            filter_unused_labels=req.filter_unused_labels,
            max_lines=req.max_lines,
        )

    def parse_diagnostics(self, stderr: str, req: CompileRequest) -> tuple[Diagnostic, ...]:
        _ = req
        return parse_stderr_diagnostics(stderr)

    def compiler_info(self, spec: CommandSpec) -> CompilerInfo:
        exe = spec.argv[0]
        version, probed_target = self._get_version_and_target(exe)
        return CompilerInfo(
            id=self._id,
            executable=exe,
            version=version,
            target=spec.target or probed_target,
            args=spec.argv[1:],
        )


class ClangAdapter(_GnuStyleAdapter):
    """LLVM Clang / Clang++ compiler adapter."""

    def __init__(
        self,
        *,
        adapter_id: str = "clang",
        default_lang: str = "c++",
        executable_override: str | None = None,
        target_override: str | None = None,
        version_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        super().__init__(
            adapter_id=adapter_id,
            display_name="Clang / Clang++",
            c_driver="clang",
            cpp_driver="clang++",
            default_lang=default_lang,
            executable_override=executable_override,
            target_override=target_override,
            version_override=version_override,
            demangler=demangler,
        )


class GccAdapter(_GnuStyleAdapter):
    """GNU GCC / G++ compiler adapter."""

    def __init__(
        self,
        *,
        adapter_id: str = "gcc",
        default_lang: str = "c++",
        executable_override: str | None = None,
        target_override: str | None = None,
        version_override: str | None = None,
        demangler: Demangler | None = None,
    ) -> None:
        super().__init__(
            adapter_id=adapter_id,
            display_name="GCC / G++",
            c_driver="gcc",
            cpp_driver="g++",
            default_lang=default_lang,
            executable_override=executable_override,
            target_override=target_override,
            version_override=version_override,
            demangler=demangler,
        )
