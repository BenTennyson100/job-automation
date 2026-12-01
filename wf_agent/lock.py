"""Single-instance lock.

Guarantees only one run touches the browser at a time. The lock file lives in
state/agent.lock and contains the owning PID. A stale lock (owner process no
longer alive) is detected and removed automatically.

No scheduled tasks, watchers or background services are involved anywhere -
the lock is purely for concurrent manual launches.
"""
from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass
from pathlib import Path

PROFILE_CHECK_SIGKILL = 0x0001  # unused marker for readability


@dataclass
class LockState:
    acquired: bool
    pid: int | None = None
    reason: str = ""


def _pid_alive(pid: int) -> bool:
    """Return False only when the PID exists but has exited.

    The zombie/permission edge case intentionally keeps the lock (safer to
    refuse a run than to steal an active browser session).
    """
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(STILL_ACTIVE + 1)
            kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _read_pid(lock_path: Path) -> int | None:
    try:
        return int(lock_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def acquire_lock(root: Path, force: bool = False) -> tuple[LockState, Path]:
    """Acquire the single-instance lock, creating state/ if needed."""
    state_dir = root / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / "agent.lock"

    if lock_path.exists():
        pid = _read_pid(lock_path)
        if pid is not None and _pid_alive(pid):
            if not force:
                return LockState(False, pid=pid, reason=f"another run (pid {pid}) holds the lock"), lock_path
        try:
            lock_path.unlink()
        except OSError:
            return LockState(False, pid=pid, reason="lock file exists and could not be removed"), lock_path

    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
            fh.flush()
            os.fsync(fh.fileno())
    except FileExistsError:
        pid = _read_pid(lock_path)
        if pid is not None and _pid_alive(pid):
            return LockState(False, pid=pid, reason=f"another run (pid {pid}) acquired the lock concurrently"), lock_path
        try:
            lock_path.unlink()
        except OSError as exc:
            return LockState(False, pid=pid, reason=f"lock file exists and could not be removed: {exc}"), lock_path
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
    except OSError as exc:
        return LockState(False, reason=f"could not create lock file: {exc}"), lock_path
    return LockState(True, pid=os.getpid()), lock_path


def release_lock(lock_path: Path) -> None:
    try:
        # Only remove a file whose owner is dead or is us - never delete
        # another live process's lock.
        pid = _read_pid(lock_path)
        if pid is None or not _pid_alive(pid) or pid == os.getpid():
            lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def selftest() -> int:
    """Validate lock behaviour against a synthetic dead PID."""
    root = Path(tempdir()) / "wfagent_locktest"
    import shutil

    shutil.rmtree(root, ignore_errors=True)
    state, path = acquire_lock(root)
    assert state.acquired, "lock 1 should acquire"
    state2, _ = acquire_lock(root)
    assert not state2.acquired and state2.pid == os.getpid(), "second acquire should be blocked"
    # dead-pid stale lock -> acquire succeeds
    path.write_text("999999999", encoding="utf-8")
    state3, _ = acquire_lock(root)
    assert state3.acquired, "stale lock should be reclaimed"
    release_lock(path)
    assert not path.exists(), "release should delete file"
    shutil.rmtree(root, ignore_errors=True)
    print("lock selftest: OK")
    return 0


def tempdir() -> str:
    import tempfile

    return tempfile.gettempdir()


if __name__ == "__main__":
    sys.exit(selftest())
