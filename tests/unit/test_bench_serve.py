"""Unit tests for scripts/bench_serve.py (#272)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "bench_serve.py"


def _load_bench_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_serve", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bench_serve"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_percentile_ms() -> None:
    mod = _load_bench_module()
    assert mod.percentile_ms([1.0, 2.0, 3.0, 4.0, 100.0], 50.0) == 3.0
    assert mod.percentile_ms([1.0, 2.0, 3.0, 4.0, 100.0], 95.0) == 100.0
    with pytest.raises(ValueError, match="empty"):
        mod.percentile_ms([], 50.0)


def test_run_benchmarks_and_cli_formats(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load_bench_module()
    out_json = tmp_path / "report.json"
    rc = mod.main(
        [
            "--iterations",
            "2",
            "--cold-iterations",
            "1",
            "--format",
            "json",
            "--output",
            str(out_json),
        ]
    )
    assert rc == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert set(payload["meta"]) >= {"os", "arch", "python_version", "iterations", "cold_iterations"}

    expected_benches = {
        "cold_start",
        "health",
        "compile_python",
        "diff",
        "cfg_layout",
        "mca_heatmap",
        "source_cost",
        "parse_only",
    }
    assert set(payload["benchmarks"]) == expected_benches
    for name, stats in payload["benchmarks"].items():
        assert stats["min_ms"] <= stats["p50_ms"] <= stats["p95_ms"] <= stats["max_ms"], name
        assert stats["iterations"] >= 1, name

    # Verify zero local/home paths leaked into metadata.
    raw = out_json.read_text(encoding="utf-8")
    assert str(REPO_ROOT) not in raw
    assert "/home/" not in raw

    # Verify text and markdown formatters.
    txt = mod.format_report_text(payload)
    assert "cold_start" in txt and "p95 (ms)" in txt
    md = mod.format_report_markdown(payload)
    assert "| `compile_python` |" in md and "| Benchmark |" in md

    assert mod.main(["--iterations", "0"]) == 2
    assert "iterations must be >= 1" in capsys.readouterr().err


def test_check_against_baseline_and_cli_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_bench_module()
    base = {
        "schema_version": 1,
        "benchmarks": {
            "health": {"p50_ms": 1.0, "p95_ms": 2.0},
            "diff": {"p50_ms": 10.0, "p95_ms": 12.0},
        },
    }
    good = {
        "benchmarks": {
            "health": {"p50_ms": 12.0, "p95_ms": 14.0},
            "diff": {"p50_ms": 14.0, "p95_ms": 17.0},
        }
    }
    ok, lines = mod.check_against_baseline(
        good, base, metric="p50", tolerance_pct=50.0, min_floor_ms=15.0
    )
    assert ok is True
    assert any("OK" in line for line in lines)

    bad = {
        "benchmarks": {
            "health": {"p50_ms": 1.2, "p95_ms": 2.0},
            "diff": {"p50_ms": 25.0, "p95_ms": 30.0},
        }
    }
    ok, lines = mod.check_against_baseline(
        bad, base, metric="p50", tolerance_pct=50.0, min_floor_ms=5.0
    )
    assert ok is False
    assert any("REGRESSION" in line and "diff" in line for line in lines)

    missing = {"benchmarks": {"health": {"p50_ms": 1.0, "p95_ms": 1.0}}}
    ok, lines = mod.check_against_baseline(missing, base)
    assert ok is False
    assert any("missing" in line and "diff" in line for line in lines)

    # CLI exit code 2 for missing/invalid baseline.
    assert mod.main(["--check", str(tmp_path / "does_not_exist.json")]) == 2
    assert "Failed to read baseline" in capsys.readouterr().err

    bad_json = tmp_path / "bad.json"
    bad_json.write_text('{"oops": true}', encoding="utf-8")
    assert mod.main(["--check", str(bad_json)]) == 2
    assert "Invalid baseline schema" in capsys.readouterr().err

    # CLI exit code 1 against impossibly tight synthetic baseline.
    tight = tmp_path / "tight.json"
    tight.write_text(
        json.dumps({"schema_version": 1, "benchmarks": {"cold_start": {"p50_ms": 0.001}}}),
        encoding="utf-8",
    )
    rc = mod.main(
        [
            "--iterations",
            "1",
            "--cold-iterations",
            "1",
            "--check",
            str(tight),
            "--tolerance",
            "0",
            "--min-floor-ms",
            "0",
        ]
    )
    assert rc == 1
    assert "REGRESSION" in capsys.readouterr().err

    # CLI exit code 0 against generous baseline.
    loose = tmp_path / "loose.json"
    loose.write_text(
        json.dumps({"schema_version": 1, "benchmarks": {"health": {"p50_ms": 500.0}}}),
        encoding="utf-8",
    )
    rc = mod.main(["--iterations", "1", "--cold-iterations", "1", "--check", str(loose)])
    assert rc == 0
    assert "OK" in capsys.readouterr().out
