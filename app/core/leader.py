"""Process-level last-used leader election backed by SQLite WAL storage."""

from __future__ import annotations

import errno
import os
import sys
import time
import uuid
from typing import Any, Callable, Dict, Optional

from .storage import StorageRepository


def is_pid_alive(pid: int) -> bool:
    """Return True if a local OS process with the given PID appears to be alive."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes

            process_query_limited = 0x1000
            still_active = 259
            handle = ctypes.windll.kernel32.OpenProcess(process_query_limited, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == still_active
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return True

    try:
        os.kill(int(pid), 0)
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        if exc.errno == errno.EPERM:
            return True
        return False
    return True


class LeaderCoordinator:
    """Ensures only the most recently used live instance acts as active API/DB writer."""

    def __init__(
        self,
        repository: StorageRepository,
        instance_id: Optional[str] = None,
        pid: Optional[int] = None,
        stale_timeout: float = 35.0,
        pid_alive_fn: Callable[[int], bool] = is_pid_alive,
    ):
        self.repository = repository
        self.instance_id = instance_id or uuid.uuid4().hex
        self.pid = int(pid if pid is not None else os.getpid())
        self.stale_timeout = float(stale_timeout)
        self._pid_alive = pid_alive_fn

    def claim_leadership(self, now: Optional[float] = None) -> bool:
        """Promote this instance as the active leader (last-used wins)."""
        ts = float(now if now is not None else time.time())
        self.repository.upsert_leader(
            instance_id=self.instance_id,
            pid=self.pid,
            last_used_at=ts,
            heartbeat_at=ts,
        )
        return True

    def touch_heartbeat(self, now: Optional[float] = None) -> bool:
        """Refresh heartbeat if this instance currently holds leadership."""
        ts = float(now if now is not None else time.time())
        return self.repository.refresh_leader_heartbeat(self.instance_id, ts)

    def is_leader(self, now: Optional[float] = None, auto_claim_if_stale: bool = True) -> bool:
        """Return True if this instance currently holds the leader lease."""
        ts = float(now if now is not None else time.time())
        row = self.repository.get_leader()
        if row is None:
            if auto_claim_if_stale:
                return self.claim_leadership(now=ts)
            return False

        if row["instance_id"] == self.instance_id:
            return True

        holder_pid = int(row.get("pid") or 0)
        holder_hb = float(row.get("heartbeat_at") or 0.0)
        pid_alive = self._pid_alive(holder_pid)
        stale = (ts - holder_hb) > self.stale_timeout

        if (not pid_alive or stale) and auto_claim_if_stale:
            return self.repository.claim_leader_if_unchanged(
                expected_instance_id=str(row["instance_id"]),
                new_instance_id=self.instance_id,
                pid=self.pid,
                now_ts=ts,
            )

        return False

    def release_leadership(self) -> None:
        """Release the leader lease cleanly on shutdown if owned by this instance."""
        self.repository.release_leader(self.instance_id)

    def get_leader_info(self) -> Optional[Dict[str, Any]]:
        """Return current leader metadata row, if any."""
        return self.repository.get_leader()
