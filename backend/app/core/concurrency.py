from __future__ import annotations

import hashlib
import threading
from contextlib import contextmanager
from typing import Iterable, Iterator


class DeptLockManager:
    """
    Department-level mutex manager preventing concurrent schedule mutations and
    double-approval race conditions. (In multi-instance production deployments,
    swap the underlying lock primitive to Redis Redisson Lock on `lock:dept:{dept_id}`.)
    """

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[int, threading.RLock] = {}

    def _get_lock(self, dept_id: int) -> threading.RLock:
        with self._guard:
            lock = self._locks.get(dept_id)
            if lock is None:
                lock = threading.RLock()
                self._locks[dept_id] = lock
            return lock

    @contextmanager
    def acquire(self, dept_id: int, timeout: float = 5.0) -> Iterator[None]:
        lock = self._get_lock(dept_id)
        acquired = lock.acquire(timeout=timeout)
        if not acquired:
            raise TimeoutError(f"科室 {dept_id} 排班锁获取超时，请稍后重试")
        try:
            yield
        finally:
            lock.release()


dept_lock_manager = DeptLockManager()


def compute_snapshot_hash(slot_tuples: Iterable[tuple[int, str, str, int]]) -> str:
    """
    Compute deterministic SHA-256 fingerprint from active slot tuples:
    (nurse_id, shift_date_iso, shift_code, version).
    Used to detect stale emergency swap proposals under concurrent modifications.
    """
    canonical = sorted(slot_tuples)
    raw = "|".join(f"{nid}:{d}:{sc}:v{ver}" for nid, d, sc, ver in canonical)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
