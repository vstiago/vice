"""Live end-to-end compiles for every built-in native toolchain adapter.

Each case runs only where its toolchain is installed (``requires_tool``); the CI
live-toolchain jobs set ``VICE_REQUIRE_TOOLS`` so these execute instead of
skipping on at least one OS per toolchain.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from vice_core.config import WorkspaceTrustStore
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompileRequest

C_SRC = "int vice_square(int x) {\n    return x * x;\n}\n"
CPP_SRC = "namespace vice_demo {\nint square(int x) {\n    return x * x;\n}\n}\n"
RUST_SRC = "#[no_mangle]\npub fn vice_square(x: i32) -> i32 {\n    x.wrapping_mul(x)\n}\n"
GO_SRC = "package demo\n\nfunc ViceSquare(x int) int {\n\treturn x * x\n}\n"
ZIG_SRC = "export fn vice_square(x: i32) i32 {\n    return x *% x;\n}\n"

# (compiler_id, required tools, filename, filetype, source, symbol fragment, mapped source lines: any of)
CASES = [
    pytest.param("gcc", ("gcc",), "square.c", "c", C_SRC, "vice_square", (2,), id="gcc"),
    pytest.param("clang", ("clang",), "square.cpp", "cpp", CPP_SRC, "square", (3,), id="clang"),
    pytest.param("msvc", ("cl",), "square.cpp", "cpp", CPP_SRC, "square", (2, 3), id="msvc"),
    pytest.param(
        "rustc", ("rustc",), "square.rs", "rust", RUST_SRC, "vice_square", (2, 3, 4), id="rustc"
    ),
    pytest.param("go", ("go",), "square.go", "go", GO_SRC, "ViceSquare", (3, 4), id="go"),
    pytest.param("zig", ("zig",), "square.zig", "zig", ZIG_SRC, "vice_square", (1, 2), id="zig"),
]


@pytest.mark.parametrize(
    ("compiler_id", "tools", "filename", "filetype", "source", "symbol", "mapped_lines"), CASES
)
def test_live_toolchain_compile_maps_source_lines(
    requires_tool: Callable[..., str],
    tmp_path: Path,
    compiler_id: str,
    tools: tuple[str, ...],
    filename: str,
    filetype: str,
    source: str,
    symbol: str,
    mapped_lines: tuple[int, ...],
) -> None:
    requires_tool(*tools)
    src_path = tmp_path / filename
    src_path.write_text(source, encoding="utf-8")
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    res = compile_source(
        CompileRequest(
            source_text=source,
            source_path=str(src_path),
            filetype=filetype,
            compiler_id=compiler_id,
            extra_args=(),
            timeout_ms=120_000,
        ),
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
    )
    assert res.ok, f"{compiler_id} failed: {res.error_kind}\n{res.raw_stderr}"
    assert res.compiler.id == compiler_id
    assert res.stats.instruction_count > 0
    listing = "\n".join(ln.text for ln in res.lines[:80])
    assert any(symbol in line.text for line in res.lines), listing
    mapped = res.mappings.source_to_asm
    debug = f"files={res.files} mapped={dict(mapped)}\n{listing}"
    assert any(line in mapped for line in mapped_lines), debug
    # Every primary-file mapping must point inside the compiled source (inlined
    # library lines such as libcore's must not leak into file_id 0).
    n_src = source.count("\n") + 1
    assert all(1 <= line <= n_src for line in mapped), debug
