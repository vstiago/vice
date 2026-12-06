"""Unit and integration tests for compiler adapters, user compilers.toml, and registry."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from vice_core.adapters.c_cpp import (
    ClangAdapter,
    GccAdapter,
    infer_c_cpp_language,
    is_x86_target,
)
from vice_core.config import WorkspaceTrustStore
from vice_core.registry import CompilerRegistry, compile_source, infer_source_language
from vice_core.schema import CompileRequest


def test_language_inference_and_x86_target_detection() -> None:
    assert infer_c_cpp_language(filetype="c", source_path="foo.cpp") == "c"
    assert infer_c_cpp_language(filetype="cpp", source_path="foo.h") == "c++"
    assert infer_c_cpp_language(filetype=None, source_path="foo.c") == "c"
    assert infer_c_cpp_language(filetype=None, source_path="foo.hpp") == "c++"
    assert infer_c_cpp_language(filetype=None, source_path=None, default_lang="c") == "c"

    assert is_x86_target("x86_64-pc-windows-msvc") is True
    assert is_x86_target("x86_64-linux-gnu") is True
    assert is_x86_target("i686-pc-linux-gnu") is True
    assert is_x86_target("aarch64-linux-gnu") is False
    assert is_x86_target("arm64-apple-darwin") is False
    assert is_x86_target("riscv64-unknown-linux-gnu") is False


def test_masm_intel_gated_to_x86_targets_only() -> None:
    clang_x86 = ClangAdapter(executable_override="clang++", target_override="x86_64-linux-gnu")
    req_x86 = CompileRequest(source_text="int f() { return 1; }", filetype="cpp", syntax="intel")
    spec_x86 = clang_x86.build_command(req_x86)
    assert "-masm=intel" in spec_x86.argv
    assert "-x" in spec_x86.argv
    assert spec_x86.input_mode == "stdin"

    # Explicit ARM64 target overrides x86 default -> MUST NOT pass -masm=intel!
    req_arm = CompileRequest(
        source_text="int f() { return 1; }",
        filetype="cpp",
        syntax="intel",
        extra_args=("--target=aarch64-linux-gnu",),
    )
    spec_arm = clang_x86.build_command(req_arm)
    assert "-masm=intel" not in spec_arm.argv

    # Default ARM64 compiler -> MUST NOT pass -masm=intel!
    gcc_arm = GccAdapter(
        executable_override="aarch64-linux-gnu-g++", target_override="aarch64-linux-gnu"
    )
    spec_gcc_arm = gcc_arm.build_command(req_x86)
    assert "-masm=intel" not in spec_gcc_arm.argv


def test_iquote_preserves_relative_include_dir() -> None:
    adapter = ClangAdapter(executable_override="clang++", target_override="x86_64-linux-gnu")
    req = CompileRequest(
        source_text='#include "local.h"\nint f() { return 0; }\n',
        source_path="/repo/src/main.cpp",
        filetype="cpp",
    )
    spec = adapter.build_command(req)
    idx = spec.argv.index("-iquote")
    assert Path(spec.argv[idx + 1]) == Path("/repo/src")


def test_user_compilers_toml_custom_adapter(tmp_path: Path) -> None:
    user_toml = tmp_path / "compilers.toml"
    user_toml.write_text(
        f"""
[compilers.pyecho]
name = "Python Echo Passthrough"
executable = {sys.executable!r}
args = ["-c", "import sys; print('fn_main:\\\\n\\\\tnop\\\\n' + sys.stdin.read().strip())"]
languages = ["c", "cpp"]
input_mode = "stdin"
output_mode = "stdout"
parser = "passthrough"
""",
        encoding="utf-8",
    )
    reg = CompilerRegistry(user_config_path=user_toml)
    adapter = reg.get("pyecho")
    assert adapter is not None
    assert adapter.detect().available is True
    assert adapter.detect().source == "user"

    res = compile_source(
        CompileRequest(source_text="hello", compiler_id="pyecho"),
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
    )
    assert res.ok is True
    assert res.lines[0].text == "fn_main:"
    assert res.lines[2].text == "hello"


def test_real_clang_compile_unsaved_buffer_with_relative_include(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml")
    clang = reg.get("clang")
    if clang is None or not clang.detect().available:
        pytest.skip("clang not installed on this machine")

    # Create a local header on disk, but keep the .cpp buffer UNSAVED in memory!
    (tmp_path / "my_local_math.h").write_text(
        "inline int triple_it(int x) { return x * 3; }\n",
        encoding="utf-8",
    )
    unsaved_cpp = (
        '#include "my_local_math.h"\nint compute_val(int x) {\n    return triple_it(x) + 5;\n}\n'
    )
    req = CompileRequest(
        source_text=unsaved_cpp,
        source_path=str(tmp_path / "unsaved_file.cpp"),
        filetype="cpp",
        compiler_id="clang",
        extra_args=("-O2",),
        request_id=101,
        buffer_tick=5,
        timeout_ms=30_000,
    )
    res = compile_source(
        req, registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json")
    )
    assert res.ok is True, f"Compile failed: {res.raw_stderr}"
    assert res.request_id == 101
    assert res.buffer_tick == 5
    assert res.stats.instruction_count > 0
    assert any("compute_val" in line.text for line in res.lines)
    assert 3 in res.mappings.source_to_asm


def test_real_clang_syntax_error_returns_structured_diagnostics(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml")
    clang = reg.get("clang")
    if clang is None or not clang.detect().available:
        pytest.skip("clang not installed on this machine")

    res = compile_source(
        CompileRequest(
            source_text="int bad() { return 1 + ; }\n",
            filetype="cpp",
            compiler_id="clang",
            timeout_ms=30_000,
        ),
        registry=reg,
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
    )
    assert res.ok is False
    assert res.error_kind == "compile_error"
    assert len(res.diagnostics) >= 1
    assert res.diagnostics[0].severity == "error"
    assert res.diagnostics[0].line == 1


def test_multi_language_auto_routing(tmp_path: Path) -> None:
    assert infer_source_language(filetype="python") == "python"
    assert infer_source_language(source_path="script.py") == "python"
    assert infer_source_language(source_path="MathDemo.java") == "java"
    assert infer_source_language(source_path="lib.rs") == "rust"
    assert infer_source_language(source_path="main.go") == "go"
    assert infer_source_language(source_path="app.zig") == "zig"
    assert infer_source_language(source_path="kernel.c") == "c"
    assert infer_source_language(source_path="math.cpp") == "cpp"

    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml")
    py_adapter = reg.resolve("auto", filetype="python", source_path="demo.py")
    assert py_adapter is not None
    assert py_adapter.id == "python-dis"

    # C++ auto routing must select a primary compiler (not llvm-ir/llvm-mca/objdump).
    cpp_adapter = reg.resolve("auto", filetype="cpp", source_path="demo.cpp")
    if cpp_adapter is not None:
        assert cpp_adapter.id not in {"llvm-ir", "llvm-mca", "objdump"}


def test_auto_resolve_filters_languages_before_probing() -> None:
    """Opening a .py file must NOT invoke detect() on unrelated native compilers."""
    from vice_core.adapters.base import CompilerDescriptor
    from vice_core.adapters.python_dis import PythonDisAdapter

    probe_calls: list[str] = []

    class _CountingNativeAdapter:
        id = "fake-cpp"
        name = "Fake C++"
        languages = ("c", "cpp")

        def detect(self) -> CompilerDescriptor:
            probe_calls.append(self.id)
            return CompilerDescriptor(
                id=self.id,
                name=self.name,
                executable="fake",
                languages=self.languages,
                available=True,
            )

        def build_command(self, req: object, **kwargs: object) -> object:
            raise NotImplementedError

        def parse_assembly(self, raw_text: str, req: object) -> object:
            raise NotImplementedError

        def parse_diagnostics(self, stderr: str, req: object) -> tuple[object, ...]:
            return ()

        def compiler_info(self, spec: object) -> object:
            raise NotImplementedError

    reg = CompilerRegistry(load_defaults=False)
    reg.register(_CountingNativeAdapter())  # type: ignore[arg-type]
    reg.register(PythonDisAdapter())

    chosen = reg.resolve("auto", filetype="python", source_path="demo.py")
    assert chosen is not None and chosen.id == "python-dis"
    assert probe_calls == []


def test_malformed_configs_are_isolated_gracefully(tmp_path: Path) -> None:
    bad_compilers = tmp_path / "compilers.toml"
    bad_compilers.write_text("this is not valid = [ toml\n", encoding="utf-8")
    reg = CompilerRegistry(user_config_path=bad_compilers)
    assert len(reg.config_errors) == 1
    assert reg.get("python-dis") is not None

    # Malformed trusted .vice.toml should produce a warning diagnostic, not crash compile_source.
    repo = tmp_path / "repo"
    repo.mkdir()
    src = repo / "demo.py"
    src.write_text("x = 1\n", encoding="utf-8")
    bad_proj = repo / ".vice.toml"
    bad_proj.write_text("flags = [broken\n", encoding="utf-8")
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    store.trust(bad_proj)

    res = compile_source(
        CompileRequest(
            source_text="x = 1\n",
            source_path=str(src),
            filetype="python",
            compiler_id="python-dis",
        ),
        registry=reg,
        trust_store=store,
    )
    assert res.ok
    assert any(d.severity == "warning" and ".vice.toml" in d.message for d in res.diagnostics)
