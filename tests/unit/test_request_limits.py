"""CompileRequest resource-limit clamps (Schema v1 stays backward compatible)."""

from __future__ import annotations

import pytest

from vice_core.schema import (
    MAX_LINES_LIMIT,
    MAX_OUTPUT_BYTES_LIMIT,
    MAX_TIMEOUT_MS,
    CompileRequest,
)


def test_oversized_limits_are_clamped() -> None:
    req = CompileRequest(
        source_text="",
        timeout_ms=10**9,
        max_output_bytes=10**12,
        max_lines=10**9,
    )
    assert req.timeout_ms == MAX_TIMEOUT_MS == 120_000
    assert req.max_output_bytes == MAX_OUTPUT_BYTES_LIMIT == 64 * 1024 * 1024
    assert req.max_lines == MAX_LINES_LIMIT == 1_000_000


def test_limits_within_bounds_are_unchanged() -> None:
    req = CompileRequest(source_text="", timeout_ms=5_000, max_output_bytes=1024, max_lines=10)
    assert (req.timeout_ms, req.max_output_bytes, req.max_lines) == (5_000, 1024, 10)
    exact = CompileRequest(
        source_text="",
        timeout_ms=MAX_TIMEOUT_MS,
        max_output_bytes=MAX_OUTPUT_BYTES_LIMIT,
        max_lines=MAX_LINES_LIMIT,
    )
    assert exact.timeout_ms == MAX_TIMEOUT_MS


def test_clamps_apply_to_wire_requests() -> None:
    req = CompileRequest.from_dict(
        {"source_text": "", "timeout_ms": 999_999_999, "max_lines": 50_000_000}
    )
    assert req.timeout_ms == MAX_TIMEOUT_MS
    assert req.max_lines == MAX_LINES_LIMIT
    assert req.to_dict()["timeout_ms"] == MAX_TIMEOUT_MS


@pytest.mark.parametrize("field", ["timeout_ms", "max_output_bytes", "max_lines"])
def test_non_positive_limits_still_rejected(field: str) -> None:
    with pytest.raises(ValueError):
        CompileRequest(source_text="", **{field: 0})  # type: ignore[arg-type]
