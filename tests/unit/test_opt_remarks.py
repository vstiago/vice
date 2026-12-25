"""Offline tests for the pure optimization-remark parsers and Schema v1.x remarks."""

from __future__ import annotations

from pathlib import Path

import pytest

from vice_core.parsers import opt_remarks
from vice_core.parsers.diagnostics import parse_diagnostics
from vice_core.parsers.opt_remarks import (
    RawRemark,
    filter_remarks,
    parse_clang_rpass,
    parse_gcc_opt_info,
    parse_optimization_records,
    parse_rustc_remarks,
    resolve_remarks,
    summarize_remarks,
)
from vice_core.schema import (
    AsmLine,
    CompilationResult,
    CompilerInfo,
    OptRemark,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "remarks"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Golden fixtures (captured from clang 18, gcc 13, rustc 1.x on tests/fixtures/remarks/loops.*)
# ---------------------------------------------------------------------------


def test_clang_optimization_record_fixture() -> None:
    remarks = parse_optimization_records(_read("clang_loops.opt.yaml"))
    assert len(remarks) == 31
    kinds = {r.kind for r in remarks}
    assert kinds == {"passed", "missed", "analysis"}
    inline = remarks[0]
    assert inline == RawRemark(
        kind="passed",
        pass_name="inline",
        message="'sq' inlined into 'use' with (cost=-15030, threshold=337) at callsite use:0:70;",
        file="<stdin>",
        line=8,
        column=70,
        function="use",
    )
    vec = next(r for r in remarks if r.kind == "passed" and r.pass_name == "loop-vectorize")
    assert vec.line == 8 and vec.column == 37
    assert vec.message.startswith("vectorized loop (vectorization width: 4")
    missed = [r for r in remarks if r.kind == "missed"]
    assert any(r.pass_name == "loop-vectorize" and r.line == 5 for r in missed)
    # !AnalysisFPCommute maps onto "analysis".
    assert any(
        r.kind == "analysis" and "reorder floating-point" in r.message
        for r in remarks
        if r.function == "sum"
    )


def test_gcc_opt_info_fixture() -> None:
    remarks = parse_gcc_opt_info(_read("gcc_loops.fopt-info.txt"))
    assert len(remarks) == 14
    assert remarks[1] == RawRemark(
        kind="passed",
        pass_name="inline",
        message="Inlining sq/0 into use/2.",
        file="<stdin>",
        line=8,
        column=70,
    )
    vec = next(r for r in remarks if r.message == "loop vectorized using 16 byte vectors")
    assert vec.kind == "passed" and vec.pass_name == "vect" and (vec.line, vec.column) == (5, 26)
    # "***** Analysis failed ..." notes are analysis remarks with stars stripped.
    assert any(r.kind == "analysis" and r.message.startswith("Analysis failed") for r in remarks)
    # Unlocated dump noise ("Unit growth for small function inlining ...") is ignored.
    assert not any("Unit growth" in r.message for r in remarks)


def test_clang_rpass_stderr_fixture() -> None:
    remarks = parse_clang_rpass(_read("clang_rpass.stderr.txt"))
    assert len(remarks) == 64
    assert remarks[0].kind == "passed" and remarks[0].pass_name == "inline"
    assert remarks[1].kind == "analysis" and remarks[1].pass_name == "loop-vectorize"
    assert remarks[2].kind == "missed" and (remarks[2].line, remarks[2].column) == (5, 5)
    # Caret/context lines never produce remarks.
    assert all(not r.message.startswith("|") for r in remarks)


def test_legacy_clang_rpass_diagnostics_fixture_parses_as_remarks() -> None:
    raw = (FIXTURES.parent / "diagnostics" / "clang_remarks.stderr.txt").read_text("utf-8")
    remarks = parse_clang_rpass(raw)
    assert [r.kind for r in remarks] == ["passed", "missed", "analysis"]
    assert all(r.pass_name == "loop-vectorize" for r in remarks)
    resolved, files = resolve_remarks(remarks, ["<stdin>"], source_path="src/loop_demo.cpp")
    assert files == ("<stdin>",)
    assert all(r.file_id == 0 for r in resolved)


def test_rustc_remark_fixture() -> None:
    remarks = parse_rustc_remarks(_read("rustc_loops.stderr.txt"))
    assert len(remarks) == 33
    vec = next(r for r in remarks if r.kind == "passed")
    assert vec.pass_name == "loop-vectorize"
    assert (vec.file, vec.line, vec.column) == ("<anon>", 7, 70)
    unlocated = [r for r in remarks if r.file == "<unknown file>"]
    assert unlocated and all(r.line is None and r.column is None for r in unlocated)
    # Indented continuation lines are folded into the message.
    stack = next(r for r in remarks if r.pass_name == "stack-frame-layout")
    assert "Function:" in stack.message
    # Column 0 means "unknown" and is normalized to None.
    assert any(r.line == 7 and r.column is None for r in remarks)


def test_rustc_remark_notes_do_not_leak_into_diagnostics() -> None:
    assert parse_diagnostics(_read("rustc_loops.stderr.txt")) == ()


def test_multiline_rpass_remarks_are_folded() -> None:
    remarks = parse_clang_rpass(_read("clang_rpass.stderr.txt"))
    blocks = [r for r in remarks if r.pass_name == "asm-printer"]
    assert blocks and all(r.kind == "analysis" for r in blocks)
    assert blocks[0].message.startswith("BasicBlock:")
    assert "[-Rpass" not in blocks[0].message
    # A dangling header without a -Rpass tag is ignored.
    assert parse_clang_rpass("a.c:1:2: remark: something else\nnext line\n") == []


# ---------------------------------------------------------------------------
# YAML subset edge cases & guards
# ---------------------------------------------------------------------------

_WRAPPED = """--- !Missed
Pass:            loop-vectorize
Name:            MissedDetails
DebugLoc:        { File: 'some/really/long/path/to/a/source/file/name.cpp',
                   Line: 12, Column: 3 }
Function:        "_Z3fooPi"
Args:
  - String:          "loop not \\"vectorized\\"\\tok"
  - Callee:          bar
    DebugLoc:        { File: 'x.h', Line: 1, Column: 1 }
  - String:          ' it''s fine'
...
"""


def test_yaml_wrapped_flow_mapping_and_quoting() -> None:
    (remark,) = parse_optimization_records(_WRAPPED)
    assert remark.kind == "missed"
    assert remark.file == "some/really/long/path/to/a/source/file/name.cpp"
    assert (remark.line, remark.column) == (12, 3)
    assert remark.function == "_Z3fooPi"
    assert remark.message == 'loop not "vectorized" okbar it\'s fine'


def test_yaml_unknown_tags_and_truncated_documents() -> None:
    text = (
        "--- !Bogus\nPass: x\nName: y\n...\n"
        "--- !Passed\nPass: inline\nName: Inlined\nDebugLoc: { File: a.c, Line: 3, Column: 0 }\n"
        "Args:\n  - Callee: f\n  - String: ' inlined'\n...\n"
        "--- !Missed\nPass: gvn\nName: LoadClobbered\nDebugLoc: { File: a.c, Line: 9"
    )
    remarks = parse_optimization_records(text)
    assert [r.kind for r in remarks] == ["passed", "missed"]
    assert remarks[0].message == "f inlined"
    assert remarks[0].column is None  # Column 0 -> None (never magic 0)
    # The truncated flow mapping is tolerated (best-effort).
    assert remarks[1].pass_name == "gvn"


def test_yaml_depth_guard_rejects_deep_nesting() -> None:
    deep = "{ " * (opt_remarks.MAX_FLOW_DEPTH + 2) + "x" + " }" * (opt_remarks.MAX_FLOW_DEPTH + 2)
    text = f"--- !Passed\nPass: p\nName: n\nDebugLoc: {deep}\nArgs:\n  - String: hi\n...\n"
    assert parse_optimization_records(text) == []


def test_yaml_logical_line_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(opt_remarks, "MAX_LOGICAL_LINE_CHARS", 64)
    text = "--- !Passed\nPass: p\nDebugLoc: { File: '" + "a" * 200 + "\n...\n"
    assert parse_optimization_records(text) == []


def test_remark_limits_and_input_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = "--- !Passed\nPass: p\nName: n\nArgs:\n  - String: hi\n...\n"
    assert len(parse_optimization_records(doc * 50, limit=7)) == 7
    line = "<stdin>:1:1: optimized: Inlining f into g.\n"
    assert len(parse_gcc_opt_info(line * 50, limit=3)) == 3
    monkeypatch.setattr(opt_remarks, "MAX_REMARK_INPUT_CHARS", len(line) * 2)
    assert len(parse_gcc_opt_info(line * 50)) == 2


def test_message_is_clipped() -> None:
    long_msg = "x" * (opt_remarks.MAX_MESSAGE_CHARS * 2)
    (remark,) = parse_gcc_opt_info(f"a.c:1:1: missed: {long_msg}\n")
    assert len(remark.message) == opt_remarks.MAX_MESSAGE_CHARS


def test_yaml_unclosed_flow_mapping_is_linear() -> None:
    import time

    text = "--- !Passed\nPass: p\nDebugLoc: {\n" + ("  a: 1\n" * 4000) + "...\n"
    t0 = time.monotonic()
    assert parse_optimization_records(text) == []
    assert time.monotonic() - t0 < 0.25


def test_whitespace_runs_and_oversized_lines_do_not_backtrack() -> None:
    import time

    spaces = " " * 20000
    t0 = time.monotonic()
    assert opt_remarks.parse_gcc_opt_info(f"a.c:1:1: missed: x{spaces}y\n") == []
    assert opt_remarks.parse_clang_rpass(f"a.c:1:1: remark: x{spaces}y\n") == []
    assert opt_remarks.parse_clang_rpass(f"a.c:1:1: remark: x{spaces}[-Rpass=inline]\n") == []
    assert time.monotonic() - t0 < 0.25

    # Short line with lots of spaces inside MAX_RAW_LINE_CHARS is still fast & parsed.
    t1 = time.monotonic()
    (r,) = opt_remarks.parse_clang_rpass(
        "a.c:1:1: remark: msg" + (" " * 4000) + "[-Rpass-missed=loop-vectorize]\n"
    )
    assert time.monotonic() - t1 < 0.1
    assert (r.kind, r.pass_name, r.message) == ("missed", "loop-vectorize", "msg")

    # Pass name is capped.
    long_pass = "p" * 300
    (rp,) = opt_remarks.parse_clang_rpass(f"a.c:1:1: remark: hi [-Rpass={long_pass}]\n")
    assert len(rp.pass_name) == opt_remarks.MAX_PASS_NAME_CHARS


def test_kind_filter_runs_before_cap() -> None:
    passed_doc = "--- !Passed\nPass: inline\nName: ok\nArgs:\n  - String: inlined\n...\n"
    missed_doc = "--- !Missed\nPass: loop-vectorize\nName: no\nArgs:\n  - String: nope\n...\n"
    text = passed_doc * 6000 + missed_doc
    res = parse_optimization_records(text, mode="missed", limit=5000)
    assert len(res) == 1
    assert (res[0].kind, res[0].pass_name) == ("missed", "loop-vectorize")

    gcc_text = ("a.c:1:1: optimized: Inlining f into g.\n" * 6000) + "a.c:2:1: missed: no vec\n"
    gres = parse_gcc_opt_info(gcc_text, mode="missed", limit=5000)
    assert [(r.kind, r.line) for r in gres] == [("missed", 2)]

    rpass_text = ("a.c:1:1: remark: ok [-Rpass=inline]\n" * 6000) + (
        "a.c:2:1: remark: nope [-Rpass-missed=licm]\n"
    )
    rres = opt_remarks.parse_clang_rpass(rpass_text, mode="missed", limit=5000)
    assert [(r.kind, r.pass_name) for r in rres] == [("missed", "licm")]

    rustc_text = ("note: src/lib.rs:1:1 inline (success): ok\n" * 6000) + (
        "note: src/lib.rs:2:1 loop-vec (missed): no\n"
    )
    rsres = opt_remarks.parse_rustc_remarks(rustc_text, mode="missed", limit=5000)
    assert [(r.kind, r.pass_name) for r in rsres] == [("missed", "loop-vec")]


def test_registry_emits_cap_and_stderr_truncation_notes() -> None:
    from types import SimpleNamespace

    from vice_core.adapters.c_cpp import ClangAdapter
    from vice_core.registry import _collect_remarks
    from vice_core.schema import CompileRequest

    adapter = ClangAdapter()
    passed_docs = "".join(
        f"--- !Passed\nPass: inline\nName: ok\nDebugLoc: {{ File: a.c, Line: {i + 1}, Column: 1 }}\n"
        "Args:\n  - String: inlined\n...\n"
        for i in range(5050)
    )
    missed_doc = "--- !Missed\nPass: lv\nName: no\nArgs:\n  - String: nope\n...\n"
    req_missed = CompileRequest(source_text="int f();", compiler_id="clang", remarks="missed")
    run_res = SimpleNamespace(
        remarks_text=passed_docs + missed_doc,
        stderr="",
        remarks_truncated=False,
        truncated=False,
    )
    remarks, _files, notes = _collect_remarks(adapter, req_missed, run_res, ("<stdin>",))
    assert [(r.kind, r.pass_name) for r in remarks] == [("missed", "lv")]
    assert notes == ()

    req_all = CompileRequest(source_text="int f();", compiler_id="clang", remarks="all")
    remarks_all, _files, notes_all = _collect_remarks(adapter, req_all, run_res, ("<stdin>",))
    assert len(remarks_all) == opt_remarks.MAX_REMARKS
    assert any("capped" in n.message for n in notes_all)

    run_trunc = SimpleNamespace(
        remarks_text="",
        stderr="a.c:1:1: remark: nope [-Rpass-missed=lv]\n",
        remarks_truncated=False,
        truncated=True,
    )
    _r, _f, notes_trunc = _collect_remarks(adapter, req_missed, run_trunc, ("<stdin>",))
    assert any("truncated" in n.message for n in notes_trunc)


def test_strip_rustc_remarks_keeps_real_errors() -> None:
    stderr = (
        "warning: unused variable\n"
        "note: src/lib.rs:3:1 inline (success): inlined\n"
        "  continuation line\n"
        "error[E0425]: cannot find value\n"
    )
    stripped = opt_remarks.strip_rustc_remarks(stderr)
    assert "warning: unused variable" in stripped
    assert "error[E0425]" in stripped
    assert "inline (success)" not in stripped
    assert "continuation line" not in stripped


# ---------------------------------------------------------------------------
# Resolution, filtering & summaries
# ---------------------------------------------------------------------------


def test_resolve_normalizes_primary_aliases_and_appends_headers() -> None:
    raw = [
        RawRemark("passed", "inline", "a", "<stdin>", 1, 2),
        RawRemark("missed", "licm", "b", "build/dir/<stdin>", 2, None),
        RawRemark("missed", "licm", "c", "C:\\Temp\\vice_ab12\\source.cpp", 3, 1),
        RawRemark("analysis", "gvn", "d", "/tmp/vice_x9/source.c", 4, 1),
        RawRemark("passed", "inline", "e", "include/math.h", 5, 1),
        RawRemark("passed", "inline", "f", "include\\math.h", 6, 1),
        RawRemark("analysis", "size-info", "g", "<unknown file>", None, None),
        RawRemark("analysis", "size-info", "h", "src/main.c", 7, 1),
        RawRemark("passed", "inline", "a", "<stdin>", 1, 2),  # exact duplicate
    ]
    remarks, files = resolve_remarks(raw, ["<stdin>"], source_path="proj/src/main.c")
    assert files == ("<stdin>", "include/math.h")
    assert [r.file_id for r in remarks] == [0, 0, 0, 0, 1, 1, None, 0]
    assert remarks[6].line is None
    assert len(remarks) == 8


def test_resolve_windows_drive_case_insensitive() -> None:
    raw = [RawRemark("missed", "lv", "nope", "c:\\work\\Main.cpp", 4, 1)]
    remarks, files = resolve_remarks(raw, ["<stdin>"], source_path="C:\\Work\\main.cpp")
    assert files == ("<stdin>",)
    assert remarks[0].file_id == 0


def test_resolve_uses_known_files_and_empty_tables() -> None:
    raw = [RawRemark("passed", "inline", "x", "/usr/include/h.h", 3, 1)]
    remarks, files = resolve_remarks(raw, ["<stdin>", "/usr/include/h.h"])
    assert files == ("<stdin>", "/usr/include/h.h") and remarks[0].file_id == 1
    remarks, files = resolve_remarks(raw, [], source_path="a.c")
    assert files == ("a.c", "/usr/include/h.h") and remarks[0].file_id == 1
    assert resolve_remarks([], []) == ((), ())


def test_filter_and_summarize() -> None:
    raw = parse_clang_rpass(_read("clang_rpass.stderr.txt"))
    assert filter_remarks(raw, "off") == []
    assert len(filter_remarks(raw, "all")) == len(raw)
    assert {r.kind for r in filter_remarks(raw, "missed")} == {"missed"}
    with pytest.raises(ValueError):
        filter_remarks(raw, "bogus")
    remarks, _ = resolve_remarks(raw, ["<stdin>"])
    assert summarize_remarks(remarks) == {"passed": 3, "missed": 4, "analysis": 57, "total": 64}


# ---------------------------------------------------------------------------
# Schema invariants & JSON round trip
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"kind": "bogus"},
        {"line": 0, "file_id": 0},
        {"column": 0, "file_id": 0, "line": 1},
        {"file_id": -1},
        {"line": 3, "file_id": None},
    ],
)
def test_opt_remark_invariants(kwargs: dict[str, object]) -> None:
    base: dict[str, object] = {"kind": "passed", "pass_name": "p", "message": "m"}
    base.update(kwargs)
    with pytest.raises(ValueError):
        OptRemark(**base)  # type: ignore[arg-type]


def test_compilation_result_rejects_out_of_range_remark_file_id() -> None:
    with pytest.raises(ValueError, match="out-of-range file_id"):
        CompilationResult(
            compiler=CompilerInfo(id="clang", executable="clang"),
            files=("<stdin>",),
            remarks=(OptRemark("missed", "licm", "m", file_id=1, line=1),),
        )


def test_compilation_result_remarks_json_round_trip() -> None:
    raw = parse_optimization_records(_read("clang_loops.opt.yaml"))
    remarks, files = resolve_remarks(raw, ["<stdin>"])
    res = CompilationResult(
        compiler=CompilerInfo(id="clang", executable="clang"),
        files=files,
        lines=(AsmLine(asm_line=1, text="use:", kind="label"),),
        remarks=remarks,
    )
    payload = res.to_dict()
    assert payload["remarks"][0] == {
        "kind": "passed",
        "pass_name": "inline",
        "message": "'sq' inlined into 'use' with (cost=-15030, threshold=337) at callsite use:0:70;",
        "file_id": 0,
        "line": 8,
        "column": 70,
        "function": "use",
    }
    again = CompilationResult.from_json(res.to_json())
    assert again == res
    assert again.remarks == remarks


def test_compilation_result_without_remarks_key_is_backward_compatible() -> None:
    payload = CompilationResult(compiler=CompilerInfo(id="gcc", executable="gcc")).to_dict()
    assert payload["remarks"] == []
    del payload["remarks"]
    assert CompilationResult.from_dict(payload).remarks == ()
    payload["remarks"] = {"not": "a list"}
    with pytest.raises(ValueError):
        CompilationResult.from_dict(payload)
    payload["remarks"] = [{"kind": "nope", "message": "m"}]
    with pytest.raises(ValueError):
        CompilationResult.from_dict(payload)


def test_editor_compile_result_fixture_is_valid_schema_v1() -> None:
    """The headless-editor fixture must stay a valid CompilationResult with remarks."""
    text = (FIXTURES / "compile_result_loops.json").read_text(encoding="utf-8")
    res = CompilationResult.from_json(text)
    assert res.ok
    kinds = {r.kind for r in res.remarks}
    assert kinds == {"missed", "passed", "analysis"}
    missed_lines = sorted({r.line for r in res.remarks if r.kind == "missed" and r.file_id == 0})
    assert missed_lines == [3, 5, 8]
