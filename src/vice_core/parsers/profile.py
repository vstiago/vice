"""Pure profile sample parsers for ``perf script``, ``perf annotate``, and generic CSV (#281).

Supports:
- ``perf script -F ip,sym,symoff,period`` (and standard multi-field lines)
- ``perf annotate --stdio`` (symbol headers + percentage-annotated disassembly lines)
- Generic CSV ``symbol,offset,samples[,file,line,address]`` for Windows WPA / macOS Instruments

All parsers are pure, stdlib-only, and free of ReDoS backtracking.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass
from typing import Any, Literal

ProfileFormat = Literal["auto", "perf_script", "perf_annotate", "csv"]

# `perf script -F ip,sym,symoff,period`:
#   `       401020 compute+0x14 (1200)` or `  401020 compute+0x14 1200`
_SCRIPT_COMPACT_RE = re.compile(
    r"^\s*(?:0x)?(?P<ip>[0-9a-fA-F]+)\s+(?P<sym>[^\s+(]+?)(?:\+0x(?P<off>[0-9a-fA-F]+))?"
    r"(?:\s+\(?(?P<period>\d+)\)?)?(?:\s+\([^)]*\))?\s*$"
)
# `perf script -F period,ip,sym,symoff`:
#   `   1200 401020 compute+0x14`
_SCRIPT_PERIOD_FIRST_RE = re.compile(
    r"^\s*(?P<period>\d+)\s+(?:0x)?(?P<ip>[0-9a-fA-F]+)\s+"
    r"(?P<sym>[^\s+(]+?)(?:\+0x(?P<off>[0-9a-fA-F]+))?(?:\s+\([^)]*\))?\s*$"
)
# Standard `perf script` header line:
#   `app 1234 10.001234:   1500 cycles:   401020 compute+0x14 (/src/app/a.out)`
_SCRIPT_HEADER_RE = re.compile(
    r"^.+?:\s+(?P<period>\d+)\s+[A-Za-z0-9_.:/-]+:\s+"
    r"(?:0x)?(?P<ip>[0-9a-fA-F]+)\s+(?P<sym>[^\s+(]+?)(?:\+0x(?P<off>[0-9a-fA-F]+))?"
    r"(?:\s+\([^)]*\))?\s*$"
)

# `perf annotate --stdio` headers & rows:
_ANNOTATE_HDR_RE = re.compile(r"^\s*Percent\s+\|\s+Source code\b")
_ANNOTATE_FN_HDR_RE = re.compile(r"^\s*:?\s*(?:0x)?[0-9a-fA-F]+\s+<(?P<sym>[^>]+)>:\s*$")
_ANNOTATE_ROW_RE = re.compile(
    r"^\s*(?P<pct>\d+(?:\.\d+)?)\s*:\s*(?:0x)?(?P<addr>[0-9a-fA-F]+):\s+(?P<rest>.*)$"
)
_MAX_INT_DIGITS = 32


@dataclass(frozen=True)
class ProfileSample:
    """Single aggregated or raw profiler sample."""

    symbol: str
    offset: int | None = None
    address: int | None = None
    samples: float = 1.0
    file: str | None = None
    line: int | None = None
    percent: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "offset": self.offset,
            "address": f"0x{self.address:x}" if self.address is not None else None,
            "samples": self.samples,
            "file": self.file,
            "line": self.line,
            "percent": self.percent,
        }


@dataclass(frozen=True)
class ParsedProfile:
    """Normalized profiler dataset returned by all profile parsers."""

    format: str
    samples: tuple[ProfileSample, ...] = ()
    total_samples: float = 0.0
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "total_samples": self.total_samples,
            "sample_count": len(self.samples),
            "truncated": self.truncated,
            "samples": [s.to_dict() for s in self.samples],
        }


def _parse_int_maybe_hex(raw: str) -> int | None:
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > _MAX_INT_DIGITS:
        return None
    try:
        if cleaned.lower().startswith("0x") or cleaned.lower().startswith("-0x"):
            return int(cleaned, 16)
        return int(cleaned, 10)
    except (ValueError, OverflowError):
        return None


def _safe_nonneg_int_maybe_hex(raw: str) -> int | None:
    val = _parse_int_maybe_hex(raw)
    if val is None or val < 0:
        return None
    return val


def _safe_positive_float(raw: str) -> float | None:
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 64:
        return None
    try:
        val = float(cleaned)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(val) or val <= 0.0:
        return None
    return val


def parse_perf_script(raw_text: str, *, max_samples: int = 100_000) -> ParsedProfile:
    """Parse ``perf script -F ip,sym,symoff,period`` (and standard multi-field) output."""
    samples: list[ProfileSample] = []
    total = 0.0
    truncated = False

    for line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        m = _SCRIPT_HEADER_RE.match(stripped)
        if m is None:
            m = _SCRIPT_PERIOD_FIRST_RE.match(stripped)
        if m is None:
            m = _SCRIPT_COMPACT_RE.match(stripped)
        if m is None:
            continue

        sym = m.group("sym")
        if sym == "[unknown]":
            sym = ""
        ip_s = m.group("ip")
        if len(ip_s) > _MAX_INT_DIGITS:
            continue
        ip = int(ip_s, 16)
        off_s = m.group("off")
        if off_s and len(off_s) > _MAX_INT_DIGITS:
            continue
        offset = int(off_s, 16) if off_s else None
        per_s = m.group("period")
        if per_s:
            if len(per_s) > _MAX_INT_DIGITS:
                continue
            try:
                weight = float(int(per_s))
            except (ValueError, OverflowError):
                continue
        else:
            weight = 1.0
        if not math.isfinite(weight) or weight <= 0.0:
            continue
        next_total = total + weight
        if not math.isfinite(next_total):
            truncated = True
            break

        if len(samples) >= max_samples:
            truncated = True
            break
        samples.append(ProfileSample(symbol=sym, offset=offset, address=ip, samples=weight))
        total = next_total

    return ParsedProfile(
        format="perf_script",
        samples=tuple(samples),
        total_samples=total,
        truncated=truncated,
    )


def parse_perf_annotate(raw_text: str, *, max_samples: int = 100_000) -> ParsedProfile:
    """Parse ``perf annotate --stdio`` percentage-annotated disassembly output."""
    samples: list[ProfileSample] = []
    total = 0.0
    cur_sym = ""
    truncated = False

    for line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if not stripped or _ANNOTATE_HDR_RE.match(line) or stripped.startswith("-"):
            continue
        if stripped.startswith("Disassembly of section ") or stripped.startswith("Sorted summary"):
            continue

        fn_m = _ANNOTATE_FN_HDR_RE.match(line)
        if fn_m:
            cur_sym = fn_m.group("sym").strip()
            continue

        # Simple `compute:` symbol label header.
        if stripped.endswith(":") and not stripped[0].isdigit() and " " not in stripped[:-1]:
            cur_sym = stripped[:-1].strip()
            continue

        row_m = _ANNOTATE_ROW_RE.match(line)
        if row_m is None:
            continue
        pct = _safe_positive_float(row_m.group("pct"))
        if pct is None:
            continue
        addr_s = row_m.group("addr")
        if len(addr_s) > _MAX_INT_DIGITS:
            continue
        addr = int(addr_s, 16)
        next_total = total + pct
        if not math.isfinite(next_total):
            truncated = True
            break
        if len(samples) >= max_samples:
            truncated = True
            break
        samples.append(
            ProfileSample(
                symbol=cur_sym,
                offset=None,
                address=addr,
                samples=pct,
                percent=pct,
            )
        )
        total = next_total

    return ParsedProfile(
        format="perf_annotate",
        samples=tuple(samples),
        total_samples=round(total, 4),
        truncated=truncated,
    )


def parse_profile_csv(raw_text: str, *, max_samples: int = 100_000) -> ParsedProfile:
    """Parse generic profiler CSV: ``symbol,offset,samples[,file,line,address]``."""
    cleaned_lines = [
        ln
        for ln in raw_text.replace("\r\n", "\n").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    if not cleaned_lines:
        return ParsedProfile(format="csv")

    reader = csv.DictReader(io.StringIO("\n".join(cleaned_lines)))
    if reader.fieldnames is None:
        return ParsedProfile(format="csv")
    norm_fields = [f.strip().lower() for f in reader.fieldnames]
    reader.fieldnames = norm_fields
    if "symbol" not in norm_fields or "samples" not in norm_fields:
        raise ValueError("Profile CSV requires 'symbol' and 'samples' header columns")

    samples: list[ProfileSample] = []
    total = 0.0
    truncated = False
    for row in reader:
        sym = (row.get("symbol") or "").strip()
        weight = _safe_positive_float(row.get("samples") or "")
        if weight is None:
            continue
        next_total = total + weight
        if not math.isfinite(next_total):
            truncated = True
            break

        off = _safe_nonneg_int_maybe_hex(row.get("offset") or "")
        addr = _safe_nonneg_int_maybe_hex(row.get("address") or "")
        fpath = (row.get("file") or "").strip() or None
        line_no = _safe_nonneg_int_maybe_hex(row.get("line") or "")
        if line_no == 0:
            line_no = None

        if len(samples) >= max_samples:
            truncated = True
            break
        samples.append(
            ProfileSample(
                symbol=sym,
                offset=off,
                address=addr,
                samples=weight,
                file=fpath,
                line=line_no,
            )
        )
        total = next_total

    return ParsedProfile(
        format="csv",
        samples=tuple(samples),
        total_samples=total,
        truncated=truncated,
    )


def parse_profile_text(
    raw_text: str,
    *,
    fmt: ProfileFormat = "auto",
    max_samples: int = 100_000,
) -> ParsedProfile:
    """Auto-detect and parse ``perf script``, ``perf annotate``, or generic CSV text."""
    if fmt == "perf_script":
        return parse_perf_script(raw_text, max_samples=max_samples)
    if fmt == "perf_annotate":
        return parse_perf_annotate(raw_text, max_samples=max_samples)
    if fmt == "csv":
        return parse_profile_csv(raw_text, max_samples=max_samples)
    if fmt != "auto":
        raise ValueError(f"Unsupported profile format: {fmt!r}")

    for line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lower = stripped.lower()
        if "symbol" in lower and "samples" in lower and "," in stripped:
            return parse_profile_csv(raw_text, max_samples=max_samples)
        if _ANNOTATE_HDR_RE.match(line) or _ANNOTATE_ROW_RE.match(line):
            return parse_perf_annotate(raw_text, max_samples=max_samples)
        break
    if any(_ANNOTATE_ROW_RE.match(ln) for ln in raw_text.splitlines()[:40]):
        return parse_perf_annotate(raw_text, max_samples=max_samples)
    return parse_perf_script(raw_text, max_samples=max_samples)
