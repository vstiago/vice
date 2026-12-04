"""Unit tests for M4 entry-point plugin discovery and label-normalized semantic diff."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from vice_core.adapters.custom import CustomAdapter
from vice_core.config import CustomCompilerConfig
from vice_core.plugins import discover_plugin_adapters


@dataclass
class _FakeEntryPoint:
    name: str
    loader: Any

    def load(self) -> Any:
        return self.loader()


def test_discover_plugin_adapters_handles_single_multi_and_broken() -> None:
    a1 = CustomAdapter(CustomCompilerConfig(id="plug1", name="Plug 1", executable="echo"))
    a2 = CustomAdapter(CustomCompilerConfig(id="plug2", name="Plug 2", executable="echo"))
    a3 = CustomAdapter(CustomCompilerConfig(id="plug3", name="Plug 3", executable="echo"))

    def fake_ep(*, group: str) -> list[_FakeEntryPoint]:
        assert group == "vice.compilers"
        return [
            _FakeEntryPoint("one", lambda: lambda: a1),
            _FakeEntryPoint("many", lambda: lambda: [a2, a3]),
            _FakeEntryPoint("broken", lambda: (_ for _ in ()).throw(RuntimeError("boom"))),
            _FakeEntryPoint("invalid", lambda: lambda: 12345),
        ]

    adapters, errors = discover_plugin_adapters(entry_points_fn=fake_ep)
    assert [a.id for a in adapters] == ["plug1", "plug2", "plug3"]
    assert len(errors) == 2
    assert errors[0].entry_point == "broken"
    assert "boom" in errors[0].error
    assert errors[1].entry_point == "invalid"


def test_semantic_diff_normalizes_local_labels_and_whitespace() -> None:
    from vice_core.diff import normalize_asm_lines, semantic_diff

    clang_asm = [
        "foo(int):",
        "\tcmp\tedi, 0",
        "\tjle\t.LBB0_1",
        "\timul\teax, edi",
        "\tret",
        ".LBB0_1:",
        "\txor\teax, eax",
        "\tret",
    ]
    gcc_asm = [
        "foo(int):",
        "    cmp edi, 0",
        "    jle .L3",
        "    imul eax, edi",
        "    ret",
        ".L3:",
        "    xor eax, eax",
        "    ret",
    ]
    # Pure label-name & indentation differences MUST produce zero diff cues!
    assert normalize_asm_lines(clang_asm) == normalize_asm_lines(gcc_asm)
    same = semantic_diff(clang_asm, gcc_asm)
    assert same.left_cues == {}
    assert same.right_cues == {}
    assert same.summary.equal == len(clang_asm)

    # Real instruction change + added line MUST produce exact cues!
    o3_asm = [
        "foo(int):",
        "\tcmp\tedi, 0",
        "\tjle\t.LBB0_1",
        "\tlea\teax, [rdi + rdi]",
        "\tadd\teax, 1",
        "\tret",
        ".LBB0_1:",
        "\txor\teax, eax",
        "\tret",
    ]
    diff = semantic_diff(clang_asm, o3_asm)
    assert diff.left_cues[4] == "changed"
    assert diff.right_cues[4] == "changed"
    assert diff.right_cues[5] == "changed"
    assert diff.summary.delta_lines == 1
