"""Process-tree containment for compiler subprocesses.

Compilers and wrappers (``cargo``/``rustc`` linkers, ``go tool``, ``javac``'s JVM,
custom scripts) may spawn helpers. On timeout or cancellation the whole tree must
die, otherwise orphans keep the stdout/stderr pipes open and outlive the request.

* POSIX: the child starts in a new session (``start_new_session=True``) and the
  process group is signalled with ``SIGTERM``, then ``SIGKILL``.
* Windows: the child is assigned to a Job Object created with
  ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` and the job is terminated. If the job
  cannot be created or assigned, ``taskkill /T /F`` (process-tree kill) is used;
  children are created with ``CREATE_NEW_PROCESS_GROUP`` in addition to
  :func:`vice_core.process_utils.creation_flags`.

Stdlib only (``ctypes`` on Windows); importing this module is safe on every OS.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import threading
from typing import Any

from vice_core.process_utils import creation_flags

_CREATE_NEW_PROCESS_GROUP = 0x00000200
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9


def popen_creation_flags() -> int:
    """``creationflags`` for compiler subprocesses (0 on POSIX)."""
    if sys.platform == "win32":
        return creation_flags() | _CREATE_NEW_PROCESS_GROUP
    return creation_flags()


def popen_new_session() -> bool:
    """Value for ``start_new_session`` (own process group on POSIX)."""
    return sys.platform != "win32"


class _WindowsJob:
    """Minimal ctypes wrapper around a kill-on-close Job Object."""

    def __init__(self) -> None:
        self._handle: int | None = None
        self._kernel32: Any = None
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes

        class _IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimit),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
            kernel32.SetInformationJobObject.restype = wintypes.BOOL
            kernel32.SetInformationJobObject.argtypes = [
                wintypes.HANDLE,
                ctypes.c_int,
                wintypes.LPVOID,
                wintypes.DWORD,
            ]
            kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
            kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            kernel32.TerminateJobObject.restype = wintypes.BOOL
            kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel32.CreateJobObjectW(None, None)
            if not handle:
                return
            info = _ExtendedLimit()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = kernel32.SetInformationJobObject(
                handle,
                _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                kernel32.CloseHandle(handle)
                return
        except (OSError, AttributeError):
            return
        self._kernel32 = kernel32
        self._handle = int(handle)

    def assign(self, proc: subprocess.Popen[bytes]) -> bool:
        if self._handle is None:
            return False
        proc_handle = getattr(proc, "_handle", None)
        if proc_handle is None:
            return False
        try:
            return bool(self._kernel32.AssignProcessToJobObject(self._handle, int(proc_handle)))
        except (OSError, ValueError):
            return False

    def terminate(self) -> bool:
        if self._handle is None:
            return False
        try:
            return bool(self._kernel32.TerminateJobObject(self._handle, 1))
        except OSError:
            return False

    def close(self) -> None:
        if self._handle is None:
            return
        handle, self._handle = self._handle, None
        with contextlib.suppress(OSError):
            self._kernel32.CloseHandle(handle)


class ProcessTree:
    """Owns a spawned child and everything it starts; :meth:`kill` ends them all."""

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        self.proc = proc
        self._job_lock = threading.Lock()
        self._closed = False
        self._job: _WindowsJob | None = None
        if sys.platform == "win32":
            job = _WindowsJob()
            if job.assign(proc):
                self._job = job
            else:
                job.close()

    @property
    def uses_job_object(self) -> bool:
        with self._job_lock:
            return self._job is not None

    def kill(self, grace_s: float = 0.5) -> None:
        """Terminate the child and all of its descendants (idempotent)."""
        if sys.platform == "win32":
            self._kill_windows()
        else:
            self._kill_posix(grace_s)

    def _kill_posix(self, grace_s: float) -> None:
        with self._job_lock:
            if self._closed:
                return
        pgid = self.proc.pid
        killpg = getattr(os, "killpg", None)
        if killpg is None:  # pragma: no cover - non-POSIX fallback
            with contextlib.suppress(OSError):
                self.proc.kill()
            return
        try:
            killpg(pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            # Group already gone (or reused by another user): fall back to the child.
            if self.proc.poll() is None:
                with contextlib.suppress(OSError):
                    self.proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=grace_s)
            return
        except OSError:
            pass
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(timeout=grace_s)
        sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
        with contextlib.suppress(OSError):
            killpg(pgid, sigkill)
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(timeout=grace_s)

    def _kill_windows(self) -> None:
        with self._job_lock:
            if self._closed:
                return
            terminated = self._job is not None and self._job.terminate()
        if terminated:
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=1.0)
            return
        # Absolute path: never resolve ``taskkill`` through PATH/CWD (planted binaries).
        system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        taskkill = os.path.join(system_root, "System32", "taskkill.exe")
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(  # noqa: S603 - argv list, shell=False (AGENTS.md rule 3)
                [taskkill, "/T", "/F", "/PID", str(self.proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
                shell=False,
                creationflags=creation_flags(),
            )
        if self.proc.poll() is None:
            with contextlib.suppress(OSError):
                self.proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(timeout=1.0)

    def close(self) -> None:
        """Release OS resources; on Windows closing the job kills any survivors."""
        with self._job_lock:
            self._closed = True
            if self._job is not None:
                self._job.close()
                self._job = None


_ACTIVE_TREES_LOCK = threading.Lock()
_ACTIVE_TREES: dict[int, tuple[subprocess.Popen[bytes], ProcessTree]] = {}


def register_process_tree(tree: ProcessTree) -> None:
    """Register the single active :class:`ProcessTree` owning ``tree.proc``."""
    with _ACTIVE_TREES_LOCK:
        _ACTIVE_TREES[id(tree.proc)] = (tree.proc, tree)


def unregister_process_tree(tree: ProcessTree) -> None:
    """Unregister ``tree`` if it is still the active tree for ``tree.proc``."""
    key = id(tree.proc)
    with _ACTIVE_TREES_LOCK:
        entry = _ACTIVE_TREES.get(key)
        if entry is not None and entry[1] is tree:
            del _ACTIVE_TREES[key]


def kill_registered_tree(proc: subprocess.Popen[bytes], *, grace_s: float = 0.1) -> None:
    """Kill ``proc`` via its registered :class:`ProcessTree` without creating a duplicate.

    Falls back to direct ``terminate()``/``kill()`` only if no tree is registered
    (never constructs a second ``ProcessTree`` or Windows Job Object).
    """
    with _ACTIVE_TREES_LOCK:
        entry = _ACTIVE_TREES.get(id(proc))
        tree = entry[1] if (entry is not None and entry[0] is proc) else None
    if tree is not None:
        with contextlib.suppress(OSError):
            tree.kill(grace_s=grace_s)
        return
    if proc.poll() is not None:
        return
    with contextlib.suppress(OSError):
        proc.terminate()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=grace_s)
    if proc.poll() is None:
        with contextlib.suppress(OSError):
            proc.kill()
