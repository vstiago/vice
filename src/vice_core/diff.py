"""Label-normalized semantic assembly diff engine (stdlib ``difflib`` only).

Normalizes compiler-generated local labels (e.g. Clang ``.LBB0_1`` vs GCC
``.L3`` vs MSVC ``$LN2@foo``) and whitespace so side-by-side comparisons in
``:ViceCompare`` and MCP tools highlight meaningful instruction changes rather
than synthetic label-name noise.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

DiffCue = Literal["added", "removed", "changed"]

# Matches synthetic local labels across GCC, Clang, Mach-O, and MSVC listings.
_LOCAL_LABEL_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_$.@])(?:\.L[A-Za-z0-9_.$]+|\$LN\d+@[A-Za-z0-9_?@]+|LBB\d+_\d+)"
)
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class DiffSummary:
    """Aggregate line counts from a semantic diff."""

    equal: int
    added: int
    removed: int
    changed: int
    left_total: int
    right_total: int

    @property
    def delta_lines(self) -> int:
        return self.right_total - self.left_total

    def to_dict(self) -> dict[str, int]:
        return {
            "equal": self.equal,
            "added": self.added,
            "removed": self.removed,
            "changed": self.changed,
            "left_total": self.left_total,
            "right_total": self.right_total,
            "delta_lines": self.delta_lines,
        }


@dataclass(frozen=True)
class SemanticDiffResult:
    """Per-pane 1-based line cues and summary statistics."""

    left_cues: dict[int, DiffCue]
    right_cues: dict[int, DiffCue]
    summary: DiffSummary

    def to_dict(self) -> dict[str, Any]:
        return {
            "left_cues": {str(k): v for k, v in self.left_cues.items()},
            "right_cues": {str(k): v for k, v in self.right_cues.items()},
            "summary": self.summary.to_dict(),
        }


def normalize_asm_lines(lines: Sequence[str]) -> list[str]:
    """Canonicalize local compiler labels and whitespace in order of first appearance."""
    label_map: dict[str, str] = {}
    out: list[str] = []

    def _canon_label(match: re.Match[str]) -> str:
        raw = match.group(0)
        mapped = label_map.get(raw)
        if mapped is None:
            mapped = f"@L{len(label_map)}"
            label_map[raw] = mapped
        return mapped

    for line in lines:
        replaced = _LOCAL_LABEL_TOKEN_RE.sub(_canon_label, line)
        collapsed = _WS_RE.sub(" ", replaced.strip())
        out.append(collapsed)
    return out


def semantic_diff(
    left_lines: Sequence[str],
    right_lines: Sequence[str],
) -> SemanticDiffResult:
    """Compute label-normalized semantic diff cues between two assembly outputs."""
    norm_left = normalize_asm_lines(left_lines)
    norm_right = normalize_asm_lines(right_lines)

    matcher = difflib.SequenceMatcher(None, norm_left, norm_right, autojunk=False)
    left_cues: dict[int, DiffCue] = {}
    right_cues: dict[int, DiffCue] = {}
    equal = 0
    added = 0
    removed = 0
    changed = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            equal += i2 - i1
        elif tag == "delete":
            for ln in range(i1 + 1, i2 + 1):
                left_cues[ln] = "removed"
                removed += 1
        elif tag == "insert":
            for ln in range(j1 + 1, j2 + 1):
                right_cues[ln] = "added"
                added += 1
        elif tag == "replace":
            for ln in range(i1 + 1, i2 + 1):
                left_cues[ln] = "changed"
            for ln in range(j1 + 1, j2 + 1):
                right_cues[ln] = "changed"
            changed += max(i2 - i1, j2 - j1)

    return SemanticDiffResult(
        left_cues=left_cues,
        right_cues=right_cues,
        summary=DiffSummary(
            equal=equal,
            added=added,
            removed=removed,
            changed=changed,
            left_total=len(left_lines),
            right_total=len(right_lines),
        ),
    )
