"""Unit tests for #343 security hardening (sandbox, isolation, symlinks, budgets, CI pinning)."""

from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from vice_core import _fs, _md, compile_db, git_source, runner
from vice_core.adapters import go as go_mod
from vice_core.adapters import luajit as luajit_mod
from vice_core.adapters import msvc as msvc_mod
from vice_core.adapters import python_ast as py_ast_adapter
from vice_core.adapters import python_dis as py_dis_adapter
from vice_core.adapters.sqlite_vdbe import (
    SqliteVdbeAdapter,
    _explain_sql,
    _make_authorizer,
    _sandboxed_connection,
    explain_sql_to_vdbe,
)
from vice_core.binary_size import (
    SectionSize,
    SizeDelta,
    SizeDiffReport,
    SizeReport,
    SymbolSize,
    format_size_diff_markdown,
    format_size_markdown,
)
from vice_core.codegen_diff import CodegenDiffResult, CodegenMetrics, format_markdown_report
from vice_core.config import SecurityBoundaryError, WorkspaceTrustStore
from vice_core.parsers.python_ast import format_python_ast_to_text
from vice_core.parsers.python_dis import disassemble_python_to_text
from vice_core.schema import CommandSpec, CompileRequest


class TestSqlitePhaseAuthorizerAndCaps:
    def test_standard_ddl_lifecycle_allowed(self) -> None:
        sql = "\n".join(
            [
                "CREATE TABLE t(id INTEGER PRIMARY KEY, x INT CHECK (x > 0), y TEXT DEFAULT 'a');",
                "CREATE TEMP TABLE tt(id INT);",
                "CREATE INDEX idx_t ON t(x);",
                "CREATE VIEW v AS SELECT id, x FROM t WHERE x > 1;",
                "CREATE TABLE log(id INT);",
                "CREATE TRIGGER tr AFTER INSERT ON t BEGIN INSERT INTO log VALUES (NEW.id); END;",
                "ALTER TABLE t ADD COLUMN z INT;",
                "ALTER TABLE t RENAME COLUMN z TO w;",
                "ALTER TABLE t RENAME TO t2;",
                "DROP TRIGGER tr;",
                "DROP VIEW v;",
                "DROP INDEX idx_t;",
                "DROP TABLE t2;",
                "DROP TABLE log;",
                "DROP TABLE tt;",
            ]
        )
        ok, out, err = explain_sql_to_vdbe(sql)
        assert ok, err
        assert "schema@L1:" in out

    def test_phase_authorizer_denies_disallowed_actions(self) -> None:
        ddl_auth = _make_authorizer(["create"])
        assert ddl_auth(sqlite3.SQLITE_SELECT, None, None, None, None) == sqlite3.SQLITE_DENY
        assert (
            ddl_auth(sqlite3.SQLITE_INSERT, "user_table", None, "main", None) == sqlite3.SQLITE_DENY
        )
        assert (
            ddl_auth(sqlite3.SQLITE_UPDATE, "user_table", "x", "main", None) == sqlite3.SQLITE_DENY
        )
        assert (
            ddl_auth(sqlite3.SQLITE_INSERT, "sqlite_master", None, "main", None)
            == sqlite3.SQLITE_OK
        )
        assert ddl_auth(sqlite3.SQLITE_PRAGMA, "user_version", None, None, None) == (
            sqlite3.SQLITE_DENY
        )
        assert ddl_auth(sqlite3.SQLITE_ATTACH, "other.db", None, None, None) == sqlite3.SQLITE_DENY
        assert ddl_auth(sqlite3.SQLITE_FUNCTION, None, "load_extension", None, None) == (
            sqlite3.SQLITE_DENY
        )
        create_vtable = getattr(sqlite3, "SQLITE_CREATE_VTABLE", 29)
        assert ddl_auth(create_vtable, "vt", "mod", "main", None) == sqlite3.SQLITE_DENY

        exp_auth = _make_authorizer(["explain"])
        assert exp_auth(create_vtable, "vt", "mod", "main", None) == sqlite3.SQLITE_DENY
        assert exp_auth(sqlite3.SQLITE_DETACH, "other", None, None, None) == sqlite3.SQLITE_DENY
        assert exp_auth(sqlite3.SQLITE_FUNCTION, None, "abs", None, None) == sqlite3.SQLITE_OK

        # Verify virtual-table creation is blocked on a live sandboxed connection.
        conn = _sandboxed_connection(None, None, [], phase=["create"])
        try:
            with pytest.raises(sqlite3.DatabaseError):
                conn.execute("CREATE VIRTUAL TABLE vt USING fts5(x)")
        finally:
            conn.close()

    def test_sqlite_source_and_output_caps(self) -> None:
        ok, _out, err, _abort, _trunc = _explain_sql(
            "SELECT 1;\n" * 50,
            max_source_bytes=120,
        )
        assert not ok
        assert "safety limit" in err

        # Query whose EXPLAIN output exceeds max_output_bytes sets truncated=True.
        adapter = SqliteVdbeAdapter()
        req_trunc = CompileRequest(
            source_text="CREATE TABLE t(a, b, c);\nSELECT a, b, c FROM t WHERE a = 1 AND b = 2;\n",
            filetype="sql",
            max_output_bytes=220,
        )
        res_trunc = adapter.execute(req_trunc, adapter.build_command(req_trunc))
        assert res_trunc.exit_code == 0
        assert res_trunc.truncated is True


class TestAdapterIsolation:
    def test_go_execute_isolates_object_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: list[CommandSpec] = []
        seen_hooks: list[bool] = []

        def _fake_run(spec: CommandSpec, _src: str, **kwargs: Any) -> runner.RunResult:
            captured.append(spec)
            seen_hooks.append(
                kwargs.get("cancel_event") is not None
                and kwargs.get("on_process_start") is not None
            )
            return runner.RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

        monkeypatch.setattr(go_mod, "run_command_spec", _fake_run)
        adapter = go_mod.GoAdapter(executable_override="go")
        req = CompileRequest(
            source_text="package p\nfunc F() int { return 1 }\n",
            source_path=str(tmp_path / "f.go"),
            filetype="go",
        )
        spec = adapter.build_command(req)
        adapter.execute(
            req,
            spec,
            cancel_event=threading.Event(),
            on_process_start=lambda _p: None,
        )
        assert len(captured) == 1
        out_spec = captured[0]
        assert out_spec.output_mode == "stdout"
        assert "-o" in out_spec.argv
        obj_path = Path(out_spec.argv[out_spec.argv.index("-o") + 1])
        assert obj_path.name == "source.o"
        assert obj_path.parent != tmp_path
        assert out_spec.template_indices is not None
        assert out_spec.argv[out_spec.template_indices[0]] == "{input}"
        assert seen_hooks == [True]

    def test_msvc_execute_isolates_object_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: list[CommandSpec] = []
        seen_hooks: list[bool] = []

        def _fake_run(spec: CommandSpec, _src: str, **kwargs: Any) -> runner.RunResult:
            captured.append(spec)
            seen_hooks.append(
                kwargs.get("cancel_event") is not None
                and kwargs.get("on_process_start") is not None
            )
            return runner.RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

        monkeypatch.setattr(msvc_mod, "run_command_spec", _fake_run)
        adapter = msvc_mod.MsvcAdapter(executable_override="cl.exe")
        req = CompileRequest(
            source_text="int f(void) { return 1; }\n",
            source_path=str(tmp_path / "f.c"),
            filetype="c",
        )
        spec = adapter.build_command(req)
        adapter.execute(
            req,
            spec,
            cancel_event=threading.Event(),
            on_process_start=lambda _p: None,
        )
        assert len(captured) == 1
        out_spec = captured[0]
        assert out_spec.output_mode == "file"
        fo_args = [a for a in out_spec.argv if a.startswith("/Fo")]
        assert len(fo_args) == 1
        obj_path = Path(fo_args[0][3:])
        assert obj_path.name == "source.obj"
        assert obj_path.parent != tmp_path
        assert out_spec.template_indices is not None
        assert [out_spec.argv[i] for i in out_spec.template_indices] == ["/Fa{output}", "{input}"]
        assert seen_hooks == [True]

    def test_luajit_passes_e_flag_and_clears_init_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: list[CommandSpec] = []

        def _fake_run(spec: CommandSpec, _src: str, **_kwargs: Any) -> runner.RunResult:
            captured.append(spec)
            return runner.RunResult(exit_code=0, stdout="", stderr="", raw_bytes=0)

        monkeypatch.setattr(luajit_mod, "run_command_spec", _fake_run)
        adapter = luajit_mod.LuaJitAdapter(executable_override="luajit")
        req = CompileRequest(source_text="return 1\n", filetype="lua")
        spec = adapter.build_command(req)
        assert "-E" in spec.argv
        assert spec.env == {"LUA_INIT": "", "LUA_INIT_5_1": ""}

        adapter.execute(req, spec)
        assert len(captured) == 1
        assert "-E" in captured[0].argv
        assert captured[0].env == {"LUA_INIT": "", "LUA_INIT_5_1": ""}


class TestTrustAndCompileDbHardening:
    def test_trust_uses_single_fd_and_rejects_symlinks_and_dirs(self, tmp_path: Path) -> None:
        store = WorkspaceTrustStore(store_path=tmp_path / "trust.json")
        real_file = tmp_path / ".vice.toml"
        real_file.write_text('default_compiler = "clang"\n', encoding="utf-8")
        digest = store.trust(real_file)
        assert len(digest) == 64

        with pytest.raises(FileNotFoundError):
            store.trust(tmp_path / "missing.toml")

        subdir = tmp_path / "subdir"
        subdir.mkdir()
        with pytest.raises(SecurityBoundaryError):
            store.trust(subdir)

        link = tmp_path / "link.toml"
        try:
            link.symlink_to(real_file)
        except OSError:
            pytest.skip("symlinks unavailable on this platform")
        with pytest.raises(SecurityBoundaryError, match="symlink"):
            store.trust(link)

        with pytest.raises(_fs.PathConfinementError) as exc_info:
            _fs.sha256_regular_file_nofollow(real_file, max_bytes=4)
        assert exc_info.value.reason == "too_large"

    def test_compile_db_rejects_symlinked_build_subdirs(self, tmp_path: Path) -> None:
        proj = tmp_path / "proj"
        proj.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "compile_commands.json").write_text("[]", encoding="utf-8")
        outside_cfg = outside / "cfg"
        outside_cfg.mkdir()
        (outside_cfg / "compile_commands.json").write_text("[]", encoding="utf-8")

        real_build = proj / "build-release"
        real_build.mkdir()
        real_db = real_build / "compile_commands.json"
        real_db.write_text("[]", encoding="utf-8")

        out_build = proj / "out" / "build"
        out_build.mkdir(parents=True)

        try:
            (proj / "build").symlink_to(outside)
            (out_build / "linked-cfg").symlink_to(outside_cfg)
        except OSError:
            pytest.skip("symlinks unavailable on this platform")

        found = compile_db.find_all_compile_commands(proj)
        assert real_db.resolve() in [p.resolve() for p in found]
        assert not any(
            p.name == "compile_commands.json" and p.parent.name == "build" for p in found
        )
        assert not any(p.parent.name == "linked-cfg" for p in found)

        # compile_db_rsp_roots resolves db_path before computing roots.
        roots = compile_db.compile_db_rsp_roots(proj / "build" / "compile_commands.json")
        assert outside.resolve() in roots


class TestGitPythonAndMarkdownHardening:
    def test_git_source_disables_fsmonitor_and_textconv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        src = tmp_path / "main.c"
        src.write_text("int main(void){return 0;}\n", encoding="utf-8")
        seen: list[list[str]] = []

        def _fake_run(argv: list[str], **_k: Any) -> runner.CapturedRun:
            seen.append(list(argv))
            if "rev-parse" in argv:
                return runner.CapturedRun(
                    exit_code=0,
                    stdout_bytes=str(tmp_path).encode("utf-8"),
                    stderr_bytes=b"",
                )
            return runner.CapturedRun(
                exit_code=0,
                stdout_bytes=b"int main(void){return 0;}\n",
                stderr_bytes=b"",
            )

        monkeypatch.setattr(git_source.shutil, "which", lambda _name: "git")
        monkeypatch.setattr(git_source, "run_captured_subprocess", _fake_run)

        text, label = git_source.read_file_at_git_ref(src, "HEAD")
        assert "return 0" in text and label == "git:HEAD"
        assert len(seen) == 2
        for argv in seen:
            idx = argv.index("-c")
            assert argv[idx + 1] == "core.fsmonitor=false"
        assert "--no-textconv" in seen[1]

    def test_python_ast_and_dis_budgets_and_cancel(self) -> None:
        src = "\n".join(f"x_{i} = {i} + 1" for i in range(40)) + "\n"

        ast_text = format_python_ast_to_text(src, max_nodes=8)
        ast_non_header = [ln for ln in ast_text.splitlines() if ln and not ln.startswith(";")]
        assert len(ast_non_header) == 8

        nested_src = (
            "def outer(a):\n"
            "    def inner(b):\n"
            "        return b + 1\n"
            "    return inner(a) + 2\n" + "\n".join(f"y_{i} = outer({i})" for i in range(10)) + "\n"
        )
        dis_text = disassemble_python_to_text(nested_src, max_lines=10)
        dis_non_header = [ln for ln in dis_text.splitlines() if ln and not ln.startswith(";")]
        assert len(dis_non_header) == 10

        cancel = threading.Event()
        cancel.set()
        with pytest.raises(InterruptedError):
            format_python_ast_to_text(src, cancel_event=cancel)
        with pytest.raises(InterruptedError):
            disassemble_python_to_text(src, cancel_event=cancel)

        ast_adapter = py_ast_adapter.PythonAstAdapter()
        req = CompileRequest(source_text=src, filetype="python", max_lines=5)
        res_ast = ast_adapter.execute(req, ast_adapter.build_command(req), cancel_event=cancel)
        assert res_ast.cancelled is True

        dis_adapter = py_dis_adapter.PythonDisAdapter()
        res_dis = dis_adapter.execute(req, dis_adapter.build_command(req), cancel_event=cancel)
        assert res_dis.cancelled is True

        # Sentinel +1 emitted line guarantees parse_assembly reports truncated=True.
        res_ast_ok = ast_adapter.execute(req, ast_adapter.build_command(req))
        assert res_ast_ok.exit_code == 0
        parsed_ast = ast_adapter.parse_assembly(res_ast_ok.stdout, req)
        assert parsed_ast.truncated is True

        req_nested = CompileRequest(source_text=nested_src, filetype="python", max_lines=5)
        res_dis_ok = dis_adapter.execute(req_nested, dis_adapter.build_command(req_nested))
        assert res_dis_ok.exit_code == 0
        parsed_dis = dis_adapter.parse_assembly(res_dis_ok.stdout, req_nested)
        assert parsed_dis.truncated is True

    def test_markdown_reports_escape_dynamic_fields(self) -> None:
        tricky = "a`b<!--c-->\nnext"
        escaped = _md.md_code(tricky)
        assert "\n" not in escaped
        assert "<!--" not in escaped
        assert "-->" not in escaped
        assert escaped.startswith("``") and escaped.endswith("``")

        diff_err = CodegenDiffResult(
            ok=False,
            compiler="clang",
            args=(),
            left_label="l",
            right_label="r",
            error=tricky,
        )
        md_err = format_markdown_report(diff_err)
        assert "<!--" not in md_err and "-->" not in md_err

        metrics = CodegenMetrics(
            instruction_count=10,
            branch_count=1,
            call_count=0,
            simd_count=0,
            memory_op_count=2,
            label_count=1,
        )
        diff_ok = CodegenDiffResult(
            ok=True,
            compiler=tricky,
            args=(tricky,),
            left_label=tricky,
            right_label=tricky,
            left_metrics=metrics,
            right_metrics=metrics,
            regressed=True,
            regression_reasons=(tricky,),
        )
        md_ok = format_markdown_report(diff_ok)
        assert "<!--" not in md_ok and "-->" not in md_ok

        size_err_rep = SizeReport(ok=False, path=tricky, error=tricky)
        size_err_md = format_size_markdown(size_err_rep)
        assert "<!--" not in size_err_md and "-->" not in size_err_md
        assert "\n" not in size_err_md.rstrip("\n")

        size_rep = SizeReport(
            ok=True,
            path=tricky,
            sections=(SectionSize(name=tricky, size=10),),
            symbols=(
                SymbolSize(
                    name="s",
                    demangled=tricky,
                    namespace=tricky,
                    template_group=tricky,
                    size=10,
                ),
            ),
        )
        size_md = format_size_markdown(size_rep)
        assert "<!--" not in size_md and "-->" not in size_md

        size_diff = SizeDiffReport(
            ok=True,
            base_path="a",
            cand_path="b",
            base_total_bytes=10,
            cand_total_bytes=20,
            delta_bytes=10,
            growth_pct=100.0,
            regressed=True,
            section_deltas=(SizeDelta(name=tricky, base_bytes=10, cand_bytes=20, delta_bytes=10),),
        )
        size_diff_md = format_size_diff_markdown(size_diff)
        assert "<!--" not in size_diff_md and "-->" not in size_diff_md


class TestWorkflowPinning:
    def test_all_github_actions_pinned_to_commit_sha(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        uses_re = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)")
        pinned_re = re.compile(
            r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*@[0-9a-f]{40}$"
        )
        checked = 0
        for rel in ("action.yml", ".github/workflows/ci.yml", ".github/workflows/release.yml"):
            text = (repo_root / rel).read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), start=1):
                m = uses_re.match(line)
                if m is None:
                    continue
                target = m.group(1)
                assert pinned_re.match(target), f"Unpinned action in {rel}:{lineno}: {target}"
                checked += 1
        assert checked >= 20

        release_text = (repo_root / ".github/workflows/release.yml").read_text(encoding="utf-8")
        assert "@vscode/vsce@3.9.2" in release_text
        assert "@vscode/vsce@3 " not in release_text
        assert "ovsx@0.10.12" in release_text
        assert "ovsx@0.10 " not in release_text
