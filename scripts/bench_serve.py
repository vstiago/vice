#!/usr/bin/env python3
"""Stdlib-only latency benchmark harness for ``vice serve`` (#272).

Drives ``vice serve`` over binary NDJSON JSON-RPC 2.0 stdio using deterministic
offline fixtures under ``tests/fixtures/`` (no external compiler binaries needed).
Works on Linux, macOS, and Windows with Python 3.11+ stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import platform
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"

SCHEMA_VERSION = 1


def _ensure_src_on_path() -> None:
    src_str = str(SRC_DIR)
    if src_str not in sys.path:
        sys.path.insert(0, src_str)


def _creation_flags() -> int:
    if sys.platform == "win32":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def percentile_ms(samples: list[float], pct: float) -> float:
    """Nearest-rank percentile over non-empty millisecond samples."""
    if not samples:
        raise ValueError("samples must not be empty")
    ordered = sorted(samples)
    rank = max(1, math.ceil((pct / 100.0) * len(ordered)))
    return round(ordered[min(rank, len(ordered)) - 1], 3)


@dataclass(frozen=True)
class BenchMetric:
    name: str
    iterations: int
    p50_ms: float
    p95_ms: float
    min_ms: float
    max_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "iterations": self.iterations,
            "p50_ms": self.p50_ms,
            "p95_ms": self.p95_ms,
            "min_ms": self.min_ms,
            "max_ms": self.max_ms,
        }


def _summarize(name: str, samples: list[float]) -> BenchMetric:
    return BenchMetric(
        name=name,
        iterations=len(samples),
        p50_ms=percentile_ms(samples, 50.0),
        p95_ms=percentile_ms(samples, 95.0),
        min_ms=round(min(samples), 3),
        max_ms=round(max(samples), 3),
    )


def _build_env() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    src_str = str(SRC_DIR)
    env["PYTHONPATH"] = f"{src_str}{os.pathsep}{existing}" if existing else src_str
    return env


def _spawn_serve() -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-m", "vice_core.cli", "serve"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_build_env(),
        cwd=str(REPO_ROOT),
        creationflags=_creation_flags(),
    )


def _rpc_call(
    proc: subprocess.Popen[bytes], req_id: int, method: str, params: dict[str, Any]
) -> dict[str, Any]:
    if proc.stdin is None or proc.stdout is None:
        raise RuntimeError("vice serve subprocess missing stdin/stdout pipes")
    payload = (
        json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode(
            "utf-8"
        )
        + b"\n"
    )
    proc.stdin.write(payload)
    proc.stdin.flush()
    while True:
        raw = proc.stdout.readline()
        if not raw:
            stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
            raise RuntimeError(f"vice serve exited unexpectedly during {method}: {stderr}")
        msg = json.loads(raw.decode("utf-8"))
        if isinstance(msg, dict) and msg.get("id") == req_id:
            if "error" in msg:
                raise RuntimeError(f"RPC error in {method}: {msg['error']}")
            return msg


def _shutdown_serve(proc: subprocess.Popen[bytes]) -> None:
    try:
        if proc.poll() is None and proc.stdin is not None:
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                _rpc_call(proc, 999_999, "shutdown", {})
            with contextlib.suppress(OSError):
                proc.stdin.close()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()


def _load_fixtures() -> dict[str, Any]:
    gas_text = (FIXTURES_DIR / "linux_elf_x86_64" / "math_cpp_dwarf5_O2.s").read_text(
        encoding="utf-8"
    )
    gas_lines = gas_text.splitlines()
    gas_lines_tweaked = list(gas_lines)
    if len(gas_lines_tweaked) > 5:
        gas_lines_tweaked.insert(len(gas_lines_tweaked) // 2, "\tnop")

    py_text = (FIXTURES_DIR / "python" / "math_py.py").read_text(encoding="utf-8")
    mca_text = (FIXTURES_DIR / "llvm_mca" / "math_cpp_O2.mca.txt").read_text(encoding="utf-8")
    yaml_text = (FIXTURES_DIR / "remarks" / "clang_loops.opt.yaml").read_text(encoding="utf-8")
    compile_fixture = json.loads(
        (FIXTURES_DIR / "remarks" / "compile_result_loops.json").read_text(encoding="utf-8")
    )
    return {
        "gas_text": gas_text,
        "gas_lines": gas_lines,
        "gas_lines_tweaked": gas_lines_tweaked,
        "py_text": py_text,
        "mca_text": mca_text,
        "yaml_text": yaml_text,
        "compile_lines": compile_fixture.get("lines", []),
        "compile_files": compile_fixture.get("files", []),
    }


def _time_loop(iterations: int, fn: Callable[[int], None]) -> list[float]:
    samples: list[float] = []
    for i in range(iterations):
        t0 = time.perf_counter()
        fn(i)
        samples.append((time.perf_counter() - t0) * 1000.0)
    return samples


def run_benchmarks(*, iterations: int = 20, cold_iterations: int = 3) -> dict[str, Any]:
    """Run all offline latency benchmarks and return a JSON-serializable report."""
    if iterations < 1:
        raise ValueError("iterations must be >= 1")
    if cold_iterations < 1:
        raise ValueError("cold_iterations must be >= 1")

    _ensure_src_on_path()
    from vice_core.parsers.gas import parse_gas_assembly
    from vice_core.parsers.opt_remarks import parse_optimization_records

    fx = _load_fixtures()
    metrics: dict[str, BenchMetric] = {}

    # 1. Cold start: spawn `vice serve` -> first `health` response.
    cold_samples: list[float] = []
    for _ in range(cold_iterations):
        t0 = time.perf_counter()
        proc = _spawn_serve()
        try:
            _rpc_call(proc, 1, "health", {})
            cold_samples.append((time.perf_counter() - t0) * 1000.0)
        finally:
            _shutdown_serve(proc)
    metrics["cold_start"] = _summarize("cold_start", cold_samples)

    # 2. Steady-state RPCs against one warm worker process.
    proc = _spawn_serve()
    req_id = 0

    def _next_id() -> int:
        nonlocal req_id
        req_id += 1
        return req_id

    try:
        # Warmup call so imports/caches are primed before timing.
        _rpc_call(proc, _next_id(), "health", {})
        _rpc_call(
            proc,
            _next_id(),
            "compile",
            {
                "pane_id": "bench_py",
                "compiler_id": "python-dis",
                "source_text": fx["py_text"],
            },
        )

        metrics["health"] = _summarize(
            "health",
            _time_loop(iterations, lambda _: _rpc_call(proc, _next_id(), "health", {}) and None),
        )
        metrics["compile_python"] = _summarize(
            "compile_python",
            _time_loop(
                iterations,
                lambda _: (
                    _rpc_call(
                        proc,
                        _next_id(),
                        "compile",
                        {
                            "pane_id": "bench_py",
                            "compiler_id": "python-dis",
                            "source_text": fx["py_text"],
                        },
                    )
                    and None
                ),
            ),
        )
        metrics["diff"] = _summarize(
            "diff",
            _time_loop(
                iterations,
                lambda _: (
                    _rpc_call(
                        proc,
                        _next_id(),
                        "diff",
                        {
                            "left_lines": fx["gas_lines"],
                            "right_lines": fx["gas_lines_tweaked"],
                        },
                    )
                    and None
                ),
            ),
        )
        metrics["cfg_layout"] = _summarize(
            "cfg_layout",
            _time_loop(
                iterations,
                lambda _: (
                    _rpc_call(proc, _next_id(), "cfg_layout", {"lines": fx["gas_lines"]}) and None
                ),
            ),
        )
        metrics["mca_heatmap"] = _summarize(
            "mca_heatmap",
            _time_loop(
                iterations,
                lambda _: (
                    _rpc_call(proc, _next_id(), "mca_heatmap", {"raw_text": fx["mca_text"]})
                    and None
                ),
            ),
        )
        metrics["source_cost"] = _summarize(
            "source_cost",
            _time_loop(
                iterations,
                lambda _: (
                    _rpc_call(
                        proc,
                        _next_id(),
                        "source_cost",
                        {
                            "lines": fx["compile_lines"],
                            "files": fx["compile_files"],
                            "mca_raw_text": fx["mca_text"],
                        },
                    )
                    and None
                ),
            ),
        )
    finally:
        _shutdown_serve(proc)

    # 3. In-process pure parser benchmark (no IPC overhead).
    parse_gas_assembly(fx["gas_text"], source_path="math.cpp", demangle=False)
    parse_optimization_records(fx["yaml_text"])
    metrics["parse_only"] = _summarize(
        "parse_only",
        _time_loop(
            iterations,
            lambda _: (
                (
                    parse_gas_assembly(fx["gas_text"], source_path="math.cpp", demangle=False),
                    parse_optimization_records(fx["yaml_text"]),
                )[0]
                and None
            ),
        ),
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "meta": {
            "os": platform.system(),
            "arch": platform.machine(),
            "python_version": platform.python_version(),
            "iterations": iterations,
            "cold_iterations": cold_iterations,
        },
        "benchmarks": {name: m.to_dict() for name, m in metrics.items()},
    }


def format_report_text(report: dict[str, Any]) -> str:
    meta = report.get("meta", {})
    lines = [
        f"vice serve latency benchmark "
        f"({meta.get('os', '?')} {meta.get('arch', '?')}, Python {meta.get('python_version', '?')})",
        f"{'Benchmark':<18} {'Iter':>5} {'p50 (ms)':>10} {'p95 (ms)':>10} {'min':>9} {'max':>9}",
        "-" * 66,
    ]
    for name, m in report.get("benchmarks", {}).items():
        lines.append(
            f"{name:<18} {m['iterations']:>5} {m['p50_ms']:>10.3f} "
            f"{m['p95_ms']:>10.3f} {m['min_ms']:>9.3f} {m['max_ms']:>9.3f}"
        )
    return "\n".join(lines) + "\n"


def format_report_markdown(report: dict[str, Any]) -> str:
    lines = [
        "| Benchmark | Iterations | p50 (ms) | p95 (ms) | min (ms) | max (ms) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, m in report.get("benchmarks", {}).items():
        lines.append(
            f"| `{name}` | {m['iterations']} | {m['p50_ms']:.3f} | "
            f"{m['p95_ms']:.3f} | {m['min_ms']:.3f} | {m['max_ms']:.3f} |"
        )
    return "\n".join(lines) + "\n"


def load_baseline(path: Path) -> dict[str, Any]:
    """Load and validate a baseline JSON report created by ``bench_serve.py``."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Failed to read baseline {path}: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("benchmarks"), dict):
        raise ValueError(f"Invalid baseline schema in {path}: expected object with 'benchmarks'")
    return raw


def check_against_baseline(
    report: dict[str, Any],
    baseline: dict[str, Any],
    *,
    metric: str = "p50",
    tolerance_pct: float = 50.0,
    min_floor_ms: float = 15.0,
) -> tuple[bool, list[str]]:
    """Compare ``report`` against ``baseline`` and return ``(ok, lines)``."""
    if metric not in ("p50", "p95"):
        raise ValueError(f"metric must be 'p50' or 'p95', got {metric!r}")
    if tolerance_pct < 0 or min_floor_ms < 0:
        raise ValueError("tolerance_pct and min_floor_ms must be >= 0")

    key = f"{metric}_ms"
    current_map = report.get("benchmarks", {})
    base_map = baseline.get("benchmarks", {})
    ok = True
    lines = [
        f"Latency budget check (metric={metric}, tolerance={tolerance_pct:.1f}%, "
        f"min_floor={min_floor_ms:.1f}ms)",
        f"{'Benchmark':<18} {'Base':>9} {'Current':>9} {'Limit':>9}  Status",
        "-" * 60,
    ]
    for name, base_stats in base_map.items():
        if not isinstance(base_stats, dict) or not isinstance(base_stats.get(key), (int, float)):
            ok = False
            lines.append(f"{name:<18} {'?':>9} {'?':>9} {'?':>9}  FAIL (invalid baseline entry)")
            continue
        base_val = float(base_stats[key])
        limit = max(base_val * (1.0 + tolerance_pct / 100.0), base_val + min_floor_ms)
        cur_stats = current_map.get(name)
        if not isinstance(cur_stats, dict) or not isinstance(cur_stats.get(key), (int, float)):
            ok = False
            lines.append(
                f"{name:<18} {base_val:>9.3f} {'missing':>9} {limit:>9.3f}  FAIL (missing)"
            )
            continue
        cur_val = float(cur_stats[key])
        passed = cur_val <= limit
        if not passed:
            ok = False
        status = "OK" if passed else "REGRESSION"
        lines.append(f"{name:<18} {base_val:>9.3f} {cur_val:>9.3f} {limit:>9.3f}  {status}")
    return ok, lines


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Benchmark vice serve latency offline.")
    parser.add_argument(
        "--iterations", type=int, default=20, help="Warm RPC/parser iterations (default: 20)."
    )
    parser.add_argument(
        "--cold-iterations", type=int, default=3, help="Cold-start spawn iterations (default: 3)."
    )
    parser.add_argument(
        "--format",
        choices=("json", "text", "markdown"),
        default="text",
        help="Output format (default: text).",
    )
    parser.add_argument("--output", type=Path, default=None, help="Optional path to write output.")
    parser.add_argument(
        "--check",
        type=Path,
        default=None,
        help="Optional baseline JSON path to check for latency regressions.",
    )
    parser.add_argument(
        "--tolerance",
        type=float,
        default=50.0,
        help="Allowed percentage regression above baseline (default: 50.0).",
    )
    parser.add_argument(
        "--min-floor-ms",
        type=float,
        default=15.0,
        help="Minimum absolute headroom in ms above baseline to avoid jitter flakes (default: 15.0).",
    )
    parser.add_argument(
        "--metric",
        choices=("p50", "p95"),
        default="p50",
        help="Percentile metric checked against baseline (default: p50).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.iterations < 1 or args.cold_iterations < 1:
        print("bench_serve: iterations must be >= 1", file=sys.stderr)
        return 2
    if args.tolerance < 0 or args.min_floor_ms < 0:
        print("bench_serve: tolerance and min-floor-ms must be >= 0", file=sys.stderr)
        return 2

    baseline: dict[str, Any] | None = None
    if args.check is not None:
        try:
            baseline = load_baseline(args.check)
        except ValueError as exc:
            print(f"bench_serve: {exc}", file=sys.stderr)
            return 2

    report = run_benchmarks(iterations=args.iterations, cold_iterations=args.cold_iterations)
    if args.format == "json":
        text = json.dumps(report, indent=2) + "\n"
    elif args.format == "markdown":
        text = format_report_markdown(report)
    else:
        text = format_report_text(report)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)

    if baseline is not None:
        ok, check_lines = check_against_baseline(
            report,
            baseline,
            metric=args.metric,
            tolerance_pct=args.tolerance,
            min_floor_ms=args.min_floor_ms,
        )
        stream = sys.stdout if ok else sys.stderr
        stream.write("\n" + "\n".join(check_lines) + "\n")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
