"""Async QThreadPool task orchestration with live output streaming and cancellation."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from labenv.core.process_runner import CancellationToken
from labenv.ui.i18n import I18nCatalog, LanguageManager, coerce_i18n


@dataclass(frozen=True)
class TaskContext:
    """Execution context injected into background task callables."""

    task_id: str
    title: str
    cancel_token: CancellationToken
    _emit_output: Callable[[str, str], None]

    def log(self, text: str, *, stream: str = "stdout") -> None:
        self._emit_output(stream, text)

    def stdout_callback(self) -> Callable[[str], None]:
        return lambda line: self._emit_output("stdout", line)

    def stderr_callback(self) -> Callable[[str], None]:
        return lambda line: self._emit_output("stderr", line)


class _WorkerSignals(QObject):
    output = Signal(str, str, str)  # task_id, stream, text
    finished = Signal(str, bool, object)  # task_id, ok, result_or_exc


class _FunctionRunnable(QRunnable):
    def __init__(
        self,
        task_id: str,
        title: str,
        fn: Callable[[TaskContext], Any],
        cancel_token: CancellationToken,
        signals: _WorkerSignals,
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self._task_id = task_id
        self._title = title
        self._fn = fn
        self._cancel_token = cancel_token
        self._signals = signals

    def run(self) -> None:
        ctx = TaskContext(
            task_id=self._task_id,
            title=self._title,
            cancel_token=self._cancel_token,
            _emit_output=lambda stream, text: self._signals.output.emit(
                self._task_id, stream, text
            ),
        )
        try:
            result = self._fn(ctx)
        except Exception as exc:
            self._signals.finished.emit(self._task_id, False, exc)
        else:
            self._signals.finished.emit(self._task_id, True, result)


class AsyncTaskRunner(QObject):
    """Dedicated QThreadPool runner tracking active CancellationTokens for safe shutdown."""

    task_started = Signal(str, str)  # task_id, title
    output_received = Signal(str, str, str)  # task_id, stream, text
    task_finished = Signal(str, bool, object)  # task_id, ok, result_or_exc
    active_tasks_changed = Signal(int)

    def __init__(
        self,
        *,
        max_threads: int = 4,
        i18n: LanguageManager | I18nCatalog | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._i18n = coerce_i18n(i18n)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(2, max_threads))
        self._lock = threading.Lock()
        self._active: dict[str, tuple[str, CancellationToken]] = {}
        self._callbacks: dict[str, tuple[Callable[[Any], None] | None, Callable[[Exception], None] | None]] = {}
        self._signals_refs: dict[str, _WorkerSignals] = {}

    def _t(self, key: str, **kwargs: object) -> str:
        return self._i18n.t(key, **kwargs)

    def submit(
        self,
        title: str,
        fn: Callable[[TaskContext], Any],
        *,
        on_success: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> str:
        task_id = uuid.uuid4().hex[:10]
        token = CancellationToken()
        signals = _WorkerSignals()
        signals.output.connect(self._on_worker_output)
        signals.finished.connect(self._on_worker_finished)

        with self._lock:
            self._active[task_id] = (title, token)
            self._callbacks[task_id] = (on_success, on_error)
            self._signals_refs[task_id] = signals
            count = len(self._active)

        self.task_started.emit(task_id, title)
        self.active_tasks_changed.emit(count)
        self.output_received.emit(task_id, "info", self._t("terminal.task_start", title=title))

        runnable = _FunctionRunnable(task_id, title, fn, token, signals)
        self._pool.start(runnable)
        return task_id

    def _on_worker_output(self, task_id: str, stream: str, text: str) -> None:
        self.output_received.emit(task_id, stream, text)

    def _on_worker_finished(self, task_id: str, ok: bool, payload: object) -> None:
        with self._lock:
            meta = self._active.pop(task_id, None)
            callbacks = self._callbacks.pop(task_id, (None, None))
            self._signals_refs.pop(task_id, None)
            remaining = len(self._active)

        title = meta[0] if meta else task_id
        if ok:
            self.output_received.emit(task_id, "info", self._t("terminal.task_done", title=title))
        else:
            self.output_received.emit(
                task_id, "stderr", self._t("terminal.task_failed", title=title, error=payload)
            )

        self.active_tasks_changed.emit(remaining)
        self.task_finished.emit(task_id, ok, payload)

        on_success, on_error = callbacks
        if ok and on_success is not None:
            on_success(payload)
        elif not ok and on_error is not None and isinstance(payload, Exception):
            on_error(payload)

    def has_active_tasks(self) -> bool:
        with self._lock:
            return len(self._active) > 0

    def active_task_count(self) -> int:
        with self._lock:
            return len(self._active)

    def active_task_titles(self) -> list[str]:
        with self._lock:
            return [title for title, _ in self._active.values()]

    def cancel_task(self, task_id: str) -> bool:
        with self._lock:
            entry = self._active.get(task_id)
        if entry is None:
            return False
        title, token = entry
        self.output_received.emit(task_id, "stderr", self._t("terminal.cancelling", title=title))
        token.cancel()
        return True

    def cancel_all(self) -> int:
        with self._lock:
            entries = list(self._active.items())
        for task_id, (title, token) in entries:
            self.output_received.emit(task_id, "stderr", self._t("terminal.cancelling", title=title))
            token.cancel()
        return len(entries)

    def wait_for_done(self, timeout_ms: int = 5000) -> bool:
        return bool(self._pool.waitForDone(timeout_ms))
