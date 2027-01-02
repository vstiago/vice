"""Pure compiler optimization-level flag rewriter shared across editors and RPC.

Rewrites optimization-level flags (``0``, ``1``, ``2``, ``3``, ``s``, ``z``, ``g``)
for GNU/Clang, CUDA, AMDGPU, SPIR-V, LuaJIT, MSVC, rustc, Python bytecode/AST,
Zig, Swift, OCaml, Haskell, Nim, and Odin while preserving all unrelated compiler
flags and honoring each adapter's :class:`~vice_core.flag_policy.FlagPolicy`.

Zero runtime dependencies (Python stdlib only).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from vice_core.registry import _BUILTIN_ALIASES

VALID_OPT_LEVELS: tuple[str, ...] = ("0", "1", "2", "3", "s", "z", "g")
_VALID_OPT_LEVEL_SET: frozenset[str] = frozenset(VALID_OPT_LEVELS)

_NO_OPT_FLAG_COMPILERS: frozenset[str] = frozenset({"go", "java", "node-v8", "sqlite", "mlir"})

_MSVC_LEVEL_MAP: dict[str, str] = {
    "0": "/Od",
    "1": "/O1",
    "2": "/O2",
    "3": "/O2",
    "s": "/O1",
    "z": "/O1",
    "g": "/Od",
}
_RUST_LEVEL_MAP: dict[str, str] = {
    "0": "0",
    "1": "1",
    "2": "2",
    "3": "3",
    "s": "s",
    "z": "z",
    "g": "0",
}
_PYTHON_LEVEL_MAP: dict[str, str | None] = {
    "0": None,
    "g": None,
    "1": "-O",
    "2": "-OO",
    "3": "-OO",
    "s": "-OO",
    "z": "-OO",
}
_CUDA_AMDGPU_LEVEL_MAP: dict[str, str] = {
    "0": "-O0",
    "1": "-O1",
    "2": "-O2",
    "3": "-O3",
    "s": "-Os",
    "z": "-Os",
    "g": "-O0",
}
_LUAJIT_LEVEL_MAP: dict[str, str] = {
    "0": "-O0",
    "1": "-O1",
    "2": "-O2",
    "3": "-O3",
    "s": "-O2",
    "z": "-O2",
    "g": "-O0",
}
_SPIRV_LEVEL_MAP: dict[str, str] = {
    "0": "-Od",
    "1": "-O1",
    "2": "-O2",
    "3": "-O3",
    "s": "-O2",
    "z": "-O2",
    "g": "-Od",
}
_ZIG_LEVEL_MAP: dict[str, str] = {
    "0": "-ODebug",
    "g": "-ODebug",
    "1": "-OReleaseSafe",
    "2": "-OReleaseFast",
    "3": "-OReleaseFast",
    "s": "-OReleaseSmall",
    "z": "-OReleaseSmall",
}
_SWIFT_LEVEL_MAP: dict[str, str] = {
    "0": "-Onone",
    "g": "-Onone",
    "1": "-O",
    "2": "-O",
    "3": "-O",
    "s": "-Osize",
    "z": "-Osize",
}
_OCAML_LEVEL_MAP: dict[str, str] = {
    "0": "-Oclassic",
    "g": "-Oclassic",
    "1": "-Oclassic",
    "2": "-O2",
    "3": "-O3",
    "s": "-O3",
    "z": "-O3",
}
_HASKELL_LEVEL_MAP: dict[str, str] = {
    "0": "-O0",
    "g": "-O0",
    "1": "-O1",
    "2": "-O2",
    "3": "-O2",
    "s": "-O2",
    "z": "-O2",
}
_NIM_LEVEL_MAP: dict[str, str] = {
    "0": "--opt:none",
    "g": "--opt:none",
    "1": "--opt:speed",
    "2": "--opt:speed",
    "3": "--opt:speed",
    "s": "--opt:size",
    "z": "--opt:size",
}
_ODIN_LEVEL_MAP: dict[str, str] = {
    "0": "-o:none",
    "g": "-o:minimal",
    "1": "-o:speed",
    "2": "-o:speed",
    "3": "-o:aggressive",
    "s": "-o:size",
    "z": "-o:size",
}

_GNU_OPT_RE = re.compile(r"^-O(?:[0-3sgz]|fast)?$")
_SPIRV_OPT_RE = re.compile(r"^-O(?:[0-3dsgz]|fast)?$")
_MSVC_OPT_RE = re.compile(r"^[/-]O(?:[0-3dszxgt]|fast)$")
_PYTHON_OPT_RE = re.compile(r"^(?:-O(?:O|[0-3sgz]|fast)?|--optimize=[0-2])$")
_ZIG_OPT_RE = re.compile(r"^-O(?:Debug|ReleaseSafe|ReleaseFast|ReleaseSmall|[0-3sgz]|fast)?$")
_ZIG_MODES: frozenset[str] = frozenset({"Debug", "ReleaseSafe", "ReleaseFast", "ReleaseSmall"})
_SWIFT_OPT_RE = re.compile(r"^-O(?:none|size|unchecked|[0-3sgz]|fast)?$")
_OCAML_OPT_RE = re.compile(r"^-O(?:classic|[0-3sgz]|fast)?$")
_NIM_OPT_RE = re.compile(r"^--?opt:(?:none|speed|size)$")
_ODIN_OPT_RE = re.compile(r"^--?o:(?:none|minimal|size|speed|aggressive)$")


def _canonical_compiler_id(compiler_id: str) -> str:
    raw_id = compiler_id.strip().lower()
    if raw_id == "golang":
        return "go"
    return _BUILTIN_ALIASES.get(raw_id, raw_id)


def supports_opt_level(compiler_id: str) -> bool:
    """Return ``True`` if ``compiler_id`` accepts optimization-level flags."""
    if not isinstance(compiler_id, str):
        raise ValueError("compiler_id must be a string")
    return _canonical_compiler_id(compiler_id) not in _NO_OPT_FLAG_COMPILERS


def normalize_opt_level(level: str) -> str:
    """Validate and normalize an optimization level to one of ``0, 1, 2, 3, s, z, g``.

    Accepts exact bare levels (e.g. ``"2"``, ``"s"``) as well as optional ``-O``
    or ``/O`` prefixes (e.g. ``"-O2"``, ``"/Os"``) without surrounding
    whitespace. Raises :class:`ValueError` for any other input.
    """
    if not isinstance(level, str):
        raise ValueError("Optimization level must be a string")
    raw = level
    if raw.startswith(("-O", "/O")):
        raw = raw[2:]
    if raw not in _VALID_OPT_LEVEL_SET:
        expected = ", ".join(VALID_OPT_LEVELS)
        raise ValueError(f"Invalid optimization level: {level!r} (expected one of {expected})")
    return raw


def _replace_single_token(
    args: Sequence[str],
    pattern: re.Pattern[str],
    replacement: str | None,
) -> list[str]:
    out: list[str] = []
    inserted = False
    tail: list[str] = []
    for idx, tok in enumerate(args):
        if tok == "--":
            tail = list(args[idx:])
            break
        if pattern.fullmatch(tok):
            if replacement is not None and not inserted:
                out.append(replacement)
                inserted = True
            continue
        out.append(tok)
    if replacement is not None and not inserted:
        out.append(replacement)
    out.extend(tail)
    return out


def _rewrite_rustc(args: Sequence[str], level: str) -> list[str]:
    target_opt = f"opt-level={_RUST_LEVEL_MAP[level]}"
    out: list[str] = []
    inserted = False
    tail: list[str] = []
    idx = 0
    count = len(args)
    while idx < count:
        tok = args[idx]
        if tok == "--":
            tail = list(args[idx:])
            break
        if (
            tok in ("-C", "--codegen")
            and idx + 1 < count
            and args[idx + 1].startswith("opt-level=")
        ):
            if not inserted:
                out.extend(["-C", target_opt])
                inserted = True
            idx += 2
            continue
        if tok.startswith("-Copt-level=") or tok.startswith("--codegen=opt-level="):
            if not inserted:
                out.extend(["-C", target_opt])
                inserted = True
            idx += 1
            continue
        if tok == "-O":
            if not inserted:
                out.extend(["-C", target_opt])
                inserted = True
            idx += 1
            continue
        out.append(tok)
        idx += 1
    if not inserted:
        out.extend(["-C", target_opt])
    out.extend(tail)
    return out


def _rewrite_zig(args: Sequence[str], level: str) -> list[str]:
    replacement = _ZIG_LEVEL_MAP[level]
    out: list[str] = []
    inserted = False
    tail: list[str] = []
    idx = 0
    count = len(args)
    while idx < count:
        tok = args[idx]
        if tok == "--":
            tail = list(args[idx:])
            break
        if tok == "-O" and idx + 1 < count and args[idx + 1] in _ZIG_MODES:
            if not inserted:
                out.append(replacement)
                inserted = True
            idx += 2
            continue
        if _ZIG_OPT_RE.fullmatch(tok):
            if not inserted:
                out.append(replacement)
                inserted = True
            idx += 1
            continue
        out.append(tok)
        idx += 1
    if not inserted:
        out.append(replacement)
    out.extend(tail)
    return out


def rewrite_opt_level(compiler_id: str, args: Sequence[str], level: str) -> list[str]:
    """Return a new argument list with the optimization level rewritten for ``compiler_id``.

    Never mutates ``args``, never spawns subprocesses, and preserves all unrelated
    flags as well as any arguments following ``--``.
    """
    if not isinstance(compiler_id, str):
        raise ValueError("compiler_id must be a string")
    norm_level = normalize_opt_level(level)
    canonical = _canonical_compiler_id(compiler_id)

    if canonical in _NO_OPT_FLAG_COMPILERS:
        return list(args)
    if canonical == "msvc":
        return _replace_single_token(args, _MSVC_OPT_RE, _MSVC_LEVEL_MAP[norm_level])
    if canonical == "rustc":
        return _rewrite_rustc(args, norm_level)
    if canonical in ("python-dis", "python-ast"):
        return _replace_single_token(args, _PYTHON_OPT_RE, _PYTHON_LEVEL_MAP[norm_level])
    if canonical in ("cuda-ptx", "cuda-sass", "amdgpu"):
        return _replace_single_token(args, _GNU_OPT_RE, _CUDA_AMDGPU_LEVEL_MAP[norm_level])
    if canonical == "luajit":
        return _replace_single_token(args, _GNU_OPT_RE, _LUAJIT_LEVEL_MAP[norm_level])
    if canonical == "spirv":
        return _replace_single_token(args, _SPIRV_OPT_RE, _SPIRV_LEVEL_MAP[norm_level])
    if canonical == "zig":
        return _rewrite_zig(args, norm_level)
    if canonical == "swift":
        return _replace_single_token(args, _SWIFT_OPT_RE, _SWIFT_LEVEL_MAP[norm_level])
    if canonical == "ocaml":
        return _replace_single_token(args, _OCAML_OPT_RE, _OCAML_LEVEL_MAP[norm_level])
    if canonical in ("haskell", "haskell-core"):
        return _replace_single_token(args, _GNU_OPT_RE, _HASKELL_LEVEL_MAP[norm_level])
    if canonical == "nim":
        return _replace_single_token(args, _NIM_OPT_RE, _NIM_LEVEL_MAP[norm_level])
    if canonical == "odin":
        return _replace_single_token(args, _ODIN_OPT_RE, _ODIN_LEVEL_MAP[norm_level])
    return _replace_single_token(args, _GNU_OPT_RE, f"-O{norm_level}")
