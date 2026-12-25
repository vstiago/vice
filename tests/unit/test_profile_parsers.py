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
