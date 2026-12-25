"""Unit tests for pure binary size parsers & template grouping (#287)."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.binary_size import (
    collapse_template_args,
    extract_namespace,
    extract_template_group,
    parse_llvm_size_sysv,
    parse_nm_size_output,
    parse_readobj_sections,
)

FX = Path(__file__).resolve().parents[1] / "fixtures" / "binary_size"


def test_template_grouping_and_namespace() -> None:
    s1 = "std::vector<int, std::allocator<int>>::push_back(int const&)"
    s2 = "std::vector<double, std::allocator<double>>::push_back(double const&)"
    assert collapse_template_args("std::map<int, std::vector<char>>") == "std::map<T>"
    assert extract_template_group(s1) == "std::vector<T>::push_back"
    assert extract_template_group(s2) == "std::vector<T>::push_back"
    assert extract_namespace(s1) == "std::vector<T>"
    assert extract_namespace("app::engine::run()") == "app::engine"
    assert extract_namespace("main") == "(global)"
    assert extract_namespace("(anonymous namespace)::helper(int)") == "(anonymous namespace)"
    assert extract_template_group("(anonymous namespace)::helper(int)") == (
        "(anonymous namespace)::helper"
    )
    assert extract_namespace("foo::(anonymous namespace)::bar<int>::baz()") == (
        "foo::(anonymous namespace)::bar<T>"
    )
    assert extract_template_group("foo::(anonymous namespace)::bar<int>::baz()") == (
        "foo::(anonymous namespace)::bar<T>::baz"
    )


def test_parse_nm_elf_and_coff() -> None:
    syms = parse_nm_size_output((FX / "elf_nm.txt").read_text(encoding="utf-8"), demangle=False)
    assert len(syms) == 5
    assert syms[0].name == "app::engine::run()" and syms[0].size == 0x120
    assert syms[1].template_group == "std::vector<T>::push_back"

    coff = parse_nm_size_output((FX / "coff_nm.txt").read_text(encoding="utf-8"), demangle=False)
    assert len(coff) == 2
    assert coff[0].namespace == "app::win" and coff[0].size == 0x80


def test_parse_llvm_size_and_readobj_sections() -> None:
    secs = parse_llvm_size_sysv((FX / "elf_llvm_size.txt").read_text(encoding="utf-8"))
    assert secs[0].name == ".debug_info" and secs[0].size == 4096
    alloc = parse_llvm_size_sysv(
        (FX / "elf_llvm_size.txt").read_text(encoding="utf-8"), alloc_only=True
    )
    assert alloc[0].name == ".text" and all(s.name != ".debug_info" for s in alloc)

    macho = parse_readobj_sections(
        (FX / "macho_readobj_sections.txt").read_text(encoding="utf-8"), alloc_only=True
    )
    assert len(macho) == 2
    assert macho[0].name == "__text" and macho[0].size == 0x480
    assert macho[1].name == "__cstring" and macho[1].size == 0x90
