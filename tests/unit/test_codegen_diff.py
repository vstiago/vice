"""Unit and live CLI tests for CI codegen regression guard (`vice diff`)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from vice_core.cli import main as cli_main
from vice_core.codegen_diff import (
    compare_code_versions,
    extract_mca_metrics,
    format_markdown_report,
    format_text_report,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
MCA_FIXTURE = FIXTURES / "llvm_mca" / "math_cpp_O2.mca.txt"


def _has_clang() -> bool:
    return bool(shutil.which("clang") or Path(r"C:\Program Files\LLVM\bin\clang.exe").is_file())


def _has_llvm_mca() -> bool:
    return bool(
        shutil.which("llvm-mca") or Path(r"C:\Program Files\LLVM\bin\llvm-mca.exe").is_file()
    )


def test_extract_mca_metrics_from_golden_fixture() -> None:
    lines = MCA_FIXTURE.read_text(encoding="utf-8").splitlines()
    mca = extract_mca_metrics(lines)
    assert mca.iterations == 100
    assert mca.total_cycles == 103
    assert mca.total_uops == 400
    assert mca.uops_per_cycle == pytest.approx(3.88)
    assert mca.ipc == pytest.approx(2.91)
    assert mca.block_rthroughput == pytest.approx(1.0)


def test_vice_diff_cli_zero_dep_python_and_regression_exit_code(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    base_py = tmp_path / "base.py"
    better_py = tmp_path / "better.py"
    worse_py = tmp_path / "worse.py"

    base_py.write_text("def f(x):\n    y = x + 1\n    return y * 2\n", encoding="utf-8")
    better_py.write_text("def f(x):\n    return (x + 1) * 2\n", encoding="utf-8")
    worse_py.write_text(
        "def f(x):\n"
        "    a = x + 1\n"
        "    b = a + 2\n"
        "    c = b + 3\n"
        "    if c > 0:\n"
        "        return c * 2\n"
        "    return 0\n",
        encoding="utf-8",
    )

    # 1. Markdown report on improvement -> passes regression guard (exit 0)
    rc_ok = cli_main(
        [
            "diff",
            str(base_py),
            str(better_py),
            "--fail-on-regression",
            "0",
            "--format",
            "markdown",
        ]
    )
    assert rc_ok == 0
    md = capsys.readouterr().out
    assert "### vice Codegen Diff" in md
    assert "(PASS)" in md
    assert "| Instructions |" in md

    # 2. JSON report on regression -> triggers --fail-on-regression (exit 1)
    rc_reg = cli_main(
        [
            "diff",
            str(base_py),
            str(worse_py),
            "--fail-on-regression",
            "5",
            "--format",
            "json",
        ]
    )
    assert rc_reg == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["regressed"] is True
    assert payload["deltas"]["instructions"] > 0
    assert payload["deltas"]["branches"] >= 1
    assert len(payload["regression_reasons"]) >= 1

    # 3. Missing file -> exit 2
    rc_missing = cli_main(["diff", str(tmp_path / "nope.py"), str(base_py)])
    assert rc_missing == 2


@pytest.mark.skipif(not _has_clang(), reason="clang not installed")
def test_compare_code_versions_live_clang_and_optional_mca() -> None:
    branchy = "int clamp_pos(int x) { if (x < 0) return 0; return x * x + x; }\n"
    simpler = "int clamp_pos(int x) { return x > 0 ? x : 0; }\n"

    res = compare_code_versions(
        left_code=branchy,
        right_code=simpler,
        left_label="before.cpp",
        right_label="after.cpp",
        compiler_id="clang",
        extra_args=["-O2"],
        filetype="cpp",
        include_mca=_has_llvm_mca(),
        fail_on_regression_pct=0.0,
    )
    assert res.ok is True
    assert res.left_metrics is not None and res.right_metrics is not None
    assert res.left_metrics.instruction_count >= 2
    assert res.right_metrics.instruction_count >= 2
    assert "before.cpp" in format_text_report(res)
    assert "before.cpp" in format_markdown_report(res)
    if _has_llvm_mca():
        assert res.left_metrics.mca is not None
        assert res.right_metrics.mca is not None
        assert res.left_metrics.mca.block_rthroughput is not None
