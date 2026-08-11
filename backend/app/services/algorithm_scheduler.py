"""进程内算法并发槽控制。"""

from __future__ import annotations

import threading

from app.core.config import settings


algorithm_slots = threading.BoundedSemaphore(settings.ALGORITHM_MAX_CONCURRENT)
_activity_lock = threading.Lock()
_active_algorithms = 0


def try_acquire_algorithm_slot() -> bool:
    acquired = algorithm_slots.acquire(blocking=False)
    if acquired:
        mark_algorithm_active()
    return acquired


def release_algorithm_slot() -> None:
    mark_algorithm_inactive()
    algorithm_slots.release()


def mark_algorithm_active() -> None:
    global _active_algorithms
    with _activity_lock:
        _active_algorithms += 1


def mark_algorithm_inactive() -> None:
    global _active_algorithms
    with _activity_lock:
        if _active_algorithms <= 0:
            raise RuntimeError("algorithm activity counter underflow")
        _active_algorithms -= 1


def active_algorithm_count() -> int:
    with _activity_lock:
        return _active_algorithms
