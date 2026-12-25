"""Unit tests for pure profile parsers: perf script, perf annotate, CSV (#281)."""

from __future__ import annotations

from pathlib import Path

import pytest

from vice_core.parsers.profile import (
    parse_perf_annotate,
    parse_perf_script,
    parse_profile_csv,
    parse_profile_text,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "profile"


def test_parse_perf_script_fixture() -> None:
    raw = (FIXTURES / "perf_script.txt").read_text(encoding="utf-8")
    parsed = parse_perf_script(raw)
    assert parsed.format == "perf_script"
    assert len(parsed.samples) == 5
    assert parsed.total_samples == 1050.0
    assert parsed.samples[1].symbol == "compute"
    assert parsed.samples[1].offset == 0x4
    assert parsed.samples[1].address == 0x401004
    assert parsed.samples[1].samples == 500.0
    assert parsed.samples[3].offset == 0xA
    assert parsed.samples[4].symbol == ""


def test_parse_perf_annotate_fixture() -> None:
    raw = (FIXTURES / "perf_annotate.txt").read_text(encoding="utf-8")
    parsed = parse_perf_annotate(raw)
    assert parsed.format == "perf_annotate"
    assert len(parsed.samples) == 3
    assert parsed.total_samples == 100.0
    assert parsed.samples[0].symbol == "compute"
    assert parsed.samples[1].address == 0x401007
    assert parsed.samples[1].percent == 62.5


def test_parse_profile_csv_and_auto_detect() -> None:
    csv_raw = (FIXTURES / "samples.csv").read_text(encoding="utf-8")
    parsed = parse_profile_text(csv_raw, fmt="auto")
    assert parsed.format == "csv"
    assert parsed.total_samples == 1000.0
    assert parsed.samples[2].file == "/src/app/helper.h"
    assert parsed.samples[2].line == 4
    assert parsed.samples[2].address == 0x401007

    assert (
        parse_profile_text((FIXTURES / "perf_script.txt").read_text(encoding="utf-8")).format
        == "perf_script"
    )
    assert (
        parse_profile_text((FIXTURES / "perf_annotate.txt").read_text(encoding="utf-8")).format
        == "perf_annotate"
    )

    with pytest.raises(ValueError, match="symbol"):
        parse_profile_csv("foo,bar\n1,2\n")


def test_profile_parsers_reject_overflow_inf_nan_and_negative_offsets() -> None:
    import math

    # 5000-digit period in perf script must not raise ValueError or emit inf.
    huge_script = f"401000 compute+0x0 {'9' * 5000}\n401004 compute+0x4 10\n"
    p_script = parse_perf_script(huge_script)
    assert math.isfinite(p_script.total_samples)
    assert len(p_script.samples) == 1 and p_script.total_samples == 10.0

    # 400-digit pct in perf annotate must not emit inf/nan.
    huge_ann = f" {'9' * 400}.0 :   401000: ret\n 25.0 :   401004: nop\n"
    p_ann = parse_perf_annotate(huge_ann)
    assert math.isfinite(p_ann.total_samples)
    assert len(p_ann.samples) == 1 and p_ann.total_samples == 25.0

    # CSV rejects negative offset/address and guards running sum overflow.
    csv_neg = (
        "symbol,offset,samples,address\nfn,-0x4,10,-0x100\nfn,0x8,1e308,0x100\nfn,0xc,1e308,0x104\n"
    )
    p_csv = parse_profile_csv(csv_neg)
    assert math.isfinite(p_csv.total_samples)
    assert p_csv.samples[0].offset is None
    assert p_csv.samples[0].address is None
    assert p_csv.truncated is True
