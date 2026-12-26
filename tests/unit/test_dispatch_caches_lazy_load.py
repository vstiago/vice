"""Unit tests for lazy adapter loading, bounded caches/locks, MCP dispatch & opt_pipeline (#351)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from vice_core import compile_db, config
from vice_core.config import WorkspaceTrustStore
from vice_core.mcp_server import TOOLS_SPEC, McpServer
from vice_core.opt_pipeline import _build_opt_pipeline_result
from vice_core.registry import CompilerRegistry
from vice_core.runner import RunResult


def test_registry_lazy_loads_builtin_adapters_in_fresh_subprocess() -> None:
    src_root = Path(__file__).resolve().parents[2] / "src"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(src_root)
    script = (
        "import json, sys\n"
        "from vice_core.registry import CompilerRegistry\n"
        "reg = CompilerRegistry(load_plugins=False)\n"
        "after_init = sorted(m for m in sys.modules if m.startswith('vice_core.adapters.'))\n"
        "py = reg.resolve('auto', filetype='python', source_path='a.py')\n"
        "after_py = sorted(m for m in sys.modules if m.startswith('vice_core.adapters.'))\n"
        "all_ids = [a.id for a in reg.all_adapters()]\n"
        "after_all = sorted(m for m in sys.modules if m.startswith('vice_core.adapters.'))\n"
        "print(json.dumps({"
        "'after_init': after_init, "
        "'py_id': py.id if py else None, "
        "'after_py': after_py, "
        "'all_count': len(all_ids), "
        "'after_all_count': len(after_all)"
        "}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=env,
        check=True,
        timeout=15.0,
    )
    data = json.loads(proc.stdout.strip())
    assert data["after_init"] == ["vice_core.adapters.base"]
    assert data["py_id"] == "python-dis"
    assert "vice_core.adapters.python_dis" in data["after_py"]
    assert "vice_core.adapters.c_cpp" not in data["after_py"]
    assert "vice_core.adapters.rust" not in data["after_py"]
    assert "vice_core.adapters.cuda" not in data["after_py"]
    assert data["all_count"] >= 28
    assert data["after_all_count"] >= 20


def test_registry_register_overrides_lazy_builtin_and_preserves_order(tmp_path: Path) -> None:
    reg = CompilerRegistry(user_config_path=tmp_path / "none.toml", load_plugins=False)

    class _FakeClang:
        id = "clang"
        name = "Fake Clang"
        languages = ("c", "cpp")

        def detect(self) -> Any:
            return None

    fake = _FakeClang()
    reg.register(fake)  # type: ignore[arg-type]
    assert reg.get("clang") is fake
    assert reg.get("clang++") is fake
    assert [a.id for a in reg.all_adapters()][:2] == ["clang", "gcc"]


def test_compile_db_cache_lru_entry_and_byte_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    compile_db.clear_compile_db_cache()
    store = WorkspaceTrustStore(tmp_path / "trust.json")

    # (a) Entry-count LRU eviction (no cliff .clear()).
    monkeypatch.setattr(compile_db, "MAX_DB_CACHE_ENTRIES", 2)
    monkeypatch.setattr(compile_db, "MAX_DB_CACHE_BYTES", 1024 * 1024)

    dbs: list[Path] = []
    for idx in range(3):
        d = tmp_path / f"proj_{idx}"
        d.mkdir()
        db = d / "compile_commands.json"
        src = d / "a.c"
        src.write_text("int f(){return 0;}\n", encoding="utf-8")
        db.write_text(
            json.dumps(
                [{"directory": str(d), "file": str(src), "arguments": ["cc", "-O2", str(src)]}]
            ),
            encoding="utf-8",
        )
        store.trust(db)
        dbs.append(db)

    compile_db._load_trusted_index(dbs[0], store)
    compile_db._load_trusted_index(dbs[1], store)
    # Touch db[0] so db[1] becomes least-recently-used.
    compile_db._load_trusted_index(dbs[0], store)
    compile_db._load_trusted_index(dbs[2], store)

    keys = list(compile_db._DB_CACHE.keys())
    assert len(keys) == 2
    assert config.canonical_key(dbs[0]) in keys
    assert config.canonical_key(dbs[2]) in keys
    assert config.canonical_key(dbs[1]) not in keys

    # (b) Byte-budget LRU eviction.
    compile_db.clear_compile_db_cache()
    sz0 = dbs[0].stat().st_size
    sz2 = dbs[2].stat().st_size
    budget = sz0 + sz2
    monkeypatch.setattr(compile_db, "MAX_DB_CACHE_ENTRIES", 64)
    monkeypatch.setattr(compile_db, "MAX_DB_CACHE_BYTES", budget)

    compile_db._load_trusted_index(dbs[0], store)
    compile_db._load_trusted_index(dbs[1], store)
    # Adding db[2] exceeds budget -> evicts oldest (db[0]), keeping db[1] and db[2] if they fit.
    compile_db._load_trusted_index(dbs[2], store)
    assert budget >= compile_db._DB_CACHE_BYTES
    assert config.canonical_key(dbs[2]) in compile_db._DB_CACHE
    assert config.canonical_key(dbs[0]) not in compile_db._DB_CACHE
    compile_db.clear_compile_db_cache()


def test_config_process_locks_bounded_and_concurrent_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config, "MAX_PROCESS_LOCKS", 4)
    with config._PROCESS_LOCKS_GUARD:
        config._PROCESS_LOCKS.clear()

    hot = tmp_path / "hot.lock"
    entered = threading.Event()
    release = threading.Event()
    overlap_seen = threading.Event()
    holder_active = threading.Event()

    def hold_hot() -> None:
        with config._process_lock_for(hot):
            entered.set()
            holder_active.set()
            release.wait(timeout=5.0)
            holder_active.clear()

    def contend_hot() -> None:
        with config._process_lock_for(hot):
            if holder_active.is_set():
                overlap_seen.set()

    t1 = threading.Thread(target=hold_hot)
    t1.start()
    assert entered.wait(timeout=2.0)

    # Churn through many other lock paths while hot is held.
    for i in range(12):
        with config._process_lock_for(tmp_path / f"other_{i}.lock"):
            pass

    # Concurrent waiter for hot MUST share the exact same lock (no overlap).
    t2 = threading.Thread(target=contend_hot)
    t2.start()
    time.sleep(0.05)
    assert not overlap_seen.is_set()
    release.set()
    t1.join(timeout=2.0)
    t2.join(timeout=2.0)

    assert not overlap_seen.is_set()
    with config._PROCESS_LOCKS_GUARD:
        assert len(config._PROCESS_LOCKS) <= config.MAX_PROCESS_LOCKS


def test_mcp_dispatch_table_covers_all_tools_and_rejects_unknown(tmp_path: Path) -> None:
    srv = McpServer(
        registry=CompilerRegistry(load_defaults=False),
        trust_store=WorkspaceTrustStore(tmp_path / "trust.json"),
        workspace_root=tmp_path,
    )
    spec_names = {tool["name"] for tool in TOOLS_SPEC}
    assert set(srv._tool_handlers.keys()) == spec_names
    with pytest.raises(KeyError, match="Unknown MCP tool"):
        srv._call_tool("does_not_exist", {})


def test_opt_pipeline_shared_result_mapping_edge_cases() -> None:
    common: dict[str, Any] = {
        "exe": "clang",
        "combined_args": ["-O2"],
        "changed_only": True,
        "strip_metadata": True,
        "demangle": True,
        "max_passes": 50,
        "timeout_ms": 5000,
        "cancelled_error": "Optimization pass dump cancelled.",
        "timeout_label": "Optimization pass dump",
        "driver_label": "Clang",
        "empty_error": "No passes captured.",
    }

    r_nf = _build_opt_pipeline_result(
        RunResult(exit_code=127, stdout="", stderr="", raw_bytes=0, not_found=True), **common
    )
    assert not r_nf.ok and "Compiler not found" in (r_nf.error or "")

    r_cancel = _build_opt_pipeline_result(
        RunResult(exit_code=-1, stdout="", stderr="", raw_bytes=0, cancelled=True), **common
    )
    assert not r_cancel.ok and r_cancel.error == "Optimization pass dump cancelled."

    r_to = _build_opt_pipeline_result(
        RunResult(exit_code=-1, stdout="", stderr="", raw_bytes=0, timed_out=True), **common
    )
    assert not r_to.ok and "timed out after 5000 ms" in (r_to.error or "")

    r_err = _build_opt_pipeline_result(
        RunResult(exit_code=1, stdout="", stderr="", raw_bytes=0), **common
    )
    assert not r_err.ok and r_err.error == "Clang exited with status 1"

    r_empty = _build_opt_pipeline_result(
        RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0), **common
    )
    assert not r_empty.ok and r_empty.error == "No passes captured."

    ir_dump = (
        "; *** IR Dump After InstCombinePass on [module] ***\n"
        "define i32 @f() {\n  ret i32 1\n}\n"
        "; *** IR Dump After SimplifyCFGPass on [module] ***\n"
        "define i32 @f() {\n  ret i32 2\n}\n"
    )
    r_ok = _build_opt_pipeline_result(
        RunResult(exit_code=0, stdout="", stderr=ir_dump, raw_bytes=len(ir_dump)), **common
    )
    assert r_ok.ok and len(r_ok.passes) == 2 and r_ok.error is None


def test_zero_type_ignore_comments_in_src() -> None:
    src_root = Path(__file__).resolve().parents[2] / "src"
    pattern = re.compile(r"type:\s*ignore")
    hits: list[str] = []
    for path in sorted(src_root.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                hits.append(f"{path.relative_to(src_root)}:{lineno}: {line.strip()}")
    assert hits == [], f"Unexpected type: ignore in src/: {hits}"
