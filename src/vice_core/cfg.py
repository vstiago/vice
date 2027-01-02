"""Pure Control-Flow Graph (CFG) jump-arrow layout engine for assembly panes.

Detects intra-function local labels and branch/jump instructions across x86-64,
ARM64, PTX, and RISC-V, assigns non-overlapping visual gutter lanes using greedy
interval coloring (innermost lanes for shortest jumps), and renders fixed-width
Unicode box-drawing gutter strings.

Zero runtime dependencies (Python stdlib only).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

JumpKind = Literal["unconditional", "conditional", "backward"]

# Local basic-block labels across ELF GAS, Mach-O, COFF/MSVC, PTX, SASS, and ARM32.
LOCAL_LABEL_RE = re.compile(
    r"^\s*(?P<label>(?:\.L|LBB|Ltmp|\$L|\$LN|\$BB)[A-Za-z0-9_$.-]+):\s*(?:[#/;@].*)?$"
)
# Top-level function boundary label (starts at col 0, ends with `:`, not a local label).
FUNC_LABEL_RE = re.compile(r"^[^ \t.#;$@][^:]*:\s*(?:[#/;@].*)?$")

# Unconditional branch mnemonics (lowercase) across x86-64, ARM64, PTX, RISC-V.
_UNCOND_BRANCHES: frozenset[str] = frozenset({"jmp", "jmpq", "b", "bra", "bra.uni", "j"})

# Conditional branch mnemonics across x86-64, ARM64, RISC-V.
_COND_BRANCHES: frozenset[str] = frozenset(
    {
        # x86-64
        "je",
        "jne",
        "jz",
        "jnz",
        "jg",
        "jge",
        "jl",
        "jle",
        "ja",
        "jae",
        "jb",
        "jbe",
        "js",
        "jns",
        "jo",
        "jno",
        "jp",
        "jnp",
        "jpe",
        "jpo",
        "jcxz",
        "jecxz",
        "jrcxz",
        "loop",
        "loope",
        "loopne",
        # ARM64
        "cbz",
        "cbnz",
        "tbz",
        "tbnz",
        # RISC-V
        "beq",
        "bne",
        "blt",
        "bge",
        "bltu",
        "bgeu",
        "beqz",
        "bnez",
        "blez",
        "bgez",
        "bltz",
        "bgtz",
        "bgt",
        "ble",
        "bgtu",
        "bleu",
    }
)

# Leading PTX/SASS predicate guard: `@%p1`, `@!%p2`, `@P0`
PRED_GUARD_RE = re.compile(r"^\s*(?P<pred>@!?[%\w]+)\s+(?P<rest>.+)$")
# Local label reference inside an operand list.
LABEL_REF_RE = re.compile(r"(?:\.L|LBB|Ltmp|\$L|\$LN|\$BB)[A-Za-z0-9_$.-]+")


@dataclass(frozen=True)
class JumpEdge:
    """Single intra-function control-flow jump from ``src_line`` to ``dst_line`` (1-based)."""

    src_line: int
    dst_line: int
    label: str
    kind: JumpKind
    lane: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "src_line": self.src_line,
            "dst_line": self.dst_line,
            "label": self.label,
            "kind": self.kind,
            "lane": self.lane,
        }


@dataclass(frozen=True)
class CfgLayout:
    """Computed jump edges and fixed-width Unicode gutter strings per 1-based line."""

    edges: tuple[JumpEdge, ...]
    lanes: int
    gutter: dict[int, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "lanes": self.lanes,
            "edges": [e.to_dict() for e in self.edges],
            "gutter": {str(k): v for k, v in self.gutter.items()},
        }


def _classify_branch(line: str) -> tuple[bool, bool, str] | None:
    """Return ``(is_branch, is_conditional, target_label)`` if ``line`` jumps to a local label."""
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", ";", "//")) or stripped.endswith(":"):
        return None

    has_pred = False
    pred_m = PRED_GUARD_RE.match(stripped)
    if pred_m is not None:
        has_pred = True
        stripped = pred_m.group("rest").strip()

    parts = stripped.split(None, 1)
    if len(parts) < 2:
        return None
    mnem = parts[0].lower().rstrip(";")
    operands = parts[1].split("#", 1)[0].split(";", 1)[0].split("//", 1)[0]

    is_uncond = mnem in _UNCOND_BRANCHES
    is_cond = mnem in _COND_BRANCHES or mnem.startswith("b.")
    if not (is_uncond or is_cond):
        return None

    # Take the last local label token in the operands (handles RISC-V `bne a0, a1, .LBB0_2`).
    matches = LABEL_REF_RE.findall(operands)
    if not matches:
        return None
    return True, (is_cond or has_pred), matches[-1]


def _extract_raw_edges(lines: Sequence[str]) -> list[tuple[int, int, str, JumpKind]]:
    """Extract ``(src_line, dst_line, label, kind)`` within each function block."""
    # Split into function scopes so identically-named local labels don't cross functions.
    scopes: list[tuple[int, int]] = []
    cur_start = 0
    for idx, line in enumerate(lines):
        if idx > cur_start and FUNC_LABEL_RE.match(line):
            scopes.append((cur_start, idx))
            cur_start = idx
    if lines:
        scopes.append((cur_start, len(lines)))

    raw_edges: list[tuple[int, int, str, JumpKind]] = []
    for start, end in scopes:
        label_lines: dict[str, int] = {}
        for idx in range(start, end):
            m = LOCAL_LABEL_RE.match(lines[idx])
            if m is not None:
                label_lines[m.group("label")] = idx + 1  # 1-based

        if not label_lines:
            continue

        for idx in range(start, end):
            branch = _classify_branch(lines[idx])
            if branch is None:
                continue
            _, is_cond, target = branch
            dst = label_lines.get(target)
            if dst is None:
                continue
            src = idx + 1
            if dst == src:
                continue
            kind: JumpKind = (
                "backward" if dst < src else ("conditional" if is_cond else "unconditional")
            )
            raw_edges.append((src, dst, target, kind))

    return raw_edges


def compute_cfg_layout(
    lines: Sequence[str],
    *,
    max_lanes: int = 5,
) -> CfgLayout:
    """Compute non-overlapping CFG jump-arrow lanes and Unicode gutter strings."""
    raw_edges = _extract_raw_edges(lines)
    if not raw_edges or max_lanes <= 0:
        return CfgLayout(edges=(), lanes=0, gutter={})

    # Sort by span length ascending so short local jumps occupy the innermost lane (lane 0).
    sorted_raw = sorted(raw_edges, key=lambda e: (abs(e[1] - e[0]), min(e[0], e[1])))

    # Greedy interval coloring per lane: track occupied [lo, hi] intervals in each lane.
    lane_intervals: list[list[tuple[int, int]]] = []
    assigned: list[JumpEdge] = []

    for src, dst, label, kind in sorted_raw:
        lo, hi = (src, dst) if src < dst else (dst, src)
        chosen_lane: int | None = None
        for lane_idx, intervals in enumerate(lane_intervals):
            if all(hi < a or lo > b for a, b in intervals):
                chosen_lane = lane_idx
                intervals.append((lo, hi))
                break
        if chosen_lane is None:
            if len(lane_intervals) >= max_lanes:
                continue
            chosen_lane = len(lane_intervals)
            lane_intervals.append([(lo, hi)])
        assigned.append(
            JumpEdge(src_line=src, dst_line=dst, label=label, kind=kind, lane=chosen_lane)
        )

    num_lanes = len(lane_intervals)
    if num_lanes == 0:
        return CfgLayout(edges=(), lanes=0, gutter={})

    # Render grid: lane 0 is rightmost (closest to code), lane num_lanes-1 is leftmost.
    # Each lane occupies 1 cell + 1 final arrow cell on the right (`►` or ` `).
    active_lines: set[int] = set()
    for e in assigned:
        lo, hi = (e.src_line, e.dst_line) if e.src_line < e.dst_line else (e.dst_line, e.src_line)
        active_lines.update(range(lo, hi + 1))

    gutter: dict[int, str] = {}
    for lnum in sorted(active_lines):
        cells = [" "] * num_lanes
        arrow = " "
        # Paint vertical bars first, then corners/horizontal connectors so endpoints win.
        for e in assigned:
            col = num_lanes - 1 - e.lane
            lo, hi = (
                (e.src_line, e.dst_line) if e.src_line < e.dst_line else (e.dst_line, e.src_line)
            )
            if lo < lnum < hi:
                cells[col] = "│"

        for e in assigned:
            col = num_lanes - 1 - e.lane
            lo, hi = (
                (e.src_line, e.dst_line) if e.src_line < e.dst_line else (e.dst_line, e.src_line)
            )
            if lnum == lo:
                cells[col] = "┌"
                for c in range(col + 1, num_lanes):
                    if cells[c] == " ":
                        cells[c] = "─"
                if lnum == e.dst_line:
                    arrow = "►"
                elif arrow == " ":
                    arrow = "─"
            elif lnum == hi:
                cells[col] = "└"
                for c in range(col + 1, num_lanes):
                    if cells[c] == " ":
                        cells[c] = "─"
                if lnum == e.dst_line:
                    arrow = "►"
                elif arrow == " ":
                    arrow = "─"

        gutter[lnum] = "".join(cells) + arrow + " "

    assigned.sort(key=lambda e: (e.src_line, e.dst_line))
    return CfgLayout(edges=tuple(assigned), lanes=num_lanes, gutter=gutter)
