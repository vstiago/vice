"""Zero-dependency offline opcode reference (x86-64, ARM64, Python, JVM, WebAssembly).

Static ISA reference tables live in ``vice_core/data/opcodes.json`` and are
loaded lazily on the first :func:`explain_opcode` call via ``importlib.resources``
so startup of ``vice serve`` / ``vice compile`` incurs zero JSON parse overhead.
"""

from __future__ import annotations

import importlib.resources
import json
import re
import threading
from dataclasses import dataclass
from typing import Any

_OBJDUMP_PREFIX_RE = re.compile(r"^\s*[0-9a-fA-F]+:\s+(?:[0-9a-fA-F]{2}\s+)+")
_PY_DIS_PREFIX_RE = re.compile(r"^\s*(?:>>\s*)?\d+\s+")
_JAVAP_PREFIX_RE = re.compile(r"^\s*\d+:\s+")
_MCA_PREFIX_RE = re.compile(r"^\s*\d+\s+\d+\s+[\d.]+\s+(?:[*\sU]*)\s+")
_PTX_PRED_PREFIX_RE = re.compile(r"^\s*@!?%[A-Za-z0-9_]+\s+|^\s*@!?P\d+\s+")
_SPIRV_ASSIGN_RE = re.compile(r"^\s*%[A-Za-z0-9_]+\s*=\s*")
_AMDGPU_SUFFIX_RE = re.compile(r"_(?:e32|e64|dpp|sdwa|vop3|vop3p)$", re.IGNORECASE)

_ATT_EXACT_ALIASES: dict[str, str] = {
    "movzbl": "movzx",
    "movzwl": "movzx",
    "movzbq": "movzx",
    "movzwq": "movzx",
    "movsbl": "movsx",
    "movswl": "movsx",
    "movslq": "movsxd",
    "cltd": "cdq",
    "cqto": "cqo",
    "retq": "ret",
    "callq": "call",
    "jmpq": "jmp",
    "nopw": "nop",
    "nopl": "nop",
}

_TABLES_LOCK = threading.Lock()
_TABLES: dict[str, dict[str, OpcodeInfo]] | None = None


@dataclass(frozen=True)
class OpcodeInfo:
    """Structured explanation for an assembly or bytecode instruction."""

    mnemonic: str
    arch: str
    category: str
    summary: str
    details: str
    effect: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "mnemonic": self.mnemonic,
            "arch": self.arch,
            "category": self.category,
            "summary": self.summary,
            "details": self.details,
            "effect": self.effect,
        }

    def format_lines(self) -> list[str]:
        lines = [
            f"{self.mnemonic}  [{self.arch} / {self.category}]",
            self.summary,
            self.details,
        ]
        if self.effect:
            lines.append(f"Effect: {self.effect}")
        return lines


def is_loaded() -> bool:
    """Return True if the packaged opcode JSON tables have been loaded."""
    return _TABLES is not None


def _reset_cache() -> None:
    """Clear the cached opcode tables (intended for unit tests)."""
    global _TABLES
    with _TABLES_LOCK:
        _TABLES = None


def _load_tables() -> dict[str, dict[str, OpcodeInfo]]:
    global _TABLES
    cached = _TABLES
    if cached is not None:
        return cached
    with _TABLES_LOCK:
        if _TABLES is not None:
            return _TABLES
        data_text = (
            importlib.resources.files("vice_core.data")
            .joinpath("opcodes.json")
            .read_text(encoding="utf-8")
        )
        raw: dict[str, dict[str, dict[str, str]]] = json.loads(data_text)
        parsed: dict[str, dict[str, OpcodeInfo]] = {}
        for arch_key, entries in raw.items():
            table: dict[str, OpcodeInfo] = {}
            for mnem_key, item in entries.items():
                table[mnem_key] = OpcodeInfo(
                    mnemonic=item["mnemonic"],
                    arch=item["arch"],
                    category=item["category"],
                    summary=item["summary"],
                    details=item["details"],
                    effect=item.get("effect", ""),
                )
            parsed[arch_key] = table
        _TABLES = parsed
        return _TABLES


def extract_mnemonic_from_line(line_text: str) -> str | None:
    """Extract the instruction mnemonic from an assembly, objdump, PTX, Python, JVM, or WAT line."""
    text = line_text.strip()
    if not text or text.endswith(":") or text.startswith((";", "#", "//")):
        return None
    text = _OBJDUMP_PREFIX_RE.sub("", text)
    text = _MCA_PREFIX_RE.sub("", text)
    text = _JAVAP_PREFIX_RE.sub("", text)
    text = _PY_DIS_PREFIX_RE.sub("", text)
    text = _PTX_PRED_PREFIX_RE.sub("", text)
    text = _SPIRV_ASSIGN_RE.sub("", text)
    text = text.lstrip("(").strip()
    if not text:
        return None
    token = text.split()[0].rstrip(",;:)")
    return token or None


def _lookup_x86(raw: str, x86: dict[str, OpcodeInfo]) -> OpcodeInfo | None:
    key = raw.lower()
    if key in x86:
        return x86[key]
    alias = _ATT_EXACT_ALIASES.get(key)
    if alias and alias in x86:
        return x86[alias]
    # Strip AT&T operand-size suffix (b/w/l/q) when stem is a known x86 opcode.
    if len(key) >= 3 and key[-1] in ("b", "w", "l", "q"):
        stem = key[:-1]
        if stem in x86:
            return x86[stem]
    return None


def _lookup_jvm(raw: str, jvm: dict[str, OpcodeInfo]) -> OpcodeInfo | None:
    key = raw.lower()
    if key in jvm:
        return jvm[key]
    # Handle compact forms like iload_0, aload_0, istore_2, iconst_0, iconst_m1
    if "_" in key:
        base = key.split("_", 1)[0]
        if base in jvm:
            return jvm[base]
    return None


def _lookup_arm64(raw: str, arm64: dict[str, OpcodeInfo]) -> OpcodeInfo | None:
    key = raw.lower()
    if key in arm64:
        return arm64[key]
    if key.startswith("b."):
        return OpcodeInfo(
            mnemonic=key,
            arch="arm64",
            category="control-flow",
            summary=f"Conditional PC-relative branch ({key[2:].upper()}).",
            details="Branches to target label when NZCV flags satisfy the condition code.",
            effect=f"if {key[2:].upper()}: PC <- target",
        )
    return None


def _lookup_ptx(raw: str, ptx: dict[str, OpcodeInfo]) -> OpcodeInfo | None:
    """Match PTX mnemonics with arbitrary dotted type/modifier suffixes (e.g. ``ld.global.f32``)."""
    key = raw.lower()
    if key in ptx:
        return ptx[key]
    parts = key.split(".")
    for n in range(len(parts) - 1, 0, -1):
        candidate = ".".join(parts[:n])
        if candidate in ptx:
            return ptx[candidate]
    return None


def _lookup_riscv(raw: str, riscv: dict[str, OpcodeInfo]) -> OpcodeInfo | None:
    """Match RISC-V mnemonics including compressed ``c.*`` forms."""
    key = raw.lower()
    if key in riscv:
        return riscv[key]
    if key.startswith("c.") and key[2:] in riscv:
        return riscv[key[2:]]
    return None


def _lookup_amdgpu(raw: str, amdgpu: dict[str, OpcodeInfo]) -> OpcodeInfo | None:
    """Match AMDGPU GCN/RDNA mnemonics with ``_e32``/``_e64``/``_dpp``/``_sdwa`` fallback."""
    key = raw.lower()
    if key in amdgpu:
        return amdgpu[key]
    base = _AMDGPU_SUFFIX_RE.sub("", key)
    if base != key and base in amdgpu:
        return amdgpu[base]
    return None


def _lookup_spirv(raw: str, spirv: dict[str, OpcodeInfo]) -> OpcodeInfo | None:
    """Match SPIR-V ``Op*`` mnemonics case-insensitively."""
    if raw in spirv:
        return spirv[raw]
    low = raw.lower()
    for name, info in spirv.items():
        if name.lower() == low:
            return info
    return None


def explain_opcode(
    mnemonic_or_line: str,
    *,
    arch: str = "auto",
    compiler_id: str | None = None,
    target: str | None = None,
) -> OpcodeInfo | None:
    """Look up an offline explanation for an instruction mnemonic or full assembly line."""
    token = mnemonic_or_line.strip()
    if " " in token or "\t" in token or ":" in token:
        extracted = extract_mnemonic_from_line(token)
        if not extracted:
            return None
        token = extracted

    tables = _load_tables()
    x86 = tables.get("x86-64", {})
    arm64 = tables.get("arm64", {})
    python = tables.get("python", {})
    jvm = tables.get("jvm", {})
    wasm = tables.get("wasm", {})
    ptx = tables.get("ptx", {})
    riscv = tables.get("riscv", {})
    amdgpu = tables.get("amdgpu", {})
    spirv = tables.get("spirv", {})

    effective_arch = arch.strip().lower()
    if effective_arch == "auto" and target:
        tgt = target.strip().lower()
        if tgt.startswith(("aarch64", "arm64")):
            effective_arch = "arm64"
        elif tgt.startswith("wasm"):
            effective_arch = "wasm"
        elif tgt.startswith("cpython"):
            effective_arch = "python"
        elif tgt == "jvm":
            effective_arch = "jvm"
        elif tgt.startswith(("nvptx", "ptx", "sm_")):
            effective_arch = "ptx"
        elif tgt.startswith(("amdgcn", "amdgpu", "gfx")):
            effective_arch = "amdgpu"
        elif tgt.startswith(("spirv", "spv")):
            effective_arch = "spirv"
        elif tgt.startswith("riscv"):
            effective_arch = "riscv"
    if effective_arch == "auto" and compiler_id:
        cid = compiler_id.strip().lower()
        if cid in ("python-dis", "python", "py", "dis"):
            effective_arch = "python"
        elif cid in ("java", "javac", "javap", "jvm"):
            effective_arch = "jvm"
        elif cid in ("wasm", "wat"):
            effective_arch = "wasm"
        elif cid in ("cuda-ptx", "cuda-sass", "cuda", "ptx", "nvcc", "sass"):
            effective_arch = "ptx"
        elif cid in ("amdgpu", "hip", "rocm", "amdgcn", "hipcc"):
            effective_arch = "amdgpu"
        elif cid in ("spirv", "spv", "spirv-dis", "glslang", "vulkan", "glsl", "hlsl", "opencl"):
            effective_arch = "spirv"
        elif "riscv" in cid:
            effective_arch = "riscv"
        elif "arm64" in cid or "aarch64" in cid:
            effective_arch = "arm64"

    if effective_arch == "python":
        return python.get(token.upper())
    if effective_arch == "jvm":
        return _lookup_jvm(token, jvm)
    if effective_arch == "wasm":
        return wasm.get(token.lower())
    if effective_arch == "arm64":
        return _lookup_arm64(token, arm64)
    if effective_arch in ("ptx", "cuda", "nvptx"):
        return _lookup_ptx(token, ptx)
    if effective_arch in ("amdgpu", "amdgcn", "hip", "rocm"):
        return _lookup_amdgpu(token, amdgpu)
    if effective_arch in ("spirv", "spv"):
        return _lookup_spirv(token, spirv)
    if effective_arch in ("riscv", "riscv64", "riscv32", "rv64", "rv32"):
        return _lookup_riscv(token, riscv)
    if effective_arch in ("x86", "x86-64", "x86_64"):
        return _lookup_x86(token, x86)

    # Auto cross-ISA order: Python UPPER_CASE -> SPIR-V Op* -> WASM/PTX dotted -> others
    if token.isupper() and token in python:
        return python[token]
    if token.startswith("Op") and (found_spv := _lookup_spirv(token, spirv)):
        return found_spv
    if "." in token:
        if token.lower() in wasm:
            return wasm[token.lower()]
        if found := _lookup_ptx(token, ptx):
            return found
        if found := _lookup_riscv(token, riscv):
            return found
    return (
        _lookup_x86(token, x86)
        or _lookup_jvm(token, jvm)
        or _lookup_arm64(token, arm64)
        or _lookup_amdgpu(token, amdgpu)
        or _lookup_spirv(token, spirv)
        or _lookup_riscv(token, riscv)
        or _lookup_ptx(token, ptx)
        or python.get(token.upper())
        or wasm.get(token.lower())
    )
