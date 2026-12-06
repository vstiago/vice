"""Unit, RPC, CLI, and live Clang tests for LLVM optimization pass pipeline explorer."""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path

import pytest

from vice_core.cli import main as cli_main
from vice_core.opt_pipeline import run_opt_pipeline
from vice_core.parsers.opt_pipeline import parse_opt_pipeline
from vice_core.rpc import RpcServer

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GOLDEN_PASSES = FIXTURES / "opt_pipeline" / "math_cpp_O2.passes.txt"
SAMPLE_CPP = FIXTURES / "sources" / "math_cpp.cpp"


def _has_clang() -> bool:
    return bool(shutil.which("clang") or Path(r"C:\Program Files\LLVM\bin\clang.exe").is_file())


def test_parse_opt_pipeline_changed_only_and_diff_cues() -> None:
    raw = GOLDEN_PASSES.read_text(encoding="utf-8")
    passes, total_raw, truncated = parse_opt_pipeline(
        raw,
        changed_only=True,
        strip_metadata=True,
        demangle=False,
    )
    assert total_raw == 5
    assert truncated is False
    # Annotation2MetadataPass and InstCombinePass are no-ops and filtered out.
    assert [p.name for p in passes] == [
        "MemProfRemoveInfo",
        "SROAPass",
        "SimplifyCFGPass",
    ]
    assert passes[0].index == 1
    assert passes[0].raw_index == 1
    assert passes[0].diff_cues == {}
    # Metadata lines stripped
    assert not any(
        ln.startswith(("source_filename", "target ", "attributes #", "!"))
        for ln in passes[0].ir_lines
    )

    # SROAPass eliminates alloca/store/load -> diff cues and removed lines populated
    sroa = passes[1]
    assert sroa.changed is True
    assert sroa.removed > 0 or sroa.modified > 0
    assert len(sroa.diff_cues) >= 1
    assert any("mul nsw i32 %0, %0" in ln for ln in sroa.ir_lines)

    # SimplifyCFGPass adds local_unnamed_addr on define line -> line 1 marked changed
    cfg = passes[2]
    assert cfg.modified >= 1
    assert cfg.diff_cues.get(1) == "changed"


def test_parse_opt_pipeline_include_all_and_max_passes_cap() -> None:
    raw = GOLDEN_PASSES.read_text(encoding="utf-8")
    all_passes, total_raw, truncated = parse_opt_pipeline(
        raw,
        changed_only=False,
        demangle=False,
    )
    assert total_raw == 5
    assert truncated is False
    assert len(all_passes) == 5
    assert all_passes[1].name == "Annotation2MetadataPass"
    assert all_passes[1].changed is False

    capped, _, was_truncated = parse_opt_pipeline(
        raw,
        changed_only=False,
        demangle=False,
        max_passes=2,
    )
    assert len(capped) == 2
    assert was_truncated is True


def test_parse_opt_pipeline_legacy_header_without_semicolon_or_scope() -> None:
    legacy = "*** IR Dump After SROA ***\ndefine i32 @f(i32 %x) {\n  ret i32 %x\n}\n"
    passes, total_raw, _ = parse_opt_pipeline(legacy, demangle=False)
    assert total_raw == 1
    assert len(passes) == 1
    assert passes[0].name == "SROA"
    assert passes[0].scope == "[module]"


@pytest.mark.skipif(not _has_clang(), reason="clang not installed")
def test_live_clang_opt_pipeline_rpc_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    src = SAMPLE_CPP.read_text(encoding="utf-8")
    res = run_opt_pipeline(
        source_text=src,
        source_path=str(SAMPLE_CPP),
        filetype="cpp",
        extra_args=["-O2"],
        changed_only=True,
    )
    assert res.ok is True, f"opt_pipeline failed: {res.error}"
    assert res.total_raw_passes >= 10
    assert 2 <= len(res.passes) < res.total_raw_passes
    assert any(
        "SROA" in p.name or "InstCombine" in p.name or "Inliner" in p.name for p in res.passes
    )

    # Exercise JSON-RPC `opt_pipeline` method (async worker thread)
    srv = RpcServer()
    req_bytes = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 42,
                "method": "opt_pipeline",
                "params": {
                    "source_text": src,
                    "source_path": str(SAMPLE_CPP),
                    "filetype": "cpp",
                    "extra_args": ["-O2"],
                    "changed_only": True,
                },
            }
        )
        + "\n"
    ).encode("utf-8")
    out_buf = io.BytesIO()
    assert srv.handle_line(req_bytes, out_buf) is True
    for t in list(srv._threads):
        t.join(timeout=15.0)
    resp = json.loads(out_buf.getvalue().decode("utf-8").splitlines()[0])
    assert resp["id"] == 42
    assert resp["result"]["ok"] is True
    assert len(resp["result"]["passes"]) >= 2

    # Exercise `vice passes` text & json CLI
    rc_txt = cli_main(["passes", str(SAMPLE_CPP), "--args", "-O2"])
    assert rc_txt == 0
    txt_out = capsys.readouterr().out
    assert "LLVM Optimization Pipeline" in txt_out

    rc = cli_main(["passes", str(SAMPLE_CPP), "--args", "-O2", "--format", "json"])
    assert rc == 0
    captured = capsys.readouterr()
    cli_payload = json.loads(captured.out)
    assert cli_payload["ok"] is True
    assert len(cli_payload["passes"]) >= 2
