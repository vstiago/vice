"""compile_commands.json lookup: large DBs, multi-build-dir search and fast-path cache (#175)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from vice_core import compile_db
from vice_core.compile_db import (
    CompileDbTooLargeError,
    clear_compile_db_cache,
    lookup_compile_flags,
)
from vice_core.config import WorkspaceTrustStore
from vice_core.registry import CompilerRegistry, compile_source
from vice_core.schema import CompileRequest


def _entry(directory: Path, src: Path, *flags: str) -> dict[str, Any]:
    return {
        "directory": str(directory),
        "file": str(src),
        "arguments": ["clang++", *flags, "-c", str(src)],
    }


@pytest.fixture(autouse=True)
def _clean_cache() -> Any:
    clear_compile_db_cache()
    yield
    clear_compile_db_cache()


def _repo(tmp_path: Path) -> tuple[Path, Path, WorkspaceTrustStore]:
    repo = tmp_path / "repo"
    repo.mkdir()
    src = repo / "app.cpp"
    src.write_text("int f() { return 1; }\n", encoding="utf-8")
    return repo, src, WorkspaceTrustStore(tmp_path / "state" / "trust.json")


def test_large_20mb_db_is_trusted_and_used(tmp_path: Path) -> None:
    repo, src, store = _repo(tmp_path)
    filler = [_entry(repo, repo / f"gen_{i}.cpp", "-DFILLER=" + "x" * 200) for i in range(70_000)]
    filler.append(_entry(repo, src, "-DBIG_DB=1"))
    db = repo / "compile_commands.json"
    db.write_text(json.dumps(filler), encoding="utf-8")
    assert db.stat().st_size > 20 * 1024 * 1024
    store.trust(db)

    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert untrusted is None
    assert match is not None
    assert "-DBIG_DB=1" in match.args


def test_db_over_cap_raises_distinct_too_large_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, src, store = _repo(tmp_path)
    db = repo / "compile_commands.json"
    db.write_text(json.dumps([_entry(repo, src, "-DX=1")]), encoding="utf-8")
    store.trust(db)
    monkeypatch.setattr(compile_db, "MAX_DB_BYTES", 16)
    with pytest.raises(CompileDbTooLargeError, match="too large"):
        lookup_compile_flags(src, trust_store=store)


def test_too_large_db_surfaces_distinct_compile_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, src, store = _repo(tmp_path)
    db = repo / "compile_commands.json"
    db.write_text(json.dumps([_entry(repo, src, "-DX=1")]), encoding="utf-8")
    store.trust(db)
    monkeypatch.setattr(compile_db, "MAX_DB_BYTES", 16)
    res = compile_source(
        CompileRequest(source_text="int f(){return 0;}", source_path=str(src), compiler_id="nope"),
        registry=CompilerRegistry(load_defaults=False),
        trust_store=store,
    )
    messages = [d.message for d in res.diagnostics]
    assert any("Oversized compile_commands.json" in m for m in messages), messages


def test_entry_only_in_second_build_dir_is_found(tmp_path: Path) -> None:
    repo, src, store = _repo(tmp_path)
    other = repo / "other.cpp"
    first = repo / "build" / "compile_commands.json"
    second = repo / "build-release" / "compile_commands.json"
    for db, entry in (
        (first, _entry(repo, other, "-DFIRST")),
        (second, _entry(repo, src, "-DSECOND")),
    ):
        db.parent.mkdir()
        db.write_text(json.dumps([entry]), encoding="utf-8")
        store.trust(db)

    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert untrusted is None
    assert match is not None
    assert "-DSECOND" in match.args
    assert match.db_path == second


def test_untrusted_first_db_reported_only_when_no_trusted_match(tmp_path: Path) -> None:
    repo, src, store = _repo(tmp_path)
    first = repo / "build" / "compile_commands.json"
    second = repo / "build-release" / "compile_commands.json"
    for db in (first, second):
        db.parent.mkdir()
        db.write_text(json.dumps([_entry(repo, src, f"-D{db.parent.name.upper()}")]), "utf-8")

    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert match is None
    assert untrusted == first.resolve()

    store.trust(second)
    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert untrusted is None
    assert match is not None
    assert match.db_path == second


def test_second_lookup_does_not_rehash_or_reread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, src, store = _repo(tmp_path)
    db = repo / "compile_commands.json"
    db.write_text(json.dumps([_entry(repo, src, "-DCACHED")]), encoding="utf-8")
    store.trust(db)

    reads: list[Path] = []
    real_read = store.read_trusted_bytes

    def _counting_read(path: Path, **kwargs: Any) -> bytes | None:
        reads.append(path)
        return real_read(path, **kwargs)

    monkeypatch.setattr(store, "read_trusted_bytes", _counting_read)
    for _ in range(3):
        match, _untrusted = lookup_compile_flags(src, trust_store=store)
        assert match is not None and "-DCACHED" in match.args
    assert len(reads) == 1

    # Rewriting the file (new size/mtime) invalidates the fast path and trust.
    db.write_text(json.dumps([_entry(repo, src, "-DCHANGED_CONTENT")]), encoding="utf-8")
    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert match is None
    assert untrusted == db.resolve()


def test_revoked_trust_is_honoured_on_fast_path(tmp_path: Path) -> None:
    repo, src, store = _repo(tmp_path)
    db = repo / "compile_commands.json"
    db.write_text(json.dumps([_entry(repo, src, "-DX")]), encoding="utf-8")
    store.trust(db)
    assert lookup_compile_flags(src, trust_store=store)[0] is not None
    store.revoke(db)
    match, untrusted = lookup_compile_flags(src, trust_store=store)
    assert match is None
    assert untrusted == db.resolve()


def test_relative_entry_paths_match_lexically(tmp_path: Path) -> None:
    repo, src, store = _repo(tmp_path)
    build = repo / "build"
    build.mkdir()
    db = build / "compile_commands.json"
    rel = os.path.join("..", "sub", "..", "app.cpp")
    db.write_text(
        json.dumps([{"directory": str(build), "file": rel, "arguments": ["cc", "-DREL", rel]}]),
        encoding="utf-8",
    )
    store.trust(db)
    match, _ = lookup_compile_flags(src, trust_store=store)
    assert match is not None
    assert "-DREL" in match.args
