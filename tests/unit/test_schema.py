"""Unit tests for Schema v1 dataclasses, JSON codec, and contract invariants."""

from __future__ import annotations

import json

import pytest

from vice_core.schema import (
    SCHEMA_VERSION,
    AsmLine,
    CommandSpec,
    CompilationResult,
    CompileRequest,
    CompilerInfo,
    CompileStats,
    Diagnostic,
    LineMappings,
    SourceLocation,
)


def _sample_compiler() -> CompilerInfo:
    return CompilerInfo(
        id="clang",
        executable="clang++",
        version="23.1.7",
        target="x86_64-pc-windows-msvc",
        args=("-O2", "-S", "-g1", "-masm=intel"),
    )


def test_compilation_result_json_round_trip() -> None:
    lines = (
        AsmLine(asm_line=1, text="add(int, int):", kind="label"),
        AsmLine(
            asm_line=2,
            text="\tlea eax, [rcx + rdx]",
            kind="instruction",
            source_file_id=0,
            source_line=2,
        ),
        AsmLine(
            asm_line=3,
            text="\tret",
            kind="instruction",
            source_file_id=1,
            source_line=4,
            source_col=5,
        ),
    )
    mappings = LineMappings.from_lines(lines, primary_file_id=0)
    result = CompilationResult(
        request_id=42,
        buffer_tick=17,
        ok=True,
        exit_code=0,
        truncated=False,
        compiler=_sample_compiler(),
        files=("<stdin>", "C:/proj/include/helper.h"),
        lines=lines,
        mappings=mappings,
        diagnostics=(
            Diagnostic(
                file="<stdin>",
                line=5,
                col=12,
                severity="warning",
                message="unused variable 'x'",
            ),
        ),
        raw_stderr="",
        stats=CompileStats(compile_ms=38, instruction_count=2, raw_bytes=1024),
    )

    encoded = result.to_json()
    raw = json.loads(encoded)
    assert raw["schema_version"] == SCHEMA_VERSION
    assert raw["request_id"] == 42
    assert raw["buffer_tick"] == 17
    assert raw["error_kind"] is None
    assert raw["lines"][0]["source_file_id"] is None
    assert raw["lines"][0]["source_line"] is None
    assert "source_col" not in raw["lines"][0]
    assert raw["lines"][2]["source_col"] == 5
    # Primary file only in source_to_asm, all mapped lines in asm_to_source
    assert raw["mappings"]["source_to_asm"] == {"2": [2]}
    assert raw["mappings"]["asm_to_source"] == {
        "2": {"file_id": 0, "line": 2},
        "3": {"file_id": 1, "line": 4},
    }

    decoded = CompilationResult.from_json(encoded)
    assert decoded == result


def test_compile_request_round_trip_and_defaults() -> None:
    req = CompileRequest(
        source_text="int f() { return 1; }\n",
        source_path="C:/proj/main.cpp",
        filetype="cpp",
        compiler_id="clang",
        extra_args=("-O2", "-std=c++20"),
        request_id="req-9",
        buffer_tick=3,
    )
    decoded = CompileRequest.from_dict(req.to_dict())
    assert decoded == req

    minimal = CompileRequest.from_dict({"source_text": "int x;"})
    assert minimal.compiler_id == "auto"
    assert minimal.syntax == "intel"
    assert minimal.demangle is True
    assert minimal.timeout_ms == 10_000


def test_failure_constructor_and_error_kind_invariants() -> None:
    failed = CompilationResult.failure(
        compiler=_sample_compiler(),
        error_kind="timeout",
        exit_code=-1,
        raw_stderr="Compilation timed out after 10000ms",
        request_id=7,
        buffer_tick=99,
        compile_ms=10_000,
    )
    assert failed.ok is False
    assert failed.error_kind == "timeout"
    assert CompilationResult.from_json(failed.to_json()) == failed

    with pytest.raises(ValueError, match="error_kind must be None"):
        CompilationResult(compiler=_sample_compiler(), ok=True, error_kind="compile_error")

    with pytest.raises(ValueError, match="error_kind is required"):
        CompilationResult(compiler=_sample_compiler(), ok=False, error_kind=None)


def test_no_magic_zero_source_line_and_sequential_asm_lines() -> None:
    with pytest.raises(ValueError, match="never 0"):
        AsmLine(asm_line=1, text="nop", kind="instruction", source_file_id=0, source_line=0)

    with pytest.raises(ValueError, match="1-based"):
        AsmLine(asm_line=0, text="nop", kind="instruction")

    with pytest.raises(ValueError, match="out-of-range source_file_id"):
        CompilationResult(
            compiler=_sample_compiler(),
            files=("<stdin>",),
            lines=(
                AsmLine(
                    asm_line=1,
                    text="\tnop",
                    kind="instruction",
                    source_file_id=1,
                    source_line=1,
                ),
            ),
        )

    with pytest.raises(ValueError, match="must equal 2"):
        CompilationResult(
            compiler=_sample_compiler(),
            files=("<stdin>",),
            lines=(
                AsmLine(asm_line=1, text="f:", kind="label"),
                AsmLine(asm_line=3, text="\tret", kind="instruction"),
            ),
        )


def test_schema_version_and_truncation_flag() -> None:
    truncated = CompilationResult(
        compiler=_sample_compiler(),
        ok=True,
        truncated=True,
        files=("<stdin>",),
        lines=(
            AsmLine(asm_line=1, text="\tnop", kind="instruction", source_file_id=0, source_line=1),
        ),
        mappings=LineMappings(
            source_to_asm={1: (1,)},
            asm_to_source={1: SourceLocation(file_id=0, line=1)},
        ),
    )
    assert CompilationResult.from_json(truncated.to_json()).truncated is True

    raw = truncated.to_dict()
    raw["schema_version"] = 2
    with pytest.raises(ValueError, match="Unsupported schema_version"):
        CompilationResult.from_dict(raw)


def test_command_spec_validation() -> None:
    spec = CommandSpec(argv=("clang++", "-S", "-o", "-", "-"))
    assert spec.input_mode == "stdin"
    assert spec.output_mode == "stdout"

    with pytest.raises(ValueError, match="must not be empty"):
        CommandSpec(argv=())


def test_command_spec_and_line_mappings_are_truly_immutable() -> None:
    spec = CommandSpec(argv=("clang++", "-S"), env={"A": "1"})
    with pytest.raises(TypeError):
        spec.env["B"] = "2"  # type: ignore[index]

    mappings = LineMappings(
        source_to_asm={1: (1,)},
        asm_to_source={1: SourceLocation(file_id=0, line=1)},
    )
    with pytest.raises(TypeError):
        mappings.source_to_asm[2] = (2,)  # type: ignore[index]
    with pytest.raises(TypeError):
        mappings.asm_to_source[2] = SourceLocation(file_id=0, line=2)  # type: ignore[index]


def test_c_cpp_joined_dash_x_not_duplicated() -> None:
    from vice_core.adapters.c_cpp import ClangAdapter
    from vice_core.schema import CompileRequest

    adapter = ClangAdapter(
        executable_override="clang++",
        target_override="x86_64-linux-gnu",
        version_override="clang 18",
    )
    req = CompileRequest(
        source_text="int f() { return 1; }\n",
        filetype="cpp",
        extra_args=("-xc",),
    )
    spec = adapter.build_command(req)
    assert "-xc" in spec.argv
    assert "-x" not in spec.argv


def test_workspace_trust_store_concurrent_trust(tmp_path: object) -> None:
    import threading
    from pathlib import Path

    from vice_core.config import WorkspaceTrustStore

    assert isinstance(tmp_path, Path)
    store = WorkspaceTrustStore(tmp_path / "trust.json")
    files = []
    for i in range(8):
        p = tmp_path / f"cfg_{i}.toml"
        p.write_text(f"extra_args = ['-O{i % 3}']\n", encoding="utf-8")
        files.append(p)

    threads = [threading.Thread(target=store.trust, args=(f,)) for f in files]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    assert all(store.is_trusted(f) for f in files)


def test_workspace_trust_store_concurrent_trust_across_instances(tmp_path: object) -> None:
    """Threads using distinct store objects on one file must not lose entries (#255)."""
    import threading
    from pathlib import Path

    from vice_core.config import WorkspaceTrustStore

    assert isinstance(tmp_path, Path)
    store_path = tmp_path / "trust.json"
    files = []
    for i in range(16):
        p = tmp_path / f"cfg_{i}.toml"
        p.write_text(f"extra_args = ['-O{i % 3}']\n", encoding="utf-8")
        files.append(p)

    errors: list[BaseException] = []

    def worker(path: Path) -> None:
        try:
            WorkspaceTrustStore(store_path).trust(path)
        except BaseException as exc:  # pragma: no cover - surfaced via assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(f,)) for f in files]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert not any(t.is_alive() for t in threads), "trust() threads did not finish in time"
    assert errors == []
    store = WorkspaceTrustStore(store_path)
    assert all(store.is_trusted(f) for f in files)
    assert len(store.list_trusted()) == len(files)


def test_workspace_trust_store_unreadable_store_never_wipes_entries(
    tmp_path: object, monkeypatch: object
) -> None:
    """A failed read inside trust() must raise, not overwrite trust.json with one entry."""
    from pathlib import Path

    import pytest

    from vice_core.config import WorkspaceTrustStore

    assert isinstance(tmp_path, Path)
    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    store_path = tmp_path / "trust.json"
    store = WorkspaceTrustStore(store_path)
    first = tmp_path / "a.toml"
    first.write_text("extra_args = []\n", encoding="utf-8")
    store.trust(first)
    before = store_path.read_bytes()

    second = tmp_path / "b.toml"
    second.write_text("extra_args = ['-O2']\n", encoding="utf-8")
    real_read_text = Path.read_text

    def flaky_read_text(self: Path, *args: object, **kwargs: object) -> str:
        if self == store_path:
            raise OSError(13, "simulated sharing violation")
        return real_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    with pytest.raises(OSError):
        store.trust(second)
    # Read-only queries still fail closed.
    assert store.list_trusted() == {}
    monkeypatch.undo()

    assert store_path.read_bytes() == before
    assert store.is_trusted(first)
    assert not store.is_trusted(second)


def test_retry_transient_oserror_retries_windows_sharing_violations(monkeypatch: object) -> None:
    import pytest

    from vice_core import config

    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    monkeypatch.setattr(config.sys, "platform", "win32")
    monkeypatch.setattr(config.time, "sleep", lambda _s: None)
    calls = {"n": 0}

    def flaky() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError(13, "sharing violation")
        return "ok"

    assert config._retry_transient_oserror(flaky) == "ok"
    assert calls["n"] == 3

    monkeypatch.setattr(config.sys, "platform", "linux")
    calls["n"] = 0
    with pytest.raises(PermissionError):
        config._retry_transient_oserror(flaky)
    assert calls["n"] == 1
