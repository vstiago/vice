"""Unit tests for CUDA PTX/SASS parsers, ptxas -v metrics, and CUDA adapters."""

from __future__ import annotations

from pathlib import Path

from vice_core.parsers.ptx import parse_ptx_assembly, parse_ptxas_info

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "cuda"


def test_parse_ptx_golden_fixture() -> None:
    raw = (FIXTURES_DIR / "saxpy.ptx").read_text(encoding="utf-8")
    parsed = parse_ptx_assembly(raw, source_path="saxpy.cu", demangle=False)

    assert parsed.files == ("/proj/saxpy.cu",)
    assert parsed.instruction_count == 20
    labels = [ln.text for ln in parsed.lines if ln.kind == "label"]
    assert "_Z5saxpyifPKfPf:" in labels
    # Referenced branch target kept; unreferenced $L__BB0_1 dropped.
    assert "$L__BB0_2:" in labels
    assert "$L__BB0_1:" not in labels
    # Debug section and boilerplate directives stripped.
    assert not any(".version" in ln.text or "0x00000001" in ln.text for ln in parsed.lines)
    # Predicated branch and FMA instruction preserved with source lines.
    assert any("@%p1 bra" in ln.text for ln in parsed.lines)
    assert any("fma.rn.f32" in ln.text for ln in parsed.lines)
    assert 3 in parsed.mappings.source_to_asm
    assert 4 in parsed.mappings.source_to_asm
    assert 5 in parsed.mappings.source_to_asm
    assert 6 in parsed.mappings.source_to_asm


def test_parse_ptx_keeps_directives_and_unused_labels_when_requested() -> None:
    raw = (FIXTURES_DIR / "saxpy.ptx").read_text(encoding="utf-8")
    parsed = parse_ptx_assembly(
        raw,
        source_path="saxpy.cu",
        demangle=False,
        filter_directives=False,
        filter_unused_labels=False,
    )
    texts = [ln.text for ln in parsed.lines]
    assert "$L__BB0_1:" in texts
    assert any(".version 8.4" in t for t in texts)
    assert any(".reg .f32" in t for t in texts)


def test_parse_ptxas_info_notes_and_spill_warnings() -> None:
    stderr = (
        "ptxas info    : 0 bytes gmem\n"
        "ptxas info    : Compiling entry function '_Z5saxpyifPKfPf' for 'sm_80'\n"
        "ptxas info    : Function properties for _Z5saxpyifPKfPf\n"
        "    0 bytes stack frame, 0 bytes spill stores, 0 bytes spill loads\n"
        "ptxas info    : Used 16 registers, 384 bytes cmem[0], 1024 bytes smem\n"
        "ptxas info    : Compiling entry function '_Z5heavyPf' for 'sm_80'\n"
        "ptxas info    : Function properties for _Z5heavyPf\n"
        "    32 bytes stack frame, 16 bytes spill stores, 16 bytes spill loads\n"
        "ptxas info    : Used 64 registers, 128 bytes lmem, 384 bytes cmem[0]\n"
    )
    diags = parse_ptxas_info(stderr, source_path="saxpy.cu", demangle=False)
    assert len(diags) == 3
    # Clean saxpy kernel -> note with register + smem count
    assert diags[0].severity == "note"
    assert "16 registers" in diags[0].message
    assert "1024 B smem" in diags[0].message
    assert "[sm_80]" in diags[0].message
    # Heavy kernel -> warning for stack frame/spills AND warning for lmem > 0
    assert diags[1].severity == "warning"
    assert "register spill" in diags[1].message
    assert "32 B stack frame" in diags[1].message
    assert diags[2].severity == "warning"
    assert "128 B lmem" in diags[2].message


def test_parse_sass_golden_fixture() -> None:
    from vice_core.parsers.sass import parse_sass_disassembly

    raw = (FIXTURES_DIR / "saxpy.sass").read_text(encoding="utf-8")
    parsed = parse_sass_disassembly(raw, source_path="saxpy.cu", demangle=False)
    assert parsed.files == ("/proj/saxpy.cu",)
    assert parsed.instruction_count == 11
    labels = [ln.text for ln in parsed.lines if ln.kind == "label"]
    assert "_Z5saxpyifPKfPf:" in labels
    assert any("FFMA R4, R4" in ln.text for ln in parsed.lines)
    assert any("@P0 EXIT ;" in ln.text for ln in parsed.lines)
    # Encoding hex comments stripped by default
    assert not any("0x00000a00ff017624" in ln.text for ln in parsed.lines)
    for ln_no in (3, 4, 5, 6):
        assert ln_no in parsed.mappings.source_to_asm


def test_cuda_ptx_adapter_nvcc_and_clang_commands() -> None:
    from vice_core.adapters.cuda import CudaPtxAdapter
    from vice_core.schema import CompileRequest

    req = CompileRequest(
        source_text="__global__ void k() {}\n",
        source_path="/proj/kernel.cu",
        filetype="cuda",
        extra_args=("-arch=sm_89", "--use_fast_math"),
    )

    nvcc_adapter = CudaPtxAdapter(executable_override="/usr/local/cuda/bin/nvcc")
    nvcc_spec = nvcc_adapter.build_command(req)
    assert nvcc_spec.argv[:4] == (
        "/usr/local/cuda/bin/nvcc",
        "-ptx",
        "-lineinfo",
        "--ptxas-options=-v",
    )
    assert "-O2" in nvcc_spec.argv
    assert "-arch=sm_89" in nvcc_spec.argv
    assert nvcc_spec.input_mode == "file"
    assert nvcc_spec.output_mode == "file"

    clang_adapter = CudaPtxAdapter(executable_override="/usr/bin/clang++")
    clang_spec = clang_adapter.build_command(req)
    assert "--cuda-device-only" in clang_spec.argv
    assert "-S" in clang_spec.argv
    assert "-g" in clang_spec.argv


def test_cuda_sass_adapter_command_and_missing_tools() -> None:
    from vice_core.adapters.cuda import CudaSassAdapter
    from vice_core.schema import CompileRequest

    adapter = CudaSassAdapter(nvcc_override="nvcc", disassembler_override="cuobjdump")
    req = CompileRequest(
        source_text="__global__ void k() {}\n",
        source_path="/proj/kernel.cu",
        filetype="cuda",
        extra_args=("-arch=sm_80",),
    )
    spec = adapter.build_command(req)
    assert "-cubin" in spec.argv
    assert "-lineinfo" in spec.argv
    assert "--ptxas-options=-v" in spec.argv

    # Missing nvcc returns not_found=True cleanly without spawning.
    missing = CudaSassAdapter(nvcc_override=None, disassembler_override=None)
    missing._resolve_tools = lambda: (None, None)  # type: ignore[method-assign]
    res = missing.execute(req, spec)
    assert res.not_found is True
    assert "nvcc" in res.stderr


def test_cuda_registry_routing_and_aliases(tmp_path: Path) -> None:
    from vice_core.registry import CompilerRegistry, infer_source_language

    assert infer_source_language(source_path="kernel.cu") == "cuda"
    assert infer_source_language(source_path="device.cuh") == "cuda"
    assert infer_source_language(filetype="cuda") == "cuda"

    reg = CompilerRegistry(user_config_path=tmp_path / "missing.toml", load_plugins=False)
    for alias in ("cuda-ptx", "cuda", "ptx", "nvcc"):
        adapter = reg.get(alias)
        assert adapter is not None and adapter.id == "cuda-ptx"
    for alias in ("cuda-sass", "sass"):
        adapter = reg.get(alias)
        assert adapter is not None and adapter.id == "cuda-sass"


def test_cuda_flag_policy_allows_safe_and_blocks_dangerous() -> None:
    import pytest

    from vice_core.flag_policy import CUDA_POLICY, FlagPolicyError, check_args

    # Safe CUDA flags
    check_args(
        (
            "-O3",
            "-arch=sm_80",
            "--gpu-architecture=sm_90",
            "-gencode=arch=compute_80,code=sm_80",
            "--use_fast_math",
            "-ftz=true",
            "-maxrregcount=64",
            "--cuda-gpu-arch=sm_89",
            "-std=c++20",
            "-DBLOCK_SIZE=256",
            "-Iinclude",
        ),
        CUDA_POLICY,
    )

    # Dangerous / RCE / file-write flags must be rejected
    dangerous_cases = [
        ("-Xcompiler", "-wrapper,/bin/sh,-c,id"),
        ("-Xptxas", "-o,/tmp/pwn"),
        ("-ccbin", "/tmp/evil"),
        ("--compiler-bindir=/tmp/evil",),
        ("-o", "/tmp/out.ptx"),
        ("--output-file=/tmp/out.ptx",),
        ("-odir", "/tmp"),
        ("-include", "/etc/passwd"),
        ("@/tmp/flags.rsp",),
        ("-I/etc",),
        ("-I../secret",),
    ]
    for bad in dangerous_cases:
        with pytest.raises(FlagPolicyError):
            check_args(bad, CUDA_POLICY)


def test_cuda_ptx_adapter_parse_and_diagnostics() -> None:
    from vice_core.adapters.cuda import CudaPtxAdapter
    from vice_core.schema import CompileRequest

    adapter = CudaPtxAdapter(executable_override="nvcc")
    assert adapter.name == "CUDA PTX (nvcc / clang)"
    assert adapter.flag_policy() is not None
    req = CompileRequest(
        source_text="__global__ void k() {}", source_path="saxpy.cu", filetype="cuda"
    )
    spec = adapter.build_command(req)
    info = adapter.compiler_info(spec)
    assert info.id == "cuda-ptx"
    assert info.target == "nvptx64"

    raw = (FIXTURES_DIR / "saxpy.ptx").read_text(encoding="utf-8")
    parsed = adapter.parse_assembly(raw, req)
    assert parsed.instruction_count == 20

    stderr = (
        "saxpy.cu(10): warning: variable unused\n"
        "ptxas info    : Compiling entry function '_Z5saxpyifPKfPf' for 'sm_80'\n"
        "ptxas info    : Function properties for _Z5saxpyifPKfPf\n"
        "    32 bytes stack frame, 8 bytes spill stores, 8 bytes spill loads\n"
        "ptxas info    : Used 16 registers, 352 bytes cmem[0]\n"
    )
    diags = adapter.parse_diagnostics(stderr, req)
    assert any("16 registers" in d.message for d in diags)
    assert any(d.severity == "warning" and "spill" in d.message.lower() for d in diags)


def test_cuda_sass_adapter_mocked_execute_pipeline(monkeypatch: object) -> None:
    from vice_core.adapters import cuda as cuda_mod
    from vice_core.adapters.cuda import CudaSassAdapter
    from vice_core.runner import CommandSpec, RunResult
    from vice_core.schema import CompileRequest

    sass_fixture = (FIXTURES_DIR / "saxpy.sass").read_text(encoding="utf-8")
    calls: list[tuple[str, ...]] = []

    def fake_run(spec: CommandSpec, source: str, **kwargs: object) -> RunResult:
        calls.append(spec.argv)
        if spec.argv[0] == "nvcc":
            # Write dummy cubin at -o <path>
            out_idx = spec.argv.index("-o") + 1
            Path(spec.argv[out_idx]).write_bytes(b"\x7fELF")
            return RunResult(
                exit_code=0,
                stdout="",
                stderr="ptxas info    : Compiling entry function '_Z5saxpyifPKfPf' for 'sm_80'\n"
                "ptxas info    : Used 12 registers, 352 bytes cmem[0]\n",
                raw_bytes=0,
                compile_ms=15,
            )
        return RunResult(
            exit_code=0,
            stdout=sass_fixture,
            stderr="",
            raw_bytes=len(sass_fixture.encode("utf-8")),
            compile_ms=8,
        )

    monkeypatch.setattr(cuda_mod, "run_command_spec", fake_run)  # type: ignore[attr-defined]

    adapter = CudaSassAdapter(nvcc_override="nvcc", disassembler_override="cuobjdump")
    assert adapter.name.startswith("CUDA SASS")
    assert adapter.flag_policy() is not None
    req = CompileRequest(
        source_text="__global__ void k() {}", source_path="saxpy.cu", filetype="cuda"
    )
    spec = adapter.build_command(req)
    info = adapter.compiler_info(spec)
    assert info.id == "cuda-sass"

    res = adapter.execute(req, spec)
    assert res.exit_code == 0
    assert res.compile_ms == 23
    assert len(calls) == 2
    assert "--dump-sass" in calls[1]
    assert "Used 12 registers" in res.stderr

    parsed = adapter.parse_assembly(res.stdout, req)
    assert parsed.instruction_count == 11
    diags = adapter.parse_diagnostics(res.stderr, req)
    assert any("12 registers" in d.message for d in diags)
