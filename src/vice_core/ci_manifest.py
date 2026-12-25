"""CI manifest loader, validator & runner for ``.vice-ci.toml`` (#298).

Enforces strict security boundaries so untrusted PR forks cannot inject custom
compiler executables, escape the workspace root via symlinks or ``..``, or
bypass per-adapter :class:`FlagPolicy` allowlists.
"""

from __future__ import annotations

import math
import os
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vice_core.binary_size import (
    BinarySizeError,
    SizeDiffReport,
    analyze_binary_size,
    diff_binary_sizes,
    format_size_diff_markdown,
)
from vice_core.codegen_diff import (
    CodegenDiffResult,
    compare_code_versions,
    format_markdown_report,
)
from vice_core.config import SecurityBoundaryError
from vice_core.flag_policy import FlagPolicyError, adapter_flag_policy, check_args
from vice_core.git_source import GitSourceError, read_file_at_git_ref, validate_git_ref
from vice_core.registry import CompilerRegistry

STICKY_MARKER = "<!-- vice-ci-guard -->"

_FORBIDDEN_COMPILER_KEYS = frozenset(
    {"command", "executable", "exe", "cmd", "compilers", "compiler_path", "wrapper", "template"}
)
_ALLOWED_TOP_KEYS = frozenset({"base_ref", "diff", "size"})
_ALLOWED_DIFF_KEYS = frozenset(
    {"file", "compiler", "args", "function", "mca", "fail_on_regression_pct", "syntax"}
)
_ALLOWED_SIZE_KEYS = frozenset({"base", "candidate", "alloc_only", "fail_on_growth_pct"})
_MAX_MANIFEST_BYTES = 1 * 1024 * 1024  # 1 MiB cap


class CiManifestError(ValueError):
    """Raised when ``.vice-ci.toml`` is malformed or violates confinement/policy."""


@dataclass(frozen=True)
class CiDiffTarget:
    """Single ``[[diff]]`` target in ``.vice-ci.toml``."""

    file: str
    compiler: str = "auto"
    args: tuple[str, ...] = ()
    function: str | None = None
    mca: bool = False
    fail_on_regression_pct: float | None = None
    syntax: str = "intel"


@dataclass(frozen=True)
class CiSizeTarget:
    """Single ``[[size]]`` target in ``.vice-ci.toml``."""

    base: str
    candidate: str
    alloc_only: bool = False
    fail_on_growth_pct: float | None = None


@dataclass(frozen=True)
class CiManifest:
    """Validated ``.vice-ci.toml`` manifest."""

    base_ref: str = "origin/main"
    diff_targets: tuple[CiDiffTarget, ...] = ()
    size_targets: tuple[CiSizeTarget, ...] = ()


@dataclass(frozen=True)
class CiCheckResult:
    """Aggregated result of running all targets in a :class:`CiManifest`."""

    ok: bool
    regressed: bool
    base_ref: str
    diff_results: tuple[tuple[CiDiffTarget, CodegenDiffResult], ...] = ()
    size_results: tuple[tuple[CiSizeTarget, SizeDiffReport], ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def exit_code(self) -> int:
        if not self.ok or self.errors:
            return 2
        return 1 if self.regressed else 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "regressed": self.regressed,
            "base_ref": self.base_ref,
            "diff_results": [
                {
                    "file": t.file,
                    "compiler": t.compiler,
                    "args": list(t.args),
                    "regressed": r.regressed,
                    "ok": r.ok,
                    "instruction_delta": r.instruction_delta,
                    "instruction_delta_pct": round(r.instruction_delta_pct, 2),
                    "error": r.error,
                }
                for t, r in self.diff_results
            ],
            "size_results": [
                {
                    "base": t.base,
                    "candidate": t.candidate,
                    "result": r.to_dict(),
                }
                for t, r in self.size_results
            ],
            "errors": list(self.errors),
        }


def _confine_regular_file(raw_path: str | Path, workspace_root: Path, *, label: str) -> Path:
    s = str(raw_path)
    if not s or "\x00" in s:
        raise CiManifestError(f"Invalid {label} path: {raw_path!r}")
    root = workspace_root.resolve()
    cand = Path(s)
    if not cand.is_absolute():
        cand = root / cand
    try:
        st = os.lstat(cand)
    except OSError as exc:
        raise CiManifestError(f"{label} not accessible: {raw_path}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise CiManifestError(f"Symlinked {label} path disallowed: {raw_path}")
    if not stat.S_ISREG(st.st_mode):
        raise CiManifestError(f"{label} path is not a regular file: {raw_path}")
    resolved = cand.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise CiManifestError(f"{label} path escapes workspace root: {raw_path}") from exc
    return resolved


def _check_threshold(raw: Any, field_name: str) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise CiManifestError(f"{field_name} must be a number")
    val = float(raw)
    if not math.isfinite(val) or val < 0.0:
        raise CiManifestError(f"{field_name} must be a finite non-negative number")
    return val


def _builtin_registry() -> CompilerRegistry:
    return CompilerRegistry(user_config_path=Path(os.devnull), load_plugins=False)


def _validate_target_args(
    compiler_id: str,
    args: tuple[str, ...],
    reg: CompilerRegistry,
    source_path: Path,
) -> None:
    if compiler_id == "auto":
        adapter = reg.resolve("auto", source_path=str(source_path))
    else:
        adapter = reg.get(compiler_id)
        if adapter is None:
            raise SecurityBoundaryError(
                f"CI manifest may only reference built-in compilers, got {compiler_id!r}"
            )
    if adapter is None:
        raise CiManifestError(f"No compiler adapter resolved for {compiler_id!r} ({source_path})")
    if args:
        policy = adapter_flag_policy(adapter)
        try:
            check_args(args, policy, source=".vice-ci.toml")
        except FlagPolicyError as exc:
            raise CiManifestError(str(exc)) from exc


def load_ci_manifest(
    manifest_path: str | Path,
    *,
    workspace_root: str | Path,
    registry: CompilerRegistry | None = None,
) -> CiManifest:
    """Load and strictly validate a ``.vice-ci.toml`` target manifest."""
    root = Path(workspace_root).resolve()
    mpath = _confine_regular_file(manifest_path, root, label="manifest")
    size = mpath.stat().st_size
    if size > _MAX_MANIFEST_BYTES:
        raise CiManifestError(f"Manifest exceeds {_MAX_MANIFEST_BYTES} byte limit ({size} bytes)")
    try:
        raw = tomllib.loads(mpath.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise CiManifestError(f"Failed to parse manifest {manifest_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise CiManifestError("Manifest root must be a TOML table")
    for key in raw:
        if key in _FORBIDDEN_COMPILER_KEYS:
            raise SecurityBoundaryError(f"Custom compiler key {key!r} is forbidden in CI manifests")
        if key not in _ALLOWED_TOP_KEYS:
            raise CiManifestError(f"Unknown top-level key in .vice-ci.toml: {key!r}")

    base_ref_raw = raw.get("base_ref", "origin/main")
    if not isinstance(base_ref_raw, str):
        raise CiManifestError("base_ref must be a string")
    try:
        base_ref = validate_git_ref(base_ref_raw)
    except GitSourceError as exc:
        raise CiManifestError(str(exc)) from exc

    reg = registry if registry is not None else _builtin_registry()

    diff_targets: list[CiDiffTarget] = []
    raw_diffs = raw.get("diff", [])
    if not isinstance(raw_diffs, list):
        raise CiManifestError("[[diff]] must be an array of tables")
    for idx, entry in enumerate(raw_diffs):
        if not isinstance(entry, dict):
            raise CiManifestError(f"[[diff]][{idx}] must be a table")
        for key in entry:
            if key in _FORBIDDEN_COMPILER_KEYS:
                raise SecurityBoundaryError(
                    f"Custom compiler key {key!r} is forbidden in [[diff]][{idx}]"
                )
            if key not in _ALLOWED_DIFF_KEYS:
                raise CiManifestError(f"Unknown key {key!r} in [[diff]][{idx}]")
        rel_file = entry.get("file")
        if not isinstance(rel_file, str) or not rel_file.strip():
            raise CiManifestError(f"[[diff]][{idx}].file must be a non-empty string")
        resolved_file = _confine_regular_file(rel_file, root, label=f"[[diff]][{idx}].file")
        compiler = entry.get("compiler", "auto")
        if not isinstance(compiler, str) or not compiler.strip():
            raise CiManifestError(f"[[diff]][{idx}].compiler must be a non-empty string")
        raw_args = entry.get("args", [])
        if not isinstance(raw_args, list) or not all(isinstance(a, str) for a in raw_args):
            raise CiManifestError(f"[[diff]][{idx}].args must be a list of strings")
        args_tuple = tuple(raw_args)
        _validate_target_args(compiler, args_tuple, reg, resolved_file)
        fn = entry.get("function")
        if fn is not None and (not isinstance(fn, str) or not fn.strip()):
            raise CiManifestError(f"[[diff]][{idx}].function must be a non-empty string")
        mca = entry.get("mca", False)
        if not isinstance(mca, bool):
            raise CiManifestError(f"[[diff]][{idx}].mca must be a boolean")
        syntax = entry.get("syntax", "intel")
        if syntax not in ("intel", "att", "auto"):
            raise CiManifestError(f"[[diff]][{idx}].syntax must be intel, att, or auto")
        thresh = _check_threshold(
            entry.get("fail_on_regression_pct"),
            f"[[diff]][{idx}].fail_on_regression_pct",
        )
        diff_targets.append(
            CiDiffTarget(
                file=rel_file,
                compiler=compiler,
                args=args_tuple,
                function=fn,
                mca=mca,
                fail_on_regression_pct=thresh,
                syntax=syntax,
            )
        )

    size_targets: list[CiSizeTarget] = []
    raw_sizes = raw.get("size", [])
    if not isinstance(raw_sizes, list):
        raise CiManifestError("[[size]] must be an array of tables")
    for idx, entry in enumerate(raw_sizes):
        if not isinstance(entry, dict):
            raise CiManifestError(f"[[size]][{idx}] must be a table")
        for key in entry:
            if key in _FORBIDDEN_COMPILER_KEYS:
                raise SecurityBoundaryError(
                    f"Custom compiler key {key!r} is forbidden in [[size]][{idx}]"
                )
            if key not in _ALLOWED_SIZE_KEYS:
                raise CiManifestError(f"Unknown key {key!r} in [[size]][{idx}]")
        base_bin = entry.get("base")
        cand_bin = entry.get("candidate")
        if not isinstance(base_bin, str) or not base_bin.strip():
            raise CiManifestError(f"[[size]][{idx}].base must be a non-empty string")
        if not isinstance(cand_bin, str) or not cand_bin.strip():
            raise CiManifestError(f"[[size]][{idx}].candidate must be a non-empty string")
        _confine_regular_file(base_bin, root, label=f"[[size]][{idx}].base")
        _confine_regular_file(cand_bin, root, label=f"[[size]][{idx}].candidate")
        alloc_only = entry.get("alloc_only", False)
        if not isinstance(alloc_only, bool):
            raise CiManifestError(f"[[size]][{idx}].alloc_only must be a boolean")
        thresh = _check_threshold(
            entry.get("fail_on_growth_pct"),
            f"[[size]][{idx}].fail_on_growth_pct",
        )
        size_targets.append(
            CiSizeTarget(
                base=base_bin,
                candidate=cand_bin,
                alloc_only=alloc_only,
                fail_on_growth_pct=thresh,
            )
        )

    return CiManifest(
        base_ref=base_ref,
        diff_targets=tuple(diff_targets),
        size_targets=tuple(size_targets),
    )


def run_ci_manifest(
    manifest_path: str | Path,
    *,
    workspace_root: str | Path,
    base_ref_override: str | None = None,
    registry: CompilerRegistry | None = None,
) -> CiCheckResult:
    """Validate and run every ``[[diff]]`` and ``[[size]]`` target in ``.vice-ci.toml``."""
    root = Path(workspace_root).resolve()
    reg = registry if registry is not None else _builtin_registry()
    manifest = load_ci_manifest(manifest_path, workspace_root=root, registry=reg)
    base_ref = (
        validate_git_ref(base_ref_override) if base_ref_override is not None else manifest.base_ref
    )

    diff_results: list[tuple[CiDiffTarget, CodegenDiffResult]] = []
    size_results: list[tuple[CiSizeTarget, SizeDiffReport]] = []
    errors: list[str] = []
    regressed = False

    for dt in manifest.diff_targets:
        src_path = _confine_regular_file(dt.file, root, label="diff.file")
        try:
            left_code, left_label = read_file_at_git_ref(src_path, base_ref)
        except GitSourceError as exc:
            errors.append(f"{dt.file}: {exc}")
            continue
        right_code = src_path.read_text(encoding="utf-8", errors="replace")
        res = compare_code_versions(
            left_code=left_code,
            right_code=right_code,
            left_label=left_label,
            right_label=dt.file,
            left_source_path=str(src_path),
            right_source_path=str(src_path),
            compiler_id=dt.compiler,
            extra_args=dt.args,
            syntax=dt.syntax,  # type: ignore[arg-type]
            include_mca=dt.mca,
            fail_on_regression_pct=dt.fail_on_regression_pct,
            registry=reg,
        )
        diff_results.append((dt, res))
        if not res.ok:
            errors.append(f"{dt.file}: {res.error or 'compile error'}")
        elif res.regressed:
            regressed = True

    for st in manifest.size_targets:
        try:
            base_rep = analyze_binary_size(st.base, workspace_root=root, alloc_only=st.alloc_only)
            cand_rep = analyze_binary_size(
                st.candidate, workspace_root=root, alloc_only=st.alloc_only
            )
            sdiff = diff_binary_sizes(base_rep, cand_rep, fail_on_growth_pct=st.fail_on_growth_pct)
        except BinarySizeError as exc:
            errors.append(f"{st.base} vs {st.candidate}: {exc}")
            continue
        size_results.append((st, sdiff))
        if not sdiff.ok:
            errors.append(f"{st.base} vs {st.candidate}: {sdiff.error or 'size error'}")
        elif sdiff.regressed:
            regressed = True

    return CiCheckResult(
        ok=len(errors) == 0,
        regressed=regressed,
        base_ref=base_ref,
        diff_results=tuple(diff_results),
        size_results=tuple(size_results),
        errors=tuple(errors),
    )


def format_ci_markdown(result: CiCheckResult) -> str:
    """Format combined PR sticky-comment Markdown with deterministic marker."""
    if result.errors:
        badge = "ERROR"
    elif result.regressed:
        badge = "REGRESSION DETECTED"
    else:
        badge = "PASS"

    lines = [
        STICKY_MARKER,
        f"## vice CI Guard — {badge}",
        "",
        f"Base ref: `{result.base_ref}` · Diff targets: `{len(result.diff_results)}` · "
        f"Size targets: `{len(result.size_results)}`",
        "",
    ]
    for dt, dres in result.diff_results:
        lines.append(f"#### `{dt.file}` (`{dt.compiler}`)")
        lines.append(format_markdown_report(dres).rstrip())
        lines.append("")
    for st, sres in result.size_results:
        lines.append(f"#### `{st.base}` → `{st.candidate}`")
        lines.append(format_size_diff_markdown(sres).rstrip())
        lines.append("")
    if result.errors:
        lines.append("### Errors")
        for err in result.errors:
            lines.append(f"- `{err}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
