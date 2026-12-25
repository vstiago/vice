"""Pure binary size parsers for ``nm -S``, ``llvm-size -A``, and ``llvm-readobj --sections`` (#287).

Supports ELF, Mach-O, and COFF outputs offline with batched demangling,
namespace attribution, and balanced template-instantiation grouping.
All parsers are pure, stdlib-only, and free of ReDoS backtracking.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from vice_core.demangle import Demangler, get_default_demangler, is_mangled

# `nm -S --size-sort --defined-only`:
#   `0000000000001020 00000000000000a8 T _ZN3app3fooEi`
_NM_SIZE_RE = re.compile(
    r"^\s*(?P<addr>[0-9a-fA-F]+)\s+(?P<size>[0-9a-fA-F]+)\s+(?P<stype>[A-Za-z])\s+(?P<name>.+?)\s*$"
)
# `llvm-size -A` / GNU `size -A` SysV table row:
#   `.text              12480      4096`
_SYSV_ROW_RE = re.compile(r"^\s*(?P<name>\S+)\s+(?P<size>\d+)\s+(?P<addr>\d+)\s*$")
# `llvm-readobj --sections` field lines:
_READOBJ_NAME_RE = re.compile(r"^\s*Name:\s*(?P<name>\S+)(?:\s+\([^)]*\))?\s*$")
_READOBJ_SIZE_RE = re.compile(r"^\s*(?:Size|VirtualSize):\s*(?P<size>0x[0-9a-fA-F]+|\d+)\s*$")
_READOBJ_ADDR_RE = re.compile(r"^\s*(?:Address|VirtualAddress):\s*(?P<addr>0x[0-9a-fA-F]+|\d+)\s*$")
_READOBJ_TYPE_RE = re.compile(r"^\s*Type:\s*(?P<stype>\S+)\s*$")

_ALLOCATABLE_PREFIXES = (
    ".text",
    ".rodata",
    ".data",
    ".bss",
    ".rdata",
    ".idata",
    ".pdata",
    ".xdata",
    "__TEXT",
    "__DATA",
    "__text",
    "__const",
    "__cstring",
    "__bss",
)


@dataclass(frozen=True)
class SectionSize:
    """Single binary section size record."""

    name: str
    size: int
    address: int = 0
    section_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "size": self.size,
            "address": f"0x{self.address:x}",
            "section_type": self.section_type,
        }


@dataclass(frozen=True)
class SymbolSize:
    """Single sized symbol with demangled name, namespace, and template group."""

    name: str
    demangled: str
    namespace: str
    template_group: str
    size: int
    address: str = ""
    sym_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "demangled": self.demangled,
            "namespace": self.namespace,
            "template_group": self.template_group,
            "size": self.size,
            "address": self.address,
            "sym_type": self.sym_type,
        }


def _strip_params(demangled: str) -> str:
    """Return function name portion before top-level argument list ``(...)``."""
    anon = "(anonymous namespace)"
    depth_angle = 0
    idx = 0
    n = len(demangled)
    while idx < n:
        ch = demangled[idx]
        if ch == "<":
            depth_angle += 1
        elif ch == ">" and depth_angle > 0:
            depth_angle -= 1
        elif ch == "(" and depth_angle == 0:
            if demangled.startswith(anon, idx):
                idx += len(anon)
                continue
            return demangled[:idx].strip()
        idx += 1
    return demangled.strip()


def collapse_template_args(name: str) -> str:
    """Collapse balanced ``<...>`` template arguments to ``<T>`` in O(N) time."""
    out: list[str] = []
    depth = 0
    for ch in name:
        if ch == "<":
            if depth == 0:
                out.append("<T>")
            depth += 1
        elif ch == ">":
            if depth > 0:
                depth -= 1
            else:
                out.append(ch)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def extract_namespace(demangled: str) -> str:
    """Extract the namespace / enclosing scope from a demangled C++/Rust symbol."""
    head = _strip_params(demangled)
    # Remove optional return type prefix before space when not inside `operator `.
    collapsed = collapse_template_args(head)
    parts = collapsed.split("::")
    if len(parts) <= 1:
        return "(global)"
    ns = "::".join(parts[:-1]).strip()
    # Strip leading return-type qualifiers (e.g. "void foo::bar" -> "foo::bar"),
    # preserving spaces inside "(anonymous namespace)".
    anon = "(anonymous namespace)"
    sentinel = "\x00ANON_NS\x00"
    masked = ns.replace(anon, sentinel)
    if " " in masked and "operator" not in masked:
        masked = masked.rsplit(" ", 1)[-1].strip()
    ns = masked.replace(sentinel, anon)
    return ns or "(global)"


def extract_template_group(demangled: str) -> str:
    """Normalize a demangled symbol into its template-instantiation group name."""
    head = _strip_params(demangled)
    return collapse_template_args(head)


def _parse_int_val(raw: str) -> int:
    s = raw.strip()
    if not s or len(s) > 32:
        return 0
    try:
        return int(s, 16) if s.lower().startswith("0x") else int(s, 10)
    except (ValueError, OverflowError):
        return 0


def parse_nm_size_output(
    raw_text: str,
    *,
    demangle: bool = True,
    demangler: Demangler | None = None,
    max_symbols: int = 5000,
) -> tuple[SymbolSize, ...]:
    """Pure parser for ``nm -S --size-sort --defined-only`` / ``llvm-nm`` output."""
    raw_entries: list[tuple[str, str, int, str]] = []
    for line in raw_text.replace("\r\n", "\n").splitlines():
        m = _NM_SIZE_RE.match(line)
        if m is None:
            continue
        stype = m.group("stype")
        if stype in ("U", "u", "a", "A"):
            continue
        size_hex = m.group("size")
        if len(size_hex) > 20:
            continue
        size = int(size_hex, 16)
        if size <= 0:
            continue
        raw_entries.append((m.group("name"), m.group("addr"), size, stype))
        if len(raw_entries) >= max_symbols:
            break

    demangled_map: dict[str, str] = {}
    if demangle and raw_entries:
        mangled = [name for name, _, _, _ in raw_entries if is_mangled(name)]
        if mangled:
            svc = demangler if demangler is not None else get_default_demangler()
            demangled_map = svc.demangle_many(mangled)

    out: list[SymbolSize] = []
    for name, addr, size, stype in raw_entries:
        dem = demangled_map.get(name, name)
        ns = extract_namespace(dem)
        tgrp = extract_template_group(dem)
        out.append(
            SymbolSize(
                name=name,
                demangled=dem,
                namespace=ns,
                template_group=tgrp,
                size=size,
                address=addr,
                sym_type=stype,
            )
        )
    out.sort(key=lambda s: (-s.size, s.demangled))
    return tuple(out)


def parse_llvm_size_sysv(
    raw_text: str,
    *,
    alloc_only: bool = False,
) -> tuple[SectionSize, ...]:
    """Pure parser for ``llvm-size -A`` / GNU ``size -A`` SysV section tables."""
    sections: list[SectionSize] = []
    for line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("section") or stripped.startswith("Total"):
            continue
        m = _SYSV_ROW_RE.match(line)
        if m is None:
            continue
        name = m.group("name")
        size_s = m.group("size")
        addr_s = m.group("addr")
        if len(size_s) > 20 or len(addr_s) > 20:
            continue
        size = int(size_s, 10)
        addr = int(addr_s, 10)
        if size <= 0:
            continue
        if alloc_only and not any(name.startswith(p) for p in _ALLOCATABLE_PREFIXES):
            continue
        sections.append(SectionSize(name=name, size=size, address=addr))
    sections.sort(key=lambda s: (-s.size, s.name))
    return tuple(sections)


def parse_readobj_sections(
    raw_text: str,
    *,
    alloc_only: bool = False,
) -> tuple[SectionSize, ...]:
    """Pure parser for ``llvm-readobj --sections`` output (ELF, Mach-O, COFF)."""
    sections: list[SectionSize] = []
    in_sec = False
    cur_name = ""
    cur_size = 0
    cur_addr = 0
    cur_type = ""

    def _flush() -> None:
        nonlocal cur_name, cur_size, cur_addr, cur_type
        if (
            cur_name
            and cur_size > 0
            and (not alloc_only or any(cur_name.startswith(p) for p in _ALLOCATABLE_PREFIXES))
        ):
            sections.append(
                SectionSize(
                    name=cur_name,
                    size=cur_size,
                    address=cur_addr,
                    section_type=cur_type,
                )
            )
        cur_name = ""
        cur_size = 0
        cur_addr = 0
        cur_type = ""

    for line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if stripped == "Section {":
            _flush()
            in_sec = True
            continue
        if in_sec and stripped == "}":
            _flush()
            in_sec = False
            continue
        if not in_sec:
            continue
        m_name = _READOBJ_NAME_RE.match(line)
        if m_name and not cur_name:
            cur_name = m_name.group("name")
            continue
        m_size = _READOBJ_SIZE_RE.match(line)
        if m_size:
            cur_size = _parse_int_val(m_size.group("size"))
            continue
        m_addr = _READOBJ_ADDR_RE.match(line)
        if m_addr:
            cur_addr = _parse_int_val(m_addr.group("addr"))
            continue
        m_type = _READOBJ_TYPE_RE.match(line)
        if m_type and not cur_type:
            cur_type = m_type.group("stype")

    _flush()
    sections.sort(key=lambda s: (-s.size, s.name))
    return tuple(sections)
