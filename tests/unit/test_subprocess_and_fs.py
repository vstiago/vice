"""Unit tests for shared _fs confinement, run_captured_subprocess, and single ProcessTree ownership."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from vice_core import _fs, binary_inspect, config, git_source, proctree, runner
from vice_core.rpc import _ActiveJob


class TestFsConfinement:
    def test_relative_and_max_bytes(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        target = ws / "data.bin"
        target.write_bytes(b"hello world")

        resolved, st = _fs.confine_regular_file("data.bin", ws, max_bytes=16)
        assert resolved == target.resolve()
        assert st.st_size == 11
        assert _fs.read_regular_file_nofollow_strict(resolved, max_bytes=11) == b"hello world"
        assert _fs.read_regular_file_nofollow(resolved, max_bytes=11) == b"hello world"

        with pytest.raises(_fs.PathConfinementError) as exc_info:
            _fs.confine_regular_file("data.bin", ws, max_bytes=5)
        assert exc_info.value.reason == "too_large"

        with pytest.raises(_fs.PathConfinementError) as exc_info2:
            _fs.read_regular_file_nofollow_strict(resolved, max_bytes=5)
        assert exc_info2.value.reason == "too_large"
        assert _fs.read_regular_file_nofollow(resolved, max_bytes=5) is None

    def test_invalid_escape_and_directory_refusal(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        sub = ws / "sub"
        sub.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_text("secret", encoding="utf-8")

        for bad in ("", "   ", "foo\x00bar"):
            with pytest.raises(_fs.PathConfinementError) as exc_info:
                _fs.confine_regular_file(bad, ws)
            assert exc_info.value.reason == "invalid"

        for esc in (".", "..", "../outside.txt", str(outside)):
            with pytest.raises(_fs.PathConfinementError) as exc_info:
                _fs.confine_regular_file(esc, ws)
            assert exc_info.value.reason == "escape"

        with pytest.raises(_fs.PathConfinementError) as exc_info:
            _fs.confine_regular_file("sub", ws)
        assert exc_info.value.reason == "not_regular"
        assert _fs.read_regular_file_nofollow(sub, max_bytes=1024) is None

    def test_symlinked_workspace_root_and_symlink_refusals(self, tmp_path: Path) -> None:
        real_ws = tmp_path / "real_ws"
        real_ws.mkdir()
        good = real_ws / "good.o"
        good.write_bytes(b"ok")
        outside_dir = tmp_path / "outside_dir"
        outside_dir.mkdir()
        secret = outside_dir / "secret.o"
        secret.write_bytes(b"nope")

        link_ws = tmp_path / "link_ws"
        esc_dir = real_ws / "esc_dir"
        leaf_link = real_ws / "leaf_link.o"
        try:
            os.symlink(real_ws, link_ws)
            os.symlink(outside_dir, esc_dir)
            os.symlink(good, leaf_link)
        except OSError:
            pytest.skip("symlinks unavailable on this platform")

        # Regular file reached through symlinked workspace root is permitted.
        resolved, _ = _fs.confine_regular_file(link_ws / "good.o", link_ws)
        assert resolved == good.resolve()

        # Symlinked child directory escaping workspace root is refused.
        with pytest.raises(_fs.PathConfinementError) as exc_esc:
            _fs.confine_regular_file("esc_dir/secret.o", real_ws)
        assert exc_esc.value.reason == "escape"

        # Leaf symlink is refused even when pointing inside workspace.
        assert _fs.is_symlink_path(leaf_link) is True
        with pytest.raises(_fs.PathConfinementError) as exc_sym:
            _fs.confine_regular_file("leaf_link.o", real_ws)
        assert exc_sym.value.reason == "symlink"
        with pytest.raises(_fs.PathConfinementError) as exc_read:
            _fs.read_regular_file_nofollow_strict(leaf_link, max_bytes=1024)
        assert exc_read.value.reason == "symlink"
        assert _fs.read_regular_file_nofollow(leaf_link, max_bytes=1024) is None

    def test_nofollow_detects_inode_swap(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = tmp_path / "swap.txt"
        target.write_bytes(b"abc")
        real_fstat = os.fstat

        class FakeStat:
            def __init__(self, st: os.stat_result) -> None:
                self.st_mode = st.st_mode
                self.st_size = st.st_size
                self.st_ino = (st.st_ino or 1) + 999
                self.st_dev = st.st_dev

        monkeypatch.setattr(os, "fstat", lambda fd: FakeStat(real_fstat(fd)))
        with pytest.raises(_fs.PathConfinementError) as exc_info:
            _fs.read_regular_file_nofollow_strict(target, max_bytes=16)
        assert exc_info.value.reason == "changed"

    def test_config_reexports_fs_helpers(self) -> None:
        assert not hasattr(config, "__all__")
        assert config.is_symlink_path is _fs.is_symlink_path
        assert config.read_regular_file_nofollow is _fs.read_regular_file_nofollow
        assert hasattr(config, "WorkspaceTrustStore")
        assert hasattr(config, "SecurityBoundaryError")
        # Public non-underscore names are not hidden by a narrow __all__.
        assert "WorkspaceTrustStore" in dir(config)
        assert "SecurityBoundaryError" in dir(config)


class TestRunCapturedSubprocess:
    def test_normal_stdin_stdout_stderr(self) -> None:
        script = (
            "import sys;"
            "data=sys.stdin.buffer.read();"
            "sys.stdout.buffer.write(b'OUT:'+data);"
            "sys.stderr.buffer.write(b'ERR')"
        )
        res = runner.run_captured_subprocess(
            [sys.executable, "-c", script],
            stdin_bytes=b"ping",
            timeout_ms=5000,
        )
        assert res.exit_code == 0
        assert res.stdout_bytes == b"OUT:ping"
        assert res.stderr_bytes == b"ERR"
        assert res.stdout_text == "OUT:ping"
        assert res.stderr_text == "ERR"
        assert not res.truncated
        assert not res.timed_out
        assert not res.cancelled
        assert not res.not_found

    def test_stdout_cap_and_stderr_cap(self) -> None:
        script = (
            "import sys;"
            "sys.stdout.buffer.write(b'A'*4096);"
            "sys.stderr.buffer.write(b'E'*2048);"
            "sys.stdout.buffer.flush(); sys.stderr.buffer.flush()"
        )
        res = runner.run_captured_subprocess(
            [sys.executable, "-c", script],
            timeout_ms=5000,
            max_output_bytes=64,
            max_stderr_bytes=32,
        )
        assert len(res.stdout_bytes) == 64
        assert res.stdout_truncated is True
        assert res.truncated is True

        # Stderr-only overflow truncates stderr without killing a clean run.
        script_err = (
            "import sys; sys.stdout.buffer.write(b'ok'); sys.stderr.buffer.write(b'E'*1024)"
        )
        res_err = runner.run_captured_subprocess(
            [sys.executable, "-c", script_err],
            timeout_ms=5000,
            max_output_bytes=1024,
            max_stderr_bytes=32,
        )
        assert res_err.exit_code == 0
        assert res_err.stdout_bytes == b"ok"
        assert len(res_err.stderr_bytes) == 32
        assert res_err.stdout_truncated is False
        assert res_err.stderr_truncated is True

    def test_timeout_and_cancel_and_not_found(self) -> None:
        res_to = runner.run_captured_subprocess(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            timeout_ms=150,
        )
        assert res_to.timed_out is True
        assert res_to.cancelled is False

        pre_cancel = threading.Event()
        pre_cancel.set()
        res_pre = runner.run_captured_subprocess(
            [sys.executable, "-c", "print('nope')"],
            cancel_event=pre_cancel,
        )
        assert res_pre.cancelled is True
        assert res_pre.stdout_bytes == b""

        cancel_ev = threading.Event()
        timer = threading.Timer(0.15, cancel_ev.set)
        timer.start()
        try:
            res_cancel = runner.run_captured_subprocess(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                timeout_ms=5000,
                cancel_event=cancel_ev,
            )
        finally:
            timer.cancel()
        assert res_cancel.cancelled is True

        res_nf = runner.run_captured_subprocess(
            ["definitely_nonexistent_vice_binary_1731"],
            timeout_ms=2000,
        )
        assert res_nf.not_found is True
        assert res_nf.exit_code == 127

    def test_does_not_close_pipe_while_reader_alive(self, monkeypatch: pytest.MonkeyPatch) -> None:
        release_reader = threading.Event()
        closed_stdout: list[bool] = []

        class BlockingStream:
            def read(self, _n: int) -> bytes:
                release_reader.wait(timeout=5.0)
                return b""

            def close(self) -> None:
                closed_stdout.append(True)

        class FakeProc:
            def __init__(self) -> None:
                self.pid = 999999
                self.stdin = None
                self.stdout = BlockingStream()
                self.stderr = None
                self.returncode = 0

            def poll(self) -> int:
                return 0

            def wait(self, timeout: float | None = None) -> int:
                return 0

        class FakeTree:
            def __init__(self, proc: Any) -> None:
                self.proc = proc

            def kill(self, grace_s: float = 0.5) -> None:
                return None

            def close(self) -> None:
                return None

        monkeypatch.setattr(runner, "_READER_JOIN_S", 0.05)
        monkeypatch.setattr(runner, "ProcessTree", FakeTree)
        monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: FakeProc())

        try:
            runner.run_captured_subprocess(["fake"], timeout_ms=500)
            assert closed_stdout == []
        finally:
            release_reader.set()


class TestSingleProcessTreeOwnership:
    def test_active_job_cancel_reuses_single_process_tree(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        created: list[Any] = []
        killed: list[float] = []
        orig_tree = proctree.ProcessTree

        class TrackingTree(orig_tree):
            def __init__(self, proc: subprocess.Popen[bytes]) -> None:
                created.append(proc)
                super().__init__(proc)

            def kill(self, grace_s: float = 0.5) -> None:
                killed.append(grace_s)
                super().kill(grace_s=grace_s)

        monkeypatch.setattr(proctree, "ProcessTree", TrackingTree)
        monkeypatch.setattr(runner, "ProcessTree", TrackingTree)

        job = _ActiveJob(request_id=1, pane_id="pane-1")

        timers: list[threading.Timer] = []

        def _on_start(proc: subprocess.Popen[bytes]) -> None:
            job.attach_process(proc)
            # Trigger cancellation while the process is active and registered.
            timer = threading.Timer(0.05, job.cancel)
            timers.append(timer)
            timer.start()

        try:
            res = runner.run_captured_subprocess(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                timeout_ms=5000,
                cancel_event=job.cancel_event,
                on_process_start=_on_start,
            )
        finally:
            for timer in timers:
                timer.cancel()
        assert res.cancelled is True
        assert len(created) == 1
        assert killed
        assert proctree._ACTIVE_TREES == {}

    def test_process_tree_kill_after_close_is_noop(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []

        class FakeProc:
            def __init__(self) -> None:
                self.pid = 424242

            def poll(self) -> int | None:
                return None

            def wait(self, timeout: float | None = None) -> int:
                return 0

            def kill(self) -> None:
                calls.append("proc.kill")

        monkeypatch.setattr(os, "killpg", lambda *_a: calls.append("killpg"), raising=False)
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda *_a, **_k: calls.append("taskkill"),
        )

        # POSIX path
        monkeypatch.setattr(proctree.sys, "platform", "linux")
        posix_tree = proctree.ProcessTree(FakeProc())  # type: ignore[arg-type]
        posix_tree.close()
        posix_tree.kill()
        assert calls == []

        # Windows path (must not fall through to taskkill.exe after close)
        monkeypatch.setattr(proctree.sys, "platform", "win32")
        win_tree = proctree.ProcessTree.__new__(proctree.ProcessTree)
        win_tree.proc = FakeProc()  # type: ignore[assignment]
        win_tree._job_lock = threading.Lock()
        win_tree._closed = False
        win_tree._job = None
        win_tree.close()
        win_tree.kill()
        assert calls == []

    def test_kill_registered_tree_fallback_without_creating_tree(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []

        def _forbid_tree(*_a: Any, **_k: Any) -> Any:
            raise AssertionError("ProcessTree must not be instantiated by kill_registered_tree")

        class FakeProc:
            def __init__(self) -> None:
                self._done = False

            def poll(self) -> int | None:
                return 0 if self._done else None

            def terminate(self) -> None:
                calls.append("terminate")
                self._done = True

            def wait(self, timeout: float | None = None) -> int:
                return 0

            def kill(self) -> None:
                calls.append("kill")
                self._done = True

        monkeypatch.setattr(proctree, "ProcessTree", _forbid_tree)
        proctree.kill_registered_tree(FakeProc())  # type: ignore[arg-type]
        assert calls == ["terminate"]


class TestInspectAndGitCappedSubprocess:
    def test_binary_inspect_handles_timeout_and_overflow(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dummy = tmp_path / "a.o"
        dummy.write_bytes(b"\x7fELF")

        def _timeout(*_a: Any, **_k: Any) -> runner.CapturedRun:
            return runner.CapturedRun(
                exit_code=-1, stdout_bytes=b"", stderr_bytes=b"", timed_out=True
            )

        def _overflow(*_a: Any, **_k: Any) -> runner.CapturedRun:
            return runner.CapturedRun(
                exit_code=0,
                stdout_bytes=b"x" * 16,
                stderr_bytes=b"",
                total_stdout_bytes=999,
                stdout_truncated=True,
            )

        monkeypatch.setattr(binary_inspect, "run_captured_subprocess", _timeout)
        sym_to = binary_inspect.list_binary_symbols(dummy, nm_override="fake-nm")
        assert not sym_to.ok and "timed out" in (sym_to.error or "")
        dis_to = binary_inspect.disassemble_binary_symbol(dummy, "foo", objdump_override="fake-od")
        assert not dis_to.ok and "timed out" in (dis_to.error or "")
        assert binary_inspect._run_tool_capture(["fake"], timeout_ms=1000) == ""

        monkeypatch.setattr(binary_inspect, "run_captured_subprocess", _overflow)
        sym_ov = binary_inspect.list_binary_symbols(dummy, nm_override="fake-nm")
        assert not sym_ov.ok and "byte limit" in (sym_ov.error or "")
        dis_ov = binary_inspect.disassemble_binary_symbol(dummy, "foo", objdump_override="fake-od")
        assert not dis_ov.ok and "byte limit" in (dis_ov.error or "")
        assert binary_inspect._run_tool_capture(["fake"], timeout_ms=1000) == ""

    def test_git_source_handles_timeout_and_overflow(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        f = tmp_path / "main.c"
        f.write_text("int main(void) { return 0; }\n", encoding="utf-8")
        monkeypatch.setattr(git_source.shutil, "which", lambda _name: "git")

        def _rev_parse_timeout(*_a: Any, **_k: Any) -> runner.CapturedRun:
            return runner.CapturedRun(
                exit_code=-1, stdout_bytes=b"", stderr_bytes=b"", timed_out=True
            )

        monkeypatch.setattr(git_source, "run_captured_subprocess", _rev_parse_timeout)
        with pytest.raises(git_source.GitSourceError, match="timed out"):
            git_source.read_file_at_git_ref(f, "HEAD")

        def _rev_parse_overflow(*_a: Any, **_k: Any) -> runner.CapturedRun:
            return runner.CapturedRun(
                exit_code=0, stdout_bytes=b"x", stderr_bytes=b"", stdout_truncated=True
            )

        monkeypatch.setattr(git_source, "run_captured_subprocess", _rev_parse_overflow)
        with pytest.raises(git_source.GitSourceError, match="size limit"):
            git_source.read_file_at_git_ref(f, "HEAD")

        def _show_outcome(stdout_truncated: bool) -> Any:
            def _fake(argv: list[str], **_k: Any) -> runner.CapturedRun:
                if "rev-parse" in argv:
                    return runner.CapturedRun(
                        exit_code=0,
                        stdout_bytes=str(tmp_path).encode("utf-8"),
                        stderr_bytes=b"",
                    )
                return runner.CapturedRun(
                    exit_code=-1 if not stdout_truncated else 0,
                    stdout_bytes=b"",
                    stderr_bytes=b"",
                    timed_out=not stdout_truncated,
                    stdout_truncated=stdout_truncated,
                )

            return _fake

        monkeypatch.setattr(git_source, "run_captured_subprocess", _show_outcome(False))
        with pytest.raises(git_source.GitSourceError, match="timed out"):
            git_source.read_file_at_git_ref(f, "HEAD")

        monkeypatch.setattr(git_source, "run_captured_subprocess", _show_outcome(True))
        with pytest.raises(git_source.GitSourceError, match="byte limit"):
            git_source.read_file_at_git_ref(f, "HEAD")
