"""Built-in GCC/G++ and Clang/Clang++ compiler adapters.

Handles:
- Driver selection (``gcc``/``g++`` and ``clang``/``clang++``) from filetype & extension
- Unnamed buffers and ``.h``/``.hpp`` headers
- Stdin piping with ``-iquote <source_dir>`` so relative ``#include``s resolve
- Architecture-aware ``-masm=intel`` gating (x86/x86-64 targets only; never ARM64/RISC-V)
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from vice_core.adapters.base import CompilerDescriptor
from vice_core.demangle import Demangler
from vice_core.parsers.diagnostics import parse_diagnostics as parse_stderr_diagnostics
from vice_core.parsers.gas import ParsedAssembly, parse_gas_assembly
from vice_core.schema import AbiKind, CommandSpec, CompileRequest, CompilerInfo, Diagnostic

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
    if sys.platform == "win32":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def _find_compiler(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "win32" and name in ("clang", "clang++"):
        candidate = Path(rf"C:\Program Files\LLVM\bin\{name}.exe")
        if candidate.is_file():
            return str(candidate)
    return None


def _probe_compiler(executable: str) -> tuple[str, str]:
    """Return ``(version_line, target_triple)`` for a GCC/Clang executable."""
    try:
        proc = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            timeout=10.0,
            shell=False,
            creationflags=_creation_flags(),
        )
    except (OSError, subprocess.SubprocessError):
        return "", ""
    if proc.returncode != 0:
        return "", ""
    lines = proc.stdout.decode("utf-8", errors="replace").splitlines()
    version = lines[0].strip() if lines else ""
    target = ""
    for line in lines[1:5]:
        stripped = line.strip()
        if stripped.lower().startswith("target:"):
            target = stripped.split(":", 1)[1].strip()
            break
    if not target:
        try:
            dm = subprocess.run(
                [executable, "-dumpmachine"],
                capture_output=True,
                timeout=10.0,
                shell=False,
                creationflags=_creation_flags(),
            )
            if dm.returncode == 0:
                target = dm.stdout.decode("utf-8", errors="replace").strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return version, target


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
        self._probe_cache: dict[str, tuple[str, str]] = {}

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._name

    @property
    def languages(self) -> tuple[str, ...]:
        return ("c", "cpp")

    def _resolve_driver(self, lang: str) -> str:
        if self._executable_override:
            return self._executable_override
        preferred = self._cpp_driver if lang == "c++" else self._c_driver
        fallback = self._c_driver if lang == "c++" else self._cpp_driver
        return _find_compiler(preferred) or _find_compiler(fallback) or preferred

    def _get_version_and_target(self, executable: str) -> tuple[str, str]:
        if self._version_override is not None or self._target_override is not None:
            return (self._version_override or "", self._target_override or "")
        cached = self._probe_cache.get(executable)
        if cached is not None:
            return cached
        probed = _probe_compiler(executable)
        self._probe_cache[executable] = probed
        return probed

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

    def _no_color_flag(self) -> str:
        return "-fno-color-diagnostics" if "clang" in self._id else "-fdiagnostics-color=never"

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

        # Ensure `-x <lang>` is set for stdin compilation unless user explicitly overrode `-x`.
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
