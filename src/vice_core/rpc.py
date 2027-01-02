"""Binary NDJSON JSON-RPC 2.0 stdio worker with cooperative subprocess cancellation.

Uses binary ``sys.stdin.buffer`` / ``sys.stdout.buffer`` with strict UTF-8 ``\\n``
framing (immune to Windows CRLF/cp1252 corruption) and a reader-loop + worker-thread
model (avoiding Windows ``asyncio`` ``ProactorEventLoop`` stdin pipe limitations).
"""

from __future__ import annotations

import contextlib
import io
import json
import platform
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, BinaryIO

from vice_core import __version__
from vice_core.config import MAX_PROJECT_CONFIG_BYTES, SecurityBoundaryError, WorkspaceTrustStore
from vice_core.demangle import get_default_demangler
from vice_core.diff import semantic_diff
from vice_core.opcodes import explain_opcode
from vice_core.opt_pipeline import run_opt_pipeline
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import (
    MAX_TIMEOUT_MS,
    SCHEMA_VERSION,
    AsmLine,
    CompilationResult,
    CompileRequest,
)

JSONRPC_VERSION = "2.0"
MAX_RPC_LINE_BYTES = 16 * 1024 * 1024

ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603
ERR_BUSY = -32000
ERR_CANCELLED = -32800

#: Maximum number of simultaneous active worker jobs (ping/cancel/shutdown bypass this).
MAX_CONCURRENT_JOBS = 16
#: Safe bounds for ``opt_pipeline`` parameters.
MIN_OPT_PIPELINE_PASSES = 1
MAX_OPT_PIPELINE_PASSES = 1000
MAX_OPT_ARG_CHARS = 4096
MIN_OPT_PIPELINE_TIMEOUT_MS = 500
MAX_OPT_PIPELINE_TIMEOUT_MS = MAX_TIMEOUT_MS

#: Total wall-clock budget for joining all worker threads on shutdown/EOF.
SHUTDOWN_JOIN_DEADLINE_S = 2.0
#: Longer budget for non-cancellable ``finish_on_shutdown`` jobs (health /
#: list_compilers probes, which can be slow on cold Windows runners) so their
#: replies are not lost when EOF or ``shutdown`` arrives right after the request.
SHUTDOWN_FINISH_DEADLINE_S = 30.0


class _ParamsError(ValueError):
    """Raised for invalid request params (mapped to ``ERR_INVALID_PARAMS``)."""


class _NullSink(io.BytesIO):
    """Discarding output stream used for JSON-RPC notifications (no response allowed)."""

    def write(self, data: Any) -> int:
        return len(data)


def _param_bool(params: Mapping[str, Any], name: str, default: bool) -> bool:
    """Strictly read a JSON boolean param (``"false"`` must not become ``True``)."""
    value = params.get(name, default)
    if not isinstance(value, bool):
        raise _ParamsError(f"{name} must be a boolean")
    return value


def _param_int(
    params: Mapping[str, Any],
    name: str,
    default: int,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
    clamp: bool = False,
) -> int:
    """Strictly read a JSON integer param (rejecting ``bool`` and non-ints)."""
    value = params.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise _ParamsError(f"{name} must be an integer")
    if clamp:
        if min_value is not None:
            value = max(min_value, value)
        if max_value is not None:
            value = min(max_value, value)
        return value
    if min_value is not None and value < min_value:
        raise _ParamsError(f"{name} must be >= {min_value}")
    if max_value is not None and value > max_value:
        raise _ParamsError(f"{name} must be <= {max_value}")
    return value


@dataclass
class _ActiveJob:
    request_id: int | str | None
    pane_id: str
    #: In-process probe jobs (health/list_compilers) spawn no long-running compile and are
    #: allowed to finish (and reply) during shutdown instead of being cancelled.
    finish_on_shutdown: bool = False
    cancel_event: threading.Event = field(default_factory=threading.Event)
    processes: list[subprocess.Popen[bytes]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def attach_process(self, proc: subprocess.Popen[bytes]) -> None:
        should_kill = False
        with self.lock:
            self.processes.append(proc)
            should_kill = self.cancel_event.is_set()
        if should_kill:
            self._kill_one(proc)

    def cancel(self) -> None:
        self.cancel_event.set()
        with self.lock:
            procs = list(self.processes)
        for proc in procs:
            self._kill_one(proc)

    def _kill_one(self, proc: subprocess.Popen[bytes]) -> None:
        if proc.poll() is not None:
            return
        from vice_core.proctree import kill_registered_tree

        kill_registered_tree(proc, grace_s=0.1)


class RpcServer:
    """Thread-safe NDJSON JSON-RPC 2.0 server handling concurrent per-pane compiles."""

    def __init__(
        self,
        *,
        registry: CompilerRegistry | None = None,
        trust_store: WorkspaceTrustStore | None = None,
        max_concurrent_jobs: int = MAX_CONCURRENT_JOBS,
    ) -> None:
        self._registry = registry or CompilerRegistry()
        self._trust_store = trust_store or WorkspaceTrustStore()
        self._max_concurrent_jobs = max(1, max_concurrent_jobs)
        self._write_lock = threading.Lock()
        self._jobs_lock = threading.Lock()
        self._active_by_pane: dict[str, _ActiveJob] = {}
        self._active_by_id: dict[int | str, _ActiveJob] = {}
        self._pane_lines: OrderedDict[str, list[str]] = OrderedDict()
        self._pane_results: OrderedDict[str, CompilationResult] = OrderedDict()
        self._threads: set[threading.Thread] = set()
        self._finishing_threads: set[threading.Thread] = set()
        self._next_job_seq = 0
        self._shutdown = threading.Event()
        self._handlers: dict[
            str, Callable[[BinaryIO, int | str | None, Mapping[str, Any]], bool]
        ] = {
            "ping": self._handle_ping,
            "health": self._handle_health,
            "list_compilers": self._handle_list_compilers,
            "compile": self._handle_compile,
            "opt_pipeline": self._handle_opt_pipeline,
            "cancel": self._handle_cancel,
            "trust": self._handle_trust,
            "discover_untrusted": self._handle_discover_untrusted,
            "list_compile_dbs": self._handle_list_compile_dbs,
            "diff": self._handle_diff,
            "explain_opcode": self._handle_explain_opcode,
            "cfg_layout": self._handle_cfg_layout,
            "mca_heatmap": self._handle_mca_heatmap,
            "source_cost": self._handle_source_cost,
            "pane_symbols": self._handle_pane_symbols,
            "rewrite_opt_level": self._handle_rewrite_opt_level,
            "compile_matrix": self._handle_compile_matrix,
            "git_snapshot": self._handle_git_snapshot,
            "inspect_binary": self._handle_inspect_binary,
            "profile_overlay": self._handle_profile_overlay,
            "size_report": self._handle_size_report,
            "shutdown": self._handle_shutdown,
        }

    _MAX_CACHED_PANES = 64

    def _cache_pane_lines(self, pane_id: str, lines: list[str]) -> None:
        with self._jobs_lock:
            self._pane_lines[pane_id] = lines
            self._pane_lines.move_to_end(pane_id)
            while len(self._pane_lines) > self._MAX_CACHED_PANES:
                self._pane_lines.popitem(last=False)

    def _cache_pane_result(self, pane_id: str, result: CompilationResult) -> None:
        with self._jobs_lock:
            self._pane_lines[pane_id] = [ln.text for ln in result.lines]
            self._pane_lines.move_to_end(pane_id)
            while len(self._pane_lines) > self._MAX_CACHED_PANES:
                self._pane_lines.popitem(last=False)
            self._pane_results[pane_id] = result
            self._pane_results.move_to_end(pane_id)
            while len(self._pane_results) > self._MAX_CACHED_PANES:
                self._pane_results.popitem(last=False)

    def _get_cached_pane_result(self, pane_id: str) -> CompilationResult | None:
        with self._jobs_lock:
            cached = self._pane_results.get(pane_id)
            if cached is not None:
                self._pane_results.move_to_end(pane_id)
            return cached

    def _resolve_diff_side(
        self,
        params: Mapping[str, Any],
        pane_key: str,
        lines_key: str,
    ) -> list[str] | None:
        raw_pane = params.get(pane_key)
        if raw_pane is not None:
            if not isinstance(raw_pane, str) or not raw_pane:
                return None
            with self._jobs_lock:
                cached = self._pane_lines.get(raw_pane)
                if cached is not None:
                    self._pane_lines.move_to_end(raw_pane)
                    return list(cached)
            # Fall back to explicit lines if caller supplied both.
        raw_lines = params.get(lines_key)
        if isinstance(raw_lines, list) and all(isinstance(x, str) for x in raw_lines):
            return raw_lines
        return None

    def _write_message(self, out: BinaryIO, payload: dict[str, Any]) -> None:
        encoded = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
            "utf-8"
        )
        with self._write_lock:
            out.write(encoded)
            out.flush()

    def _send_result(self, out: BinaryIO, req_id: int | str | None, result: Any) -> None:
        if req_id is None:
            return
        self._write_message(
            out,
            {"jsonrpc": JSONRPC_VERSION, "id": req_id, "result": result},
        )

    def _send_error(
        self,
        out: BinaryIO,
        req_id: int | str | None,
        code: int,
        message: str,
        data: Any = None,
    ) -> None:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        self._write_message(
            out,
            {"jsonrpc": JSONRPC_VERSION, "id": req_id, "error": err},
        )

    def _cancel_pane(self, pane_id: str) -> bool:
        with self._jobs_lock:
            job = self._active_by_pane.pop(pane_id, None)
            if job is not None and job.request_id is not None:
                self._active_by_id.pop(job.request_id, None)
        if job is not None:
            job.cancel()
            return True
        return False

    def _cancel_request_id(self, request_id: int | str) -> bool:
        with self._jobs_lock:
            job = self._active_by_id.pop(request_id, None)
            if job is not None and self._active_by_pane.get(job.pane_id) is job:
                self._active_by_pane.pop(job.pane_id, None)
        if job is not None:
            job.cancel()
            return True
        return False

    def _cancel_all(self) -> None:
        with self._jobs_lock:
            jobs = [j for j in self._active_by_pane.values() if not j.finish_on_shutdown]
            for job in jobs:
                self._active_by_pane.pop(job.pane_id, None)
                if job.request_id is not None and self._active_by_id.get(job.request_id) is job:
                    self._active_by_id.pop(job.request_id, None)
        for job in jobs:
            job.cancel()

    def _synthetic_pane_id(self, prefix: str) -> str:
        with self._jobs_lock:
            self._next_job_seq += 1
            seq = self._next_job_seq
        return f"__{prefix}__:{seq}"

    def _register_job(
        self, job: _ActiveJob, worker: threading.Thread
    ) -> tuple[bool, _ActiveJob | None]:
        with self._jobs_lock:
            if len(self._threads) >= self._max_concurrent_jobs:
                return False, None
            previous = self._active_by_pane.get(job.pane_id)
            self._active_by_pane[job.pane_id] = job
            if job.request_id is not None:
                self._active_by_id[job.request_id] = job
            if previous is not None and previous.request_id is not None:
                self._active_by_id.pop(previous.request_id, None)
            self._threads.add(worker)
            if job.finish_on_shutdown:
                self._finishing_threads.add(worker)
        return True, previous

    def _finish_job(self, job: _ActiveJob) -> None:
        with self._jobs_lock:
            if self._active_by_pane.get(job.pane_id) is job:
                self._active_by_pane.pop(job.pane_id, None)
            if job.request_id is not None and self._active_by_id.get(job.request_id) is job:
                self._active_by_id.pop(job.request_id, None)

    def _handle_compile_async(
        self,
        out: BinaryIO,
        req_id: int | str | None,
        params: Mapping[str, Any],
    ) -> None:
        pane_id = str(params.get("pane_id", "default"))
        req_dict = dict(params)
        req_dict.pop("pane_id", None)
        if "request_id" not in req_dict and req_id is not None:
            req_dict["request_id"] = req_id

        try:
            compile_req = CompileRequest.from_dict(req_dict)
        except ValueError as exc:
            self._send_error(out, req_id, ERR_INVALID_PARAMS, str(exc))
            return

        def _run(job: _ActiveJob) -> Any:
            result = compile_source(
                compile_req,
                registry=self._registry,
                trust_store=self._trust_store,
                cancel_event=job.cancel_event,
                on_process_start=job.attach_process,
            )
            if result.ok and not job.cancel_event.is_set():
                self._cache_pane_result(pane_id, result)
            return result.to_dict()

        self._spawn_job(out, req_id, pane_id, _run, "Compilation cancelled")

    def _spawn_job(
        self,
        out: BinaryIO,
        req_id: int | str | None,
        pane_id: str,
        run: Callable[[_ActiveJob], Any],
        cancelled_message: str,
        *,
        finish_on_shutdown: bool = False,
    ) -> None:
        """Run ``run(job)`` on a cancellable worker thread and reply with its result."""
        job = _ActiveJob(request_id=req_id, pane_id=pane_id, finish_on_shutdown=finish_on_shutdown)

        def _worker() -> None:
            try:
                result = run(job)
                if job.cancel_event.is_set():
                    if req_id is not None:
                        self._send_error(out, req_id, ERR_CANCELLED, cancelled_message)
                else:
                    self._send_result(out, req_id, result)
            except _ParamsError as exc:
                with contextlib.suppress(Exception):
                    if req_id is not None:
                        if job.cancel_event.is_set():
                            self._send_error(out, req_id, ERR_CANCELLED, cancelled_message)
                        else:
                            self._send_error(out, req_id, ERR_INVALID_PARAMS, str(exc))
            except Exception as exc:  # defensive RPC boundary
                with contextlib.suppress(Exception):
                    if req_id is not None:
                        if job.cancel_event.is_set():
                            self._send_error(out, req_id, ERR_CANCELLED, cancelled_message)
                        else:
                            self._send_error(
                                out, req_id, ERR_INTERNAL, f"{type(exc).__name__}: {exc}"
                            )
            finally:
                self._finish_job(job)
                with self._jobs_lock:
                    self._threads.discard(threading.current_thread())
                    self._finishing_threads.discard(threading.current_thread())

        worker = threading.Thread(target=_worker, daemon=True)
        accepted, previous = self._register_job(job, worker)
        if not accepted:
            if req_id is not None:
                self._send_error(
                    out,
                    req_id,
                    ERR_BUSY,
                    f"Too many concurrent RPC jobs (limit: {self._max_concurrent_jobs})",
                )
            return
        if previous is not None:
            previous.cancel()
        try:
            worker.start()
        except BaseException:
            self._finish_job(job)
            with self._jobs_lock:
                self._threads.discard(worker)
                self._finishing_threads.discard(worker)
            raise

    def _handle_opt_pipeline_async(
        self,
        out: BinaryIO,
        req_id: int | str | None,
        params: Mapping[str, Any],
    ) -> None:
        source_text = params.get("source_text")
        if not isinstance(source_text, str):
            self._send_error(out, req_id, ERR_INVALID_PARAMS, "opt_pipeline requires 'source_text'")
            return

        source_path_raw = params.get("source_path")
        source_path = source_path_raw if isinstance(source_path_raw, str) else None
        filetype_raw = params.get("filetype")
        filetype = filetype_raw if isinstance(filetype_raw, str) else None
        raw_args = params.get("extra_args", [])
        if not isinstance(raw_args, list) or not all(isinstance(x, str) for x in raw_args):
            self._send_error(out, req_id, ERR_INVALID_PARAMS, "extra_args must be a string list")
            return
        changed_only = _param_bool(params, "changed_only", True)
        strip_metadata = _param_bool(params, "strip_metadata", True)
        demangle = _param_bool(params, "demangle", True)
        max_passes = _param_int(
            params,
            "max_passes",
            200,
            min_value=MIN_OPT_PIPELINE_PASSES,
            max_value=MAX_OPT_PIPELINE_PASSES,
            clamp=True,
        )
        timeout_ms = _param_int(
            params,
            "timeout_ms",
            15_000,
            min_value=MIN_OPT_PIPELINE_TIMEOUT_MS,
            max_value=MAX_OPT_PIPELINE_TIMEOUT_MS,
            clamp=True,
        )
        pane_id = str(params.get("pane_id", "__opt_pipeline__"))

        def _run(job: _ActiveJob) -> Any:
            return run_opt_pipeline(
                source_text=source_text,
                source_path=source_path,
                filetype=filetype,
                extra_args=raw_args,
                changed_only=changed_only,
                strip_metadata=strip_metadata,
                demangle=demangle,
                max_passes=max_passes,
                timeout_ms=timeout_ms,
                trust_store=self._trust_store,
                cancel_event=job.cancel_event,
                on_process_start=job.attach_process,
            ).to_dict()

        self._spawn_job(out, req_id, pane_id, _run, "Optimization dump cancelled")

    def _health_payload(self) -> dict[str, Any]:
        return {
            "version": __version__,
            "schema_version": SCHEMA_VERSION,
            "python": platform.python_version(),
            "platform": sys.platform,
            "compilers": [c.to_dict() for c in self._registry.list_compilers()],
            "demanglers": get_default_demangler().available_tools,
            "plugin_errors": [e.to_dict() for e in self._registry.plugin_errors],
            "config_errors": list(self._registry.config_errors),
        }

    def _list_compilers_payload(self) -> dict[str, Any]:
        return {"compilers": [c.to_dict() for c in self._registry.list_compilers()]}

    def handle_line(self, raw_line: bytes, out: BinaryIO) -> bool:
        """Process one NDJSON line. Returns False when server should stop."""
        text = raw_line.decode("utf-8", errors="replace").strip()
        if not text:
            return True

        try:
            msg = json.loads(text)
        except json.JSONDecodeError as exc:
            self._send_error(out, None, ERR_PARSE, f"Invalid JSON: {exc}")
            return True

        if not isinstance(msg, Mapping):
            self._send_error(out, None, ERR_INVALID_REQUEST, "JSON-RPC message must be an object")
            return True

        req_id = msg.get("id")
        if req_id is not None and (isinstance(req_id, bool) or not isinstance(req_id, (int, str))):
            self._send_error(out, None, ERR_INVALID_REQUEST, "id must be int, string, or null")
            return True

        method = msg.get("method")
        if not isinstance(method, str) or not method:
            self._send_error(out, req_id, ERR_INVALID_REQUEST, "method must be a non-empty string")
            return True

        # JSON-RPC 2.0 notifications (no "id" member) MUST NOT receive any response,
        # not even an error: route all of their output to a discarding sink.
        if "id" not in msg:
            out = _NullSink()

        params_raw = msg.get("params", {})
        if not isinstance(params_raw, Mapping):
            self._send_error(out, req_id, ERR_INVALID_PARAMS, "params must be a JSON object")
            return True

        try:
            return self._dispatch(method, req_id, params_raw, out)
        except _ParamsError as exc:
            self._send_error(out, req_id, ERR_INVALID_PARAMS, str(exc))
            return True
        except Exception as exc:  # defensive RPC boundary: keep serving
            self._send_error(out, req_id, ERR_INTERNAL, f"{type(exc).__name__}: {exc}")
            return True

    def _handle_ping(
        self, out: BinaryIO, req_id: int | str | None, _params: Mapping[str, Any]
    ) -> bool:
        self._send_result(
            out,
            req_id,
            {"pong": True, "version": __version__, "schema_version": SCHEMA_VERSION},
        )
        return True

    def _handle_health(
        self, out: BinaryIO, req_id: int | str | None, _params: Mapping[str, Any]
    ) -> bool:
        # Adapter probing can spawn compilers: never block the reader thread on it.
        self._spawn_job(
            out,
            req_id,
            f"__health__:{req_id!r}",
            lambda _job: self._health_payload(),
            "health cancelled",
            finish_on_shutdown=True,
        )
        return True

    def _handle_list_compilers(
        self, out: BinaryIO, req_id: int | str | None, _params: Mapping[str, Any]
    ) -> bool:
        self._spawn_job(
            out,
            req_id,
            f"__list_compilers__:{req_id!r}",
            lambda _job: self._list_compilers_payload(),
            "list_compilers cancelled",
            finish_on_shutdown=True,
        )
        return True

    def _handle_compile(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        self._handle_compile_async(out, req_id, params)
        return True

    def _handle_opt_pipeline(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        self._handle_opt_pipeline_async(out, req_id, params)
        return True

    def _handle_cancel(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        cancelled = False
        if "pane_id" in params and isinstance(params["pane_id"], str):
            cancelled = self._cancel_pane(params["pane_id"]) or cancelled
        target_id = params.get("request_id")
        if isinstance(target_id, (int, str)) and not isinstance(target_id, bool):
            cancelled = self._cancel_request_id(target_id) or cancelled
        self._send_result(out, req_id, {"cancelled": cancelled})
        return True

    def _handle_trust(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        raw_path = params.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            self._send_error(out, req_id, ERR_INVALID_PARAMS, "trust requires a 'path' string")
            return True
        try:
            digest = self._trust_store.trust(Path(raw_path))
        except (FileNotFoundError, SecurityBoundaryError) as exc:
            self._send_error(out, req_id, ERR_INVALID_PARAMS, str(exc))
            return True
        self._send_result(out, req_id, {"trusted": True, "path": raw_path, "sha256": digest})
        return True

    def _handle_discover_untrusted(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        raw_path = params.get("path")
        if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "discover_untrusted requires a valid non-empty 'path' string",
            )
            return True

        def _run(_job: _ActiveJob) -> dict[str, list[str]]:
            from vice_core._fs import PathConfinementError, sha256_regular_file_nofollow
            from vice_core.compile_db import MAX_DB_BYTES, find_all_compile_commands
            from vice_core.config import canonical_key, find_project_config_file, is_symlink_path

            try:
                cur = Path(raw_path)
                while not cur.exists() and cur.parent != cur:
                    cur = cur.parent
                if not cur.exists():
                    return {"untrusted": [], "candidates": []}
                start = cur.parent if cur.is_file() else cur

                trusted = self._trust_store.list_trusted()

                def _is_trusted_streaming(path: Path, max_bytes: int) -> bool:
                    expected = trusted.get(canonical_key(path))
                    if not expected:
                        return False
                    try:
                        digest = sha256_regular_file_nofollow(path, max_bytes=max_bytes)
                    except PathConfinementError:
                        return False
                    return digest == expected

                all_candidates: list[Path] = []
                untrusted: list[Path] = []

                cfg_path = find_project_config_file(start)
                if cfg_path is not None and not is_symlink_path(cfg_path):
                    all_candidates.append(cfg_path)
                    if not _is_trusted_streaming(cfg_path, MAX_PROJECT_CONFIG_BYTES):
                        untrusted.append(cfg_path)

                for db_path in find_all_compile_commands(start):
                    if is_symlink_path(db_path):
                        continue
                    all_candidates.append(db_path)
                    if not _is_trusted_streaming(db_path, MAX_DB_BYTES):
                        untrusted.append(db_path)

                return {
                    "untrusted": [str(p) for p in untrusted],
                    "candidates": [str(p) for p in all_candidates],
                }
            except (OSError, ValueError) as exc:
                raise _ParamsError(f"Invalid discover_untrusted path: {exc}") from exc

        self._spawn_job(
            out,
            req_id,
            f"__discover_untrusted__:{req_id!r}",
            _run,
            "discover_untrusted cancelled",
            finish_on_shutdown=True,
        )
        return True

    def _handle_list_compile_dbs(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        raw_src = params.get("source_path")
        if not isinstance(raw_src, str) or not raw_src.strip() or "\x00" in raw_src:
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "list_compile_dbs requires a valid non-empty 'source_path' string",
            )
            return True
        raw_ws = params.get("workspace_root")
        ws_root: Path | None = None
        if raw_ws is not None:
            if not isinstance(raw_ws, str) or not raw_ws.strip() or "\x00" in raw_ws:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "list_compile_dbs 'workspace_root' must be a valid non-empty string",
                )
                return True
            ws_root = Path(raw_ws)

        def _run(_job: _ActiveJob) -> dict[str, Any]:
            from vice_core.compile_db import list_compile_dbs

            try:
                dbs = list_compile_dbs(
                    Path(raw_src),
                    trust_store=self._trust_store,
                    workspace_root=ws_root,
                )
            except (OSError, ValueError, RuntimeError) as exc:
                raise _ParamsError(f"Invalid list_compile_dbs request: {exc}") from exc
            return {"ok": True, "databases": [info.to_dict() for info in dbs]}

        self._spawn_job(
            out,
            req_id,
            self._synthetic_pane_id("list_compile_dbs"),
            _run,
            "list_compile_dbs cancelled",
            finish_on_shutdown=True,
        )
        return True

    def _handle_diff(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        left = self._resolve_diff_side(params, "left_pane", "left_lines")
        right = self._resolve_diff_side(params, "right_pane", "right_lines")
        if left is None or right is None:
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "diff requires left_lines/right_lines string lists or cached left_pane/right_pane IDs",
            )
            return True
        self._send_result(out, req_id, semantic_diff(left, right).to_dict())
        return True

    def _handle_explain_opcode(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        raw_query = params.get("mnemonic") or params.get("line")
        if not isinstance(raw_query, str) or not raw_query.strip():
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "explain_opcode requires a non-empty 'mnemonic' or 'line' string",
            )
            return True
        arch = str(params.get("arch", "auto"))
        comp_id_raw = params.get("compiler_id")
        comp_id = comp_id_raw if isinstance(comp_id_raw, str) else None
        target_raw = params.get("target")
        target = target_raw if isinstance(target_raw, str) else None
        info = explain_opcode(raw_query, arch=arch, compiler_id=comp_id, target=target)
        if info is None:
            self._send_result(out, req_id, {"found": False, "query": raw_query})
        else:
            self._send_result(
                out,
                req_id,
                {"found": True, **info.to_dict(), "lines": info.format_lines()},
            )
        return True

    def _handle_cfg_layout(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.cfg import compute_cfg_layout

        lines = self._resolve_diff_side(params, pane_key="pane_id", lines_key="lines")
        if lines is None:
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "cfg_layout requires 'lines' (list of strings) or a cached 'pane_id'",
            )
            return True
        max_lanes = _param_int(params, "max_lanes", 5, min_value=1, max_value=8, clamp=True)
        layout = compute_cfg_layout(lines, max_lanes=max_lanes)
        self._send_result(out, req_id, layout.to_dict())
        return True

    def _handle_mca_heatmap(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.parsers.llvm_mca import parse_llvm_mca_metrics

        raw_text = params.get("raw_text")
        if isinstance(raw_text, str):
            text = raw_text
        else:
            lines = self._resolve_diff_side(params, pane_key="pane_id", lines_key="lines")
            if lines is None:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "mca_heatmap requires 'raw_text', 'lines', or a cached 'pane_id'",
                )
                return True
            text = "\n".join(lines)
        metrics = parse_llvm_mca_metrics(text)
        self._send_result(
            out,
            req_id,
            {"ok": True, "count": len(metrics), "metrics": [m.to_dict() for m in metrics]},
        )
        return True

    def _handle_source_cost(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.parsers.llvm_mca import McaInstructionMetric, parse_llvm_mca_metrics
        from vice_core.source_cost import (
            MAX_ELIDED_SOURCE_BYTES,
            aggregate_asm_lines,
            compute_source_cost,
        )

        file_id_raw = params.get("file_id")
        file_id: int | None = None
        if file_id_raw is not None:
            if isinstance(file_id_raw, bool) or not isinstance(file_id_raw, int) or file_id_raw < 0:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "source_cost 'file_id' must be a non-negative integer",
                )
                return True
            file_id = file_id_raw

        source_text_raw = params.get("source_text")
        source_text: str | None = None
        if source_text_raw is not None:
            if not isinstance(source_text_raw, str):
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "source_cost 'source_text' must be a string",
                )
                return True
            if len(source_text_raw) > MAX_ELIDED_SOURCE_BYTES:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    f"source_cost 'source_text' exceeds {MAX_ELIDED_SOURCE_BYTES} bytes",
                )
                return True
            try:
                encoded_len = len(source_text_raw.encode("utf-8"))
            except UnicodeEncodeError:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "source_cost 'source_text' must be valid UTF-8",
                )
                return True
            if encoded_len > MAX_ELIDED_SOURCE_BYTES:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    f"source_cost 'source_text' exceeds {MAX_ELIDED_SOURCE_BYTES} bytes",
                )
                return True
            source_text = source_text_raw

        language_raw = params.get("language")
        language: str | None = None
        if language_raw is not None:
            if not isinstance(language_raw, str):
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "source_cost 'language' must be a string",
                )
                return True
            if len(language_raw) > 64:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "source_cost 'language' exceeds 64 characters",
                )
                return True
            language = language_raw

        mca_metrics: tuple[McaInstructionMetric, ...] = ()
        mca_raw = params.get("mca_raw_text")
        if isinstance(mca_raw, str):
            mca_metrics = parse_llvm_mca_metrics(mca_raw)
        elif params.get("mca_pane_id") is not None:
            mca_lines = self._resolve_diff_side(
                params, pane_key="mca_pane_id", lines_key="mca_lines"
            )
            if mca_lines is not None:
                mca_metrics = parse_llvm_mca_metrics("\n".join(mca_lines))

        pane_id = params.get("pane_id")
        cached = (
            self._get_cached_pane_result(pane_id) if isinstance(pane_id, str) and pane_id else None
        )
        if cached is not None:
            eff_language = language
            if eff_language is None:
                primary_file = cached.files[0] if cached.files else ""
                if (
                    not primary_file
                    or primary_file in ("<stdin>", "<anon>")
                    or primary_file.endswith(("/<stdin>", "\\<stdin>"))
                ) and cached.compiler.id:
                    eff_language = cached.compiler.id
            report = compute_source_cost(
                cached,
                mca_metrics=mca_metrics,
                file_id=file_id,
                source_text=source_text,
                language=eff_language,
            )
            self._send_result(out, req_id, report.to_dict())
            return True

        raw_lines = params.get("lines")
        if not isinstance(raw_lines, list):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "source_cost requires a cached 'pane_id' or 'lines' (list of AsmLine objects)",
            )
            return True
        try:
            parsed_lines = tuple(AsmLine.from_dict(item) for item in raw_lines)
        except ValueError as exc:
            self._send_error(out, req_id, ERR_INVALID_PARAMS, str(exc))
            return True
        raw_files = params.get("files", [])
        if not isinstance(raw_files, list) or not all(isinstance(f, str) for f in raw_files):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "source_cost 'files' must be a list of strings",
            )
            return True
        files = tuple(raw_files)
        report = aggregate_asm_lines(
            parsed_lines,
            files=files,
            mca_metrics=mca_metrics,
            file_id=file_id,
            source_text=source_text,
            language=language,
        )
        self._send_result(out, req_id, report.to_dict())
        return True

    def _handle_pane_symbols(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.symbols import (
            MAX_SYMBOL_LINES,
            extract_pane_symbols,
            extract_pane_symbols_from_result,
        )

        compiler_id_raw = params.get("compiler_id")
        if compiler_id_raw is not None and not isinstance(compiler_id_raw, str):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "pane_symbols 'compiler_id' must be a string",
            )
            return True
        compiler_id = compiler_id_raw if isinstance(compiler_id_raw, str) else None

        pane_id_raw = params.get("pane_id")
        if pane_id_raw is not None:
            if not isinstance(pane_id_raw, str) or not pane_id_raw:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "pane_symbols 'pane_id' must be a non-empty string",
                )
                return True
            cached = self._get_cached_pane_result(pane_id_raw)
            if cached is not None:
                self._send_result(out, req_id, extract_pane_symbols_from_result(cached).to_dict())
                return True

        raw_lines = params.get("lines")
        if not isinstance(raw_lines, list):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "pane_symbols requires a cached 'pane_id' or 'lines' (list of strings or AsmLine objects)",
            )
            return True

        pre_truncated = len(raw_lines) > MAX_SYMBOL_LINES
        bounded_lines = raw_lines[:MAX_SYMBOL_LINES]
        if all(isinstance(item, str) for item in bounded_lines):
            symbols = extract_pane_symbols(bounded_lines, compiler_id=compiler_id)
        elif all(isinstance(item, Mapping) for item in bounded_lines):
            try:
                parsed_lines = tuple(AsmLine.from_dict(item) for item in bounded_lines)
            except ValueError as exc:
                self._send_error(out, req_id, ERR_INVALID_PARAMS, str(exc))
                return True
            symbols = extract_pane_symbols(parsed_lines, compiler_id=compiler_id)
        else:
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "pane_symbols 'lines' must be a list of strings or AsmLine objects",
            )
            return True

        if pre_truncated and not symbols.truncated:
            symbols = replace(symbols, truncated=True)
        self._send_result(out, req_id, symbols.to_dict())
        return True

    def _handle_rewrite_opt_level(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.opt_level import rewrite_opt_level, supports_opt_level

        compiler_id = params.get("compiler_id")
        if not isinstance(compiler_id, str) or not compiler_id.strip():
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "rewrite_opt_level requires a non-empty string 'compiler_id'",
            )
            return True
        raw_args = params.get("args")
        if (
            not isinstance(raw_args, list)
            or len(raw_args) > 1024
            or not all(isinstance(arg, str) and len(arg) <= MAX_OPT_ARG_CHARS for arg in raw_args)
        ):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "rewrite_opt_level requires 'args' as a list of up to 1024 strings "
                f"(each <= {MAX_OPT_ARG_CHARS} chars)",
            )
            return True
        level = params.get("level")
        if not isinstance(level, str):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "rewrite_opt_level requires string 'level'",
            )
            return True
        try:
            new_args = rewrite_opt_level(compiler_id, raw_args, level)
        except ValueError as exc:
            self._send_error(out, req_id, ERR_INVALID_PARAMS, str(exc))
            return True
        self._send_result(
            out,
            req_id,
            {
                "ok": True,
                "args": new_args,
                "changed": new_args != raw_args,
                "supported": supports_opt_level(compiler_id),
            },
        )
        return True

    def _handle_compile_matrix(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.config import load_user_matrix_presets
        from vice_core.matrix import (
            MAX_MATRIX_ENTRIES,
            MatrixEntrySpec,
            discover_versioned_toolchains,
            register_discovered_toolchains,
            run_compiler_matrix,
            select_default_matrix_compilers,
        )

        source_text = params.get("source_text")
        if not isinstance(source_text, str):
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "compile_matrix requires string 'source_text'"
            )
            return True
        raw_pane = params.get("pane_id")
        if raw_pane is not None and (not isinstance(raw_pane, str) or not raw_pane.strip()):
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "compile_matrix 'pane_id' must be non-empty str"
            )
            return True
        pane_id = (
            raw_pane.strip() if isinstance(raw_pane, str) else self._synthetic_pane_id("matrix")
        )
        raw_compilers = params.get("compilers")
        raw_extra = params.get("extra_args", [])
        if not isinstance(raw_extra, list) or not all(isinstance(a, str) for a in raw_extra):
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "compile_matrix 'extra_args' must be list of str"
            )
            return True
        extra_args = tuple(raw_extra)
        include_mca = _param_bool(params, "include_mca", False)
        demangle = _param_bool(params, "demangle", True)
        discover = _param_bool(params, "discover", False)

        timeout_ms = _param_int(params, "timeout_ms", 10_000, min_value=1)
        timeout_ms = min(timeout_ms, MAX_TIMEOUT_MS)
        syntax_raw = params.get("syntax", "intel")
        if syntax_raw not in ("intel", "att", "auto"):
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, f"Invalid syntax flavor: {syntax_raw!r}"
            )
            return True

        source_path_raw = params.get("source_path")
        source_path = source_path_raw if isinstance(source_path_raw, str) else None
        ft_raw = params.get("filetype")
        lang_raw = params.get("language")
        filetype = (
            ft_raw
            if isinstance(ft_raw, str) and ft_raw.strip()
            else (lang_raw if isinstance(lang_raw, str) and lang_raw.strip() else None)
        )

        preset_name = params.get("preset")
        explicit_entries: list[MatrixEntrySpec] | None = None
        selected_preset: str | None = None
        if raw_compilers is not None:
            if not isinstance(raw_compilers, list) or not raw_compilers:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "compile_matrix 'compilers' must be a non-empty list",
                )
                return True
            if len(raw_compilers) > MAX_MATRIX_ENTRIES:
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    f"compile_matrix exceeds maximum entries ({len(raw_compilers)} > {MAX_MATRIX_ENTRIES})",
                )
                return True
            parsed_entries: list[MatrixEntrySpec] = []
            for item in raw_compilers:
                if isinstance(item, str) and item.strip():
                    parsed_entries.append(
                        MatrixEntrySpec(compiler_id=item.strip(), extra_args=extra_args)
                    )
                elif isinstance(item, dict):
                    cid_raw = item.get("compiler_id")
                    if not isinstance(cid_raw, str) or not cid_raw.strip():
                        self._send_error(
                            out,
                            req_id,
                            ERR_INVALID_PARAMS,
                            "matrix entry 'compiler_id' must be a non-empty str",
                        )
                        return True
                    label_raw = item.get("label", "")
                    if not isinstance(label_raw, str):
                        self._send_error(
                            out,
                            req_id,
                            ERR_INVALID_PARAMS,
                            "matrix entry 'label' must be a str",
                        )
                        return True
                    i_args = item.get("extra_args", list(extra_args))
                    if not isinstance(i_args, list) or not all(isinstance(a, str) for a in i_args):
                        self._send_error(
                            out,
                            req_id,
                            ERR_INVALID_PARAMS,
                            "matrix entry extra_args must be list of str",
                        )
                        return True
                    parsed_entries.append(
                        MatrixEntrySpec(
                            compiler_id=cid_raw.strip(),
                            extra_args=tuple(i_args),
                            label=label_raw,
                        )
                    )
                else:
                    self._send_error(
                        out, req_id, ERR_INVALID_PARAMS, "Invalid entry in 'compilers'"
                    )
                    return True
            explicit_entries = parsed_entries
        elif preset_name is not None:
            if not isinstance(preset_name, str) or not preset_name.strip():
                self._send_error(
                    out,
                    req_id,
                    ERR_INVALID_PARAMS,
                    "compile_matrix 'preset' must be a non-empty str",
                )
                return True
            selected_preset = preset_name.strip()

        def _run(job: _ActiveJob) -> dict[str, Any]:
            if discover and not job.cancel_event.is_set():
                register_discovered_toolchains(self._registry, discover_versioned_toolchains())
            if job.cancel_event.is_set():
                return {}

            entries: list[MatrixEntrySpec]
            if explicit_entries is not None:
                entries = explicit_entries
            elif selected_preset is not None:
                import tomllib

                try:
                    presets = {p.name: p for p in load_user_matrix_presets()}
                except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
                    raise _ParamsError(f"Invalid compilers.toml: {exc}") from exc
                preset = presets.get(selected_preset)
                if preset is None:
                    raise _ParamsError(f"Unknown matrix preset: {selected_preset!r}")
                if len(preset.compilers) > MAX_MATRIX_ENTRIES:
                    raise _ParamsError(
                        f"compile_matrix preset exceeds maximum entries ({len(preset.compilers)} > {MAX_MATRIX_ENTRIES})"
                    )
                p_args = extra_args or preset.extra_args
                entries = [
                    MatrixEntrySpec(compiler_id=cid, extra_args=p_args) for cid in preset.compilers
                ]
            else:
                default_ids = select_default_matrix_compilers(
                    self._registry,
                    filetype=filetype,
                    source_path=source_path,
                )
                entries = [
                    MatrixEntrySpec(compiler_id=cid, extra_args=extra_args) for cid in default_ids
                ]

            report = run_compiler_matrix(
                source_text,
                entries,
                source_path=source_path,
                filetype=filetype,
                syntax=syntax_raw,
                demangle=demangle,
                include_mca=include_mca,
                timeout_ms=timeout_ms,
                registry=self._registry,
                trust_store=self._trust_store,
                cancel_event=job.cancel_event,
                on_process_start=job.attach_process,
            )
            return report.to_dict()

        self._spawn_job(out, req_id, pane_id, _run, "Matrix compilation cancelled")
        return True

    def _handle_git_snapshot(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.git_source import GitSourceError, read_file_at_git_ref

        source_path = params.get("source_path")
        if not isinstance(source_path, str) or not source_path.strip():
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "git_snapshot requires a non-empty 'source_path'"
            )
            return True
        ref_raw = params.get("ref", "HEAD")
        ref = ref_raw if isinstance(ref_raw, str) and ref_raw.strip() else "HEAD"
        demangle = _param_bool(params, "demangle", True)
        base_req_dict: dict[str, Any] = {
            "source_path": source_path,
            "filetype": params.get("filetype"),
            "compiler_id": params.get("compiler_id", "auto"),
            "extra_args": params.get("extra_args", []),
            "syntax": params.get("syntax", "intel"),
            "demangle": demangle,
            "cwd": params.get("cwd"),
        }
        # Validate request fields synchronously before spawning.
        try:
            CompileRequest.from_dict({"source_text": "", **base_req_dict})
        except ValueError as exc:
            self._send_error(out, req_id, ERR_INVALID_PARAMS, str(exc))
            return True

        def _run(job: _ActiveJob) -> dict[str, Any]:
            try:
                source_text, label = read_file_at_git_ref(
                    source_path,
                    ref,
                    cancel_event=job.cancel_event,
                    on_process_start=job.attach_process,
                )
            except GitSourceError as exc:
                return {"ok": False, "error": str(exc)}
            if job.cancel_event.is_set():
                return {}

            try:
                compile_req = CompileRequest.from_dict(
                    {"source_text": source_text, **base_req_dict}
                )
            except ValueError as exc:
                raise _ParamsError(str(exc)) from exc

            res = compile_source(
                compile_req,
                registry=self._registry,
                trust_store=self._trust_store,
                cancel_event=job.cancel_event,
                on_process_start=job.attach_process,
            )
            if not res.ok:
                return {
                    "ok": False,
                    "label": label,
                    "error": res.error_kind or "compile_error",
                    "raw_stderr": res.raw_stderr,
                }
            lines = [ln.text for ln in res.lines]
            insns = sum(1 for ln in res.lines if ln.kind == "instruction")
            return {
                "ok": True,
                "ref": ref,
                "label": label,
                "lines": lines,
                "instruction_count": insns,
                "line_count": len(lines),
            }

        self._spawn_job(
            out, req_id, self._synthetic_pane_id("git_snapshot"), _run, "Git snapshot cancelled"
        )
        return True

    def _handle_inspect_binary(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.binary_inspect import (
            BinaryInspectError,
            disassemble_binary_symbol,
            list_binary_symbols,
        )

        bin_path = params.get("path")
        if not isinstance(bin_path, str) or not bin_path.strip():
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "inspect_binary requires a non-empty 'path'"
            )
            return True
        sym_raw = params.get("symbol")
        symbol = sym_raw.strip() if isinstance(sym_raw, str) and sym_raw.strip() else None
        raw_syntax = params.get("syntax", "intel")
        if raw_syntax not in ("intel", "att", "auto"):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "inspect_binary 'syntax' must be 'intel', 'att', or 'auto'",
            )
            return True
        syntax = str(raw_syntax)
        demangle = _param_bool(params, "demangle", True)
        debug_lines = _param_bool(params, "debug_lines", True)
        max_lines = _param_int(
            params, "max_lines", 10_000, min_value=100, max_value=50_000, clamp=True
        )
        src_path_raw = params.get("source_path")
        if src_path_raw is not None and not isinstance(src_path_raw, str):
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "inspect_binary 'source_path' must be a string"
            )
            return True
        ws_root_raw = params.get("workspace_root")
        if ws_root_raw is not None and not isinstance(ws_root_raw, str):
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "inspect_binary 'workspace_root' must be a string"
            )
            return True
        source_path = (src_path_raw.strip() or None) if src_path_raw is not None else None
        workspace_root = (ws_root_raw.strip() or None) if ws_root_raw is not None else None

        def _run(job: _ActiveJob) -> dict[str, Any]:
            try:
                if symbol is None:
                    res = list_binary_symbols(
                        bin_path,
                        demangle=demangle,
                        cancel_event=job.cancel_event,
                        on_process_start=job.attach_process,
                    )
                else:
                    res = disassemble_binary_symbol(
                        bin_path,
                        symbol,
                        syntax=syntax,
                        demangle=demangle,
                        max_lines=max_lines,
                        source_path=source_path,
                        workspace_root=workspace_root,
                        debug_lines=debug_lines,
                        cancel_event=job.cancel_event,
                        on_process_start=job.attach_process,
                    )
            except BinaryInspectError as exc:
                raise _ParamsError(str(exc)) from exc
            return res.to_dict()

        self._spawn_job(
            out,
            req_id,
            self._synthetic_pane_id("inspect_binary"),
            _run,
            "Binary inspection cancelled",
        )
        return True

    def _handle_profile_overlay(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.binary_inspect import BinaryInspectError, disassemble_binary_symbol
        from vice_core.profile import ProfileSecurityError, load_profile_file, map_profile_samples

        raw_path = params.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "profile_overlay requires a non-empty 'path'"
            )
            return True
        raw_ws = params.get("workspace_root")
        if raw_ws is not None and (not isinstance(raw_ws, str) or not raw_ws.strip()):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "profile_overlay 'workspace_root' must be a non-empty string",
            )
            return True
        ws_root = raw_ws.strip() if isinstance(raw_ws, str) else str(Path.cwd())
        sym_raw = params.get("symbol")
        if sym_raw is not None and not isinstance(sym_raw, str):
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "profile_overlay 'symbol' must be a string"
            )
            return True
        symbol = sym_raw.strip() if isinstance(sym_raw, str) and sym_raw.strip() else None
        bin_raw = params.get("binary_path")
        if bin_raw is not None and not isinstance(bin_raw, str):
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "profile_overlay 'binary_path' must be a string"
            )
            return True
        top_n = min(_param_int(params, "top_n", 25, min_value=1), 200)
        fmt_raw = params.get("format", "auto")
        if fmt_raw not in ("auto", "perf_script", "perf_annotate", "csv"):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "profile_overlay 'format' must be 'auto', 'perf_script', 'perf_annotate', or 'csv'",
            )
            return True
        profile_path = raw_path.strip()
        binary_path = bin_raw.strip() if isinstance(bin_raw, str) and bin_raw.strip() else None

        def _run(job: _ActiveJob) -> dict[str, Any]:
            try:
                parsed_prof = load_profile_file(
                    profile_path,
                    workspace_root=ws_root,
                    fmt=fmt_raw,
                    cancel_event=job.cancel_event,
                    on_process_start=job.attach_process,
                )
            except (ProfileSecurityError, ValueError) as exc:
                raise _ParamsError(str(exc)) from exc
            if job.cancel_event.is_set():
                return {}

            asm_lines: tuple[AsmLine, ...] = ()
            files: tuple[str, ...] = ()
            if binary_path is not None:
                # Confine optional binary_path to workspace_root as well.
                bin_candidate = Path(binary_path)
                if not bin_candidate.is_absolute():
                    bin_candidate = Path(ws_root) / bin_candidate
                try:
                    bin_resolved = bin_candidate.resolve()
                    bin_resolved.relative_to(Path(ws_root).resolve())
                except ValueError as exc:
                    raise _ParamsError(
                        "profile_overlay 'binary_path' escapes workspace root"
                    ) from exc
                try:
                    dis = disassemble_binary_symbol(
                        bin_resolved,
                        symbol or "*",
                        workspace_root=ws_root,
                        confine_root=ws_root,
                        cancel_event=job.cancel_event,
                        on_process_start=job.attach_process,
                    )
                    if dis.ok:
                        asm_lines = dis.lines
                        files = dis.files
                except BinaryInspectError as exc:
                    raise _ParamsError(str(exc)) from exc
                if job.cancel_event.is_set():
                    return {}

            report = map_profile_samples(
                parsed_prof,
                asm_lines=asm_lines,
                files=files,
                symbol_filter=symbol,
                top_n=top_n,
            )
            return report.to_dict()

        self._spawn_job(
            out,
            req_id,
            self._synthetic_pane_id("profile_overlay"),
            _run,
            "Profile overlay cancelled",
        )
        return True

    def _handle_size_report(
        self, out: BinaryIO, req_id: int | str | None, params: Mapping[str, Any]
    ) -> bool:
        from vice_core.binary_size import BinarySizeError, analyze_binary_size

        raw_path = params.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            self._send_error(
                out, req_id, ERR_INVALID_PARAMS, "size_report requires a non-empty 'path'"
            )
            return True
        raw_ws = params.get("workspace_root")
        if raw_ws is not None and (not isinstance(raw_ws, str) or not raw_ws.strip()):
            self._send_error(
                out,
                req_id,
                ERR_INVALID_PARAMS,
                "size_report 'workspace_root' must be non-empty str",
            )
            return True
        ws_root = raw_ws.strip() if isinstance(raw_ws, str) else str(Path.cwd())
        demangle = _param_bool(params, "demangle", True)
        alloc_only = _param_bool(params, "alloc_only", False)
        bin_path = raw_path.strip()

        def _run(job: _ActiveJob) -> dict[str, Any]:
            try:
                report = analyze_binary_size(
                    bin_path,
                    workspace_root=ws_root,
                    demangle=demangle,
                    alloc_only=alloc_only,
                    cancel_event=job.cancel_event,
                    on_process_start=job.attach_process,
                )
            except BinarySizeError as exc:
                raise _ParamsError(str(exc)) from exc
            return report.to_dict()

        self._spawn_job(
            out,
            req_id,
            self._synthetic_pane_id("size_report"),
            _run,
            "Binary size report cancelled",
        )
        return True

    def _handle_shutdown(
        self, out: BinaryIO, req_id: int | str | None, _params: Mapping[str, Any]
    ) -> bool:
        self._cancel_all()
        self._shutdown.set()
        self._send_result(out, req_id, {"ok": True})
        return False

    def _dispatch(
        self,
        method: str,
        req_id: int | str | None,
        params_raw: Mapping[str, Any],
        out: BinaryIO,
    ) -> bool:
        """Route one validated request. Returns False when the server should stop."""
        handler = self._handlers.get(method)
        if handler is None:
            self._send_error(out, req_id, ERR_METHOD_NOT_FOUND, f"Unknown method: {method!r}")
            return True
        return handler(out, req_id, params_raw)

    def serve(self, inp: BinaryIO, out: BinaryIO) -> int:
        """Read NDJSON requests until EOF or ``shutdown``, waiting cleanly for workers."""
        try:
            while not self._shutdown.is_set():
                raw_line = inp.readline(MAX_RPC_LINE_BYTES + 1)
                if not raw_line:
                    break
                if len(raw_line) > MAX_RPC_LINE_BYTES and not raw_line.endswith(b"\n"):
                    # Drain remainder of oversized line cleanly.
                    while True:
                        chunk = inp.readline(65536)
                        if not chunk or chunk.endswith(b"\n"):
                            break
                    self._send_error(
                        out,
                        None,
                        ERR_INVALID_REQUEST,
                        f"JSON-RPC request exceeds limit ({MAX_RPC_LINE_BYTES} bytes)",
                    )
                    continue
                should_continue = self.handle_line(raw_line, out)
                if not should_continue:
                    break
        finally:
            self._cancel_all()
            with self._jobs_lock:
                threads = list(self._threads)
                finishing = set(self._finishing_threads)
            # One shared deadline per class of job (not N sequential per-thread
            # timeouts): cancelled jobs get a short budget, finish_on_shutdown
            # jobs a longer one so their replies are still delivered.
            start = time.monotonic()
            for thread in threads:
                budget = (
                    SHUTDOWN_FINISH_DEADLINE_S if thread in finishing else SHUTDOWN_JOIN_DEADLINE_S
                )
                remaining = start + budget - time.monotonic()
                if remaining <= 0:
                    continue
                thread.join(timeout=remaining)
        return 0

    def serve_stdio(self) -> int:
        """Serve NDJSON JSON-RPC 2.0 on process binary ``stdin``/``stdout``."""
        return self.serve(sys.stdin.buffer, sys.stdout.buffer)
