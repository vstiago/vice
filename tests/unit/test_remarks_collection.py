"""Opt-in optimization-remark collection (#259): request schema, adapters, runner,
registry wiring, flag policies, MCP security gates and live toolchain checks."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from vice_core.adapters.c_cpp import REMARKS_PLACEHOLDER, ClangAdapter, GccAdapter
from vice_core.adapters.rust import RustcAdapter
from vice_core.adapters.zig import ZigAdapter
from vice_core.compile_db import sanitize_compile_db_args
from vice_core.config import WorkspaceTrustStore
from vice_core.flag_policy import GNU_CC_POLICY, RUSTC_POLICY, FlagPolicyError, check_args
from vice_core.mcp_server import McpServer
from vice_core.registry import CompilerRegistry, _result_from_run, compile_source
from vice_core.rpc import RpcServer
from vice_core.runner import RunResult, run_command_spec
from vice_core.schema import CommandSpec, CompileRequest, CompilerInfo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "remarks"
LOOPS_C = (FIXTURES / "loops.c").read_text(encoding="utf-8")
LOOPS_RS = (FIXTURES / "loops.rs").read_text(encoding="utf-8")

_ASM = '\t.text\n\t.file\t"<stdin>"\nuse:\n\tret\n'


def _clang() -> ClangAdapter:
    return ClangAdapter(
        executable_override="clang", version_override="clang 18", target_override="x86_64"
    )


def _gcc() -> GccAdapter:
    return GccAdapter(
        executable_override="gcc", version_override="gcc 13", target_override="x86_64"
    )


def _run(**kwargs: Any) -> RunResult:
    base: dict[str, Any] = {"exit_code": 0, "stdout": _ASM, "stderr": "", "raw_bytes": len(_ASM)}
    base.update(kwargs)
    return RunResult(**base)


# ---------------------------------------------------------------------------
# CompileRequest.remarks
# ---------------------------------------------------------------------------


def test_compile_request_remarks_defaults_and_validation() -> None:
    req = CompileRequest(source_text="")
    assert req.remarks == "off"
    assert req.to_dict()["remarks"] == "off"
    for mode in ("off", "missed", "passed", "analysis", "all"):
        assert CompileRequest.from_dict({"source_text": "", "remarks": mode}).remarks == mode
    with pytest.raises(ValueError, match="remarks"):
        CompileRequest(source_text="", remarks="bogus")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="remarks"):
        CompileRequest.from_dict({"source_text": "", "remarks": "verbose"})
    with pytest.raises(ValueError, match="remarks"):
        CompileRequest.from_dict({"source_text": "", "remarks": True})


# ---------------------------------------------------------------------------
# Adapter command construction
# ---------------------------------------------------------------------------


def test_clang_remark_flags_use_runner_temp_placeholder() -> None:
    off = _clang().build_command(CompileRequest(source_text="", filetype="c"))
    assert not any("optimization-record" in a for a in off.argv)
    assert off.remarks_placeholder == ""

    spec = _clang().build_command(CompileRequest(source_text="", filetype="c", remarks="missed"))
    assert "-fsave-optimization-record" in spec.argv
    assert f"-foptimization-record-file={REMARKS_PLACEHOLDER}" in spec.argv
    assert spec.remarks_placeholder == REMARKS_PLACEHOLDER
    # Remark flags precede the stdin input marker.
    assert spec.argv.index("-fsave-optimization-record") < spec.argv.index("-")


def test_gcc_remark_flags_use_runner_temp_placeholder() -> None:
    spec = _gcc().build_command(CompileRequest(source_text="", filetype="c", remarks="all"))
    assert f"-fopt-info-all={REMARKS_PLACEHOLDER}" in spec.argv
    assert spec.remarks_placeholder == REMARKS_PLACEHOLDER
    assert not any("optimization-record" in a for a in spec.argv)


def test_rustc_remark_flags_are_z_free() -> None:
    rustc = RustcAdapter(
        executable_override="rustc", version_override="1", target_override="x86_64"
    )
    off = rustc.build_command(CompileRequest(source_text="", filetype="rust"))
    assert "remark=all" not in off.argv
    spec = rustc.build_command(CompileRequest(source_text="", filetype="rust", remarks="missed"))
    idx = spec.argv.index("remark=all")
    assert spec.argv[idx - 1] == "-C"
    assert "debuginfo=1" in spec.argv
    assert not any(a.startswith("-Z") for a in spec.argv)
    custom = rustc.build_command(
        CompileRequest(
            source_text="", filetype="rust", remarks="all", extra_args=("-C", "remark=inline")
        )
    )
    assert "remark=all" not in custom.argv
    assert "remark=inline" in custom.argv


# ---------------------------------------------------------------------------
# Runner: record file lives in the private temp dir and is read back capped
# ---------------------------------------------------------------------------

_WRITER = (
    "import sys, pathlib; p = pathlib.Path(sys.argv[1]); "
    "p.write_text('x' * int(sys.argv[2])); print(p)"
)


def test_runner_substitutes_and_reads_remarks_file() -> None:
    spec = CommandSpec(
        argv=(sys.executable, "-c", _WRITER, "{remarks}", "64"),
        remarks_placeholder="{remarks}",
    )
    res = run_command_spec(spec, "", timeout_ms=30_000)
    assert res.exit_code == 0
    assert res.remarks_text == "x" * 64
    assert res.remarks_truncated is False
    record_path = Path(res.stdout.strip())
    assert record_path.name == "remarks.opt"
    assert record_path.parent.name.startswith("vice_")
    # The temp directory (and therefore the record file) is gone afterwards.
    assert not record_path.exists()


def test_runner_caps_remarks_file_at_max_output_bytes() -> None:
    spec = CommandSpec(
        argv=(sys.executable, "-c", _WRITER, "{remarks}", "5000"),
        remarks_placeholder="{remarks}",
    )
    res = run_command_spec(spec, "", timeout_ms=30_000, max_output_bytes=1000)
    assert len(res.remarks_text) == 1000
    assert res.remarks_truncated is True


def test_runner_ignores_placeholder_unless_enabled() -> None:
    spec = CommandSpec(argv=(sys.executable, "-c", "import sys; print(sys.argv[1])", "{remarks}"))
    res = run_command_spec(spec, "", timeout_ms=30_000)
    assert res.stdout.strip() == "{remarks}"
    assert res.remarks_text == ""


# ---------------------------------------------------------------------------
# Registry wiring (offline, golden fixtures)
# ---------------------------------------------------------------------------


def _result(adapter: Any, req: CompileRequest, run: RunResult) -> Any:
    info = CompilerInfo(id=adapter.id, executable="cc")
    return _result_from_run(adapter, req, info, run, [])


def test_registry_attaches_filtered_clang_record_remarks() -> None:
    record = (FIXTURES / "clang_loops.opt.yaml").read_text(encoding="utf-8")
    req = CompileRequest(source_text=LOOPS_C, filetype="c", remarks="missed", demangle=False)
    res = _result(_clang(), req, _run(remarks_text=record))
    assert res.ok
    assert len(res.remarks) == 4
    assert {r.kind for r in res.remarks} == {"missed"}
    assert all(r.file_id == 0 for r in res.remarks)
    assert res.to_dict()["remarks"][0]["pass_name"] == "loop-vectorize"

    res_all = _result(
        _clang(), CompileRequest(source_text="", remarks="all"), _run(remarks_text=record)
    )
    assert len(res_all.remarks) == 31


def test_registry_falls_back_to_rpass_stderr_for_clang() -> None:
    stderr = (FIXTURES / "clang_rpass.stderr.txt").read_text(encoding="utf-8")
    req = CompileRequest(source_text="", remarks="passed", demangle=False)
    res = _result(_clang(), req, _run(stderr=stderr))
    assert [r.pass_name for r in res.remarks] == ["inline", "loop-unroll", "loop-vectorize"]


def test_registry_gcc_and_rustc_remarks() -> None:
    gcc_text = (FIXTURES / "gcc_loops.fopt-info.txt").read_text(encoding="utf-8")
    res = _result(
        _gcc(), CompileRequest(source_text="", remarks="passed"), _run(remarks_text=gcc_text)
    )
    assert len(res.remarks) == 5

    rust_err = (FIXTURES / "rustc_loops.stderr.txt").read_text(encoding="utf-8")
    rustc = RustcAdapter(
        executable_override="rustc", version_override="1", target_override="x86_64"
    )
    req = CompileRequest(source_text="", remarks="all", demangle=False)
    res = _result(rustc, req, _run(stderr=rust_err))
    assert len(res.remarks) == 33
    located = [r for r in res.remarks if r.line is not None]
    assert all(r.file_id is not None for r in located)
    assert any(r.file_id == 0 and r.line == 7 for r in located)
    # rustc remark notes never surface as diagnostics or stay duplicated in raw_stderr.
    assert not any("loop-vectorize" in d.message for d in res.diagnostics)
    assert "loop-vectorize" not in res.raw_stderr

    trunc_res = _result(rustc, req, _run(stderr=rust_err, truncated=True))
    assert any(d.severity == "note" and "truncated" in d.message for d in trunc_res.diagnostics)


def test_gcc_adapter_detects_apple_clang_for_remarks() -> None:
    from vice_core.adapters.c_cpp import GccAdapter

    apple_gcc = GccAdapter(
        executable_override="gcc",
        version_override="Apple clang version 21.0.0 (clang-2100.0.123)",
        target_override="arm64-apple-darwin25.0.0",
    )
    req = CompileRequest(source_text="int f(void){return 0;}\n", filetype="c", remarks="all")
    args = apple_gcc.remark_args(req)
    assert "-fsave-optimization-record" in args
    assert not any(a.startswith("-fopt-info") for a in args)
    record = (FIXTURES / "clang_loops.opt.yaml").read_text(encoding="utf-8")
    raw = apple_gcc.parse_remarks(record, "", req)
    assert any(r.pass_name == "loop-vectorize" for r in raw)


def test_registry_remarks_off_and_failures_attach_nothing() -> None:
    record = (FIXTURES / "clang_loops.opt.yaml").read_text(encoding="utf-8")
    res = _result(_clang(), CompileRequest(source_text=""), _run(remarks_text=record))
    assert res.remarks == () and res.to_dict()["remarks"] == []
    failed = _result(
        _clang(),
        CompileRequest(source_text="", remarks="all"),
        _run(exit_code=1, stdout="", stderr="<stdin>:1:1: error: boom", remarks_text=record),
    )
    assert not failed.ok and failed.remarks == ()


def test_registry_notes_truncated_records_and_unsupported_adapters() -> None:
    record = (FIXTURES / "clang_loops.opt.yaml").read_text(encoding="utf-8")
    res = _result(
        _clang(),
        CompileRequest(source_text="", remarks="all"),
        _run(remarks_text=record[:2000], remarks_truncated=True),
    )
    assert res.remarks
    assert any("truncated" in d.message for d in res.diagnostics)

    zig = ZigAdapter(executable_override="zig")
    res = _result(zig, CompileRequest(source_text="", remarks="all"), _run())
    assert res.remarks == ()
    assert any(
        d.severity == "note" and "not supported" in d.message and "zig" in d.message
        for d in res.diagnostics
    )


# ---------------------------------------------------------------------------
# RPC filters
# ---------------------------------------------------------------------------


def test_rpc_compile_rejects_invalid_remarks_mode(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "none.toml", load_plugins=False)
    server = RpcServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))
    req = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "compile",
        "params": {"source_text": "x = 1\n", "compiler_id": "python-dis", "remarks": "loud"},
    }
    out = io.BytesIO()
    server.serve(io.BytesIO((json.dumps(req) + "\n").encode("utf-8")), out)
    messages = [json.loads(line) for line in out.getvalue().decode("utf-8").splitlines()]
    reply = next(m for m in messages if m.get("id") == 7)
    assert reply["error"]["code"] == -32602
    assert "remarks" in reply["error"]["message"]


# ---------------------------------------------------------------------------
# Flag policies & MCP security
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "flag",
    [
        "-Rpass=loop-vectorize",
        "-Rpass-missed=.*",
        "-foptimization-record-passes=inline|loop-vectorize",
        "-fdiagnostics-show-hotness",
        "-fdiagnostics-hotness-threshold=auto",
        "-fopt-info-vec-missed",
    ],
)
def test_gnu_policy_allows_remark_controls(flag: str) -> None:
    check_args((flag,), GNU_CC_POLICY)


@pytest.mark.parametrize(
    "flag",
    [
        "-foptimization-record-file=/abs/path.yaml",
        "-foptimization-record-file=rel.yaml",
        "-fsave-optimization-record",
        "-fsave-optimization-record=yaml",
        "-fopt-info-all=/tmp/x.txt",
        "-fopt-info-vec-missed=out.txt",
        "-foptimization-record-passes=../../etc",
    ],
)
def test_gnu_policy_rejects_record_output_paths(flag: str) -> None:
    with pytest.raises(FlagPolicyError):
        check_args((flag,), GNU_CC_POLICY)


def test_rustc_policy_allows_remark_but_not_remark_dir() -> None:
    check_args(("-C", "remark=all"), RUSTC_POLICY)
    check_args(("-Cremark=loop-vectorize,inline",), RUSTC_POLICY)
    for bad in (("-Zremark-dir=/tmp/x",), ("-Z", "remark-dir=/tmp/x"), ("-C", "remark=/tmp/x")):
        with pytest.raises(FlagPolicyError):
            check_args(bad, RUSTC_POLICY)


def _mcp_call(srv: McpServer, arguments: dict[str, Any]) -> dict[str, Any]:
    out = io.BytesIO()
    req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "compile_code", "arguments": arguments},
    }
    srv.handle_line((json.dumps(req) + "\n").encode("utf-8"), out)
    return dict(json.loads(out.getvalue().decode("utf-8")))


@pytest.mark.requires_tool("clang")
@pytest.mark.parametrize(
    "bad_args",
    [
        ["-foptimization-record-file=/abs/path"],
        ["-fsave-optimization-record"],
        ["-fsave-optimization-record=bitstream"],
        ["-fopt-info-all=/tmp/leak.txt"],
        ["-mllvm", "-pass-remarks-output=/tmp/x.yaml"],
    ],
)
def test_mcp_rejects_user_supplied_record_output_paths(tmp_path: Path, bad_args: list[str]) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "none.toml", load_plugins=False)
    srv = McpServer(registry=reg, trust_store=WorkspaceTrustStore(tmp_path / "trust.json"))
    resp = _mcp_call(
        srv,
        {"source_text": "int f(void){return 1;}\n", "compiler_id": "clang", "extra_args": bad_args},
    )
    assert "error" in resp
    assert resp["error"]["code"] == -32602
    assert not (tmp_path / "path").exists()


def test_compile_db_strips_record_output_flags(tmp_path: Path) -> None:
    raw = [
        "clang",
        "-O2",
        "-fsave-optimization-record",
        "-foptimization-record-file=/abs/out.yaml",
        "-fopt-info-all=leak.txt",
        "-fopt-info-vec",
        "-c",
        "main.c",
    ]
    out = sanitize_compile_db_args(raw, source_file="main.c", directory=tmp_path)
    assert out == ("-O2",)


# ---------------------------------------------------------------------------
# Live toolchains (skip when missing)
# ---------------------------------------------------------------------------


def _live(compiler_id: str, source: str, filetype: str, mode: str, args: tuple[str, ...]) -> Any:
    return compile_source(
        CompileRequest(
            source_text=source,
            source_path=f"loops.{'rs' if filetype == 'rust' else 'c'}",
            filetype=filetype,
            compiler_id=compiler_id,
            extra_args=args,
            remarks=mode,  # type: ignore[arg-type]
            timeout_ms=60_000,
        ),
        registry=CompilerRegistry(user_config_path=Path("/nonexistent/compilers.toml")),
    )


@pytest.mark.requires_tool("clang")
def test_live_clang_attaches_remarks() -> None:
    res = _live("clang", LOOPS_C, "c", "all", ("-O2",))
    assert res.ok, res.raw_stderr
    kinds = {r.kind for r in res.remarks}
    assert {"passed", "missed"} <= kinds
    assert any(r.pass_name == "loop-vectorize" and r.file_id == 0 for r in res.remarks)
    assert any(r.function == "use" for r in res.remarks)
    missed = _live("clang", LOOPS_C, "c", "missed", ("-O2",))
    assert missed.remarks and {r.kind for r in missed.remarks} == {"missed"}


@pytest.mark.requires_tool("gcc")
def test_live_gcc_attaches_remarks() -> None:
    res = _live("gcc", LOOPS_C, "c", "passed", ("-O3",))
    assert res.ok, res.raw_stderr
    assert res.remarks
    assert all(r.kind == "passed" and r.file_id == 0 for r in res.remarks)
    assert any(r.pass_name in ("vect", "inline", "loop-vectorize") for r in res.remarks)


@pytest.mark.requires_tool("rustc")
def test_live_rustc_attaches_remarks() -> None:
    res = _live("rustc", LOOPS_RS, "rust", "all", ("-C", "opt-level=3"))
    assert res.ok, res.raw_stderr
    assert any(r.kind == "passed" and r.pass_name == "loop-vectorize" for r in res.remarks)
    assert any(r.file_id == 0 and r.line == 7 for r in res.remarks)
