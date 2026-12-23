"""Cross-platform OS advisory resource locks and active-process lock tracking.

Uses kernel-backed advisory locks (msvcrt on Windows, flock on POSIX via filelock) so
process crashes release locks automatically without stale lockfile deadlocks.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from filelock import FileLock, Timeout

from labenv.core.errors import ResourceBusyError


class ResourceLockManager:
    """Manages per-environment, per-app, and per-update advisory file locks."""

    def __init__(self, locks_dir: Path, *, default_timeout: float = 10.0) -> None:
        self.locks_dir = locks_dir
        self.default_timeout = default_timeout
        self.locks_dir.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _acquire(self, lock_name: str, *, timeout: float | None = None) -> Iterator[None]:
        lock_path = self.locks_dir / f"{lock_name}.lock"
        effective_timeout = self.default_timeout if timeout is None else timeout
        lock = FileLock(str(lock_path))
        try:
            lock.acquire(timeout=effective_timeout)
        except Timeout as exc:
            raise ResourceBusyError(
                f"Resource '{lock_name}' is currently locked by another operation "
                f"(timed out after {effective_timeout:.1f}s)."
            ) from exc
        try:
            yield
        finally:
            lock.release()

    def env_lock(self, env_id: str, *, timeout: float | None = None):
        return self._acquire(f"env_{env_id}", timeout=timeout)

    def app_lock(self, app_id: str, *, timeout: float | None = None):
        return self._acquire(f"app_{app_id}", timeout=timeout)

    def update_lock(self, target_type: str, target_id: str, *, timeout: float | None = None):
        return self._acquire(f"update_{target_type}_{target_id}", timeout=timeout)

    def is_env_locked(self, env_id: str) -> bool:
        """Non-blocking probe to test whether an environment is currently undergoing mutation."""
        lock_path = self.locks_dir / f"env_{env_id}.lock"
        if not lock_path.exists():
            return False
        lock = FileLock(str(lock_path))
        try:
            lock.acquire(timeout=0)
        except Timeout:
            return True
        else:
            lock.release()
            return False


class ActiveProcessTracker:
    """Tracks live brokered app instances (and their active code slots) via OS-held file locks.

    Primarily defends Windows updates and old-slot pruning against mutating files held open
    by a running micro-app. Because locks are kernel-backed, crashed instances never leave
    false-positive active locks behind.
    """

    def __init__(self, locks_dir: Path) -> None:
        self.locks_dir = locks_dir
        self.locks_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _slot_fingerprint(slot_path: Path | str | None) -> str:
        if slot_path is None:
            return "any"
        import hashlib
        from labenv.core.paths import path_comparison_key

        key = path_comparison_key(slot_path)
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]

    @contextmanager
    def track(
        self,
        app_id: str,
        *,
        slot_path: Path | str | None = None,
        token: str | None = None,
    ) -> Iterator[Path]:
        suffix = token or f"{os.getpid()}_{id(self)}"
        slot_fp = self._slot_fingerprint(slot_path)
        lock_path = self.locks_dir / f"running_{app_id}__{slot_fp}__{suffix}.runlock"
        lock = FileLock(str(lock_path))
        lock.acquire(timeout=0)
        try:
            yield lock_path
        finally:
            lock.release()
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _probe_locks(self, pattern: str) -> int:
        active = 0
        for lock_path in self.locks_dir.glob(pattern):
            probe = FileLock(str(lock_path))
            try:
                probe.acquire(timeout=0)
            except Timeout:
                active += 1
            else:
                probe.release()
                try:
                    lock_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return active

    def active_instance_count(self, app_id: str) -> int:
        """Count currently running instances of app_id across all slots and clean stale files."""
        return self._probe_locks(f"running_{app_id}_*.runlock")

    def is_app_running(self, app_id: str) -> bool:
        return self.active_instance_count(app_id) > 0

    def is_slot_in_use(self, app_id: str, slot_path: Path | str) -> bool:
        """Return True if any active process is executing from slot_path (or an untracked slot)."""
        slot_fp = self._slot_fingerprint(slot_path)
        if self._probe_locks(f"running_{app_id}__{slot_fp}__*.runlock") > 0:
            return True
        # Conservatively treat legacy/unslotted locks for this app_id as active too.
        if self._probe_locks(f"running_{app_id}__any__*.runlock") > 0:
            return True
        return False

