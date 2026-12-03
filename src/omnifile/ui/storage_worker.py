"""Asynchronous background storage analysis worker and cooperative lifecycle loader."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import (
    QCoreApplication,
    QEventLoop,
    QObject,
    QThread,
    QTimer,
    Qt,
    Signal,
    Slot,
)

from omnifile.core.models import StorageAnalysisResult, StorageProgress
from omnifile.core.storage_analysis import DEFAULT_WORK_CHUNK_SIZE, analyze_folder

# Retain (QThread, _StorageScanWorker) pairs independently of StorageScanLoader
# lifetime until the GUI-thread reaper confirms the worker OS thread has exited.
_IN_FLIGHT_SCANS: dict[int, tuple[QThread, QObject]] = {}


class _StorageThreadReaper(QObject):
    """Global GUI-thread reaper draining unparented storage scan QThreads safely."""

    @Slot()
    def reap_finished_threads(self) -> None:
        sender = self.sender()
        if isinstance(sender, QThread):
            sender.quit()
            if sender.wait(3000):
                entry = _IN_FLIGHT_SCANS.pop(id(sender), None)
                if entry is not None:
                    _, worker = entry
                    worker.deleteLater()
                    sender.deleteLater()
            else:
                QTimer.singleShot(50, self.reap_finished_threads)
            return

        still_running = False
        for tid, (thread, worker) in list(_IN_FLIGHT_SCANS.items()):
            if not thread.isRunning():
                thread.quit()
                if thread.wait(3000):
                    _IN_FLIGHT_SCANS.pop(tid, None)
                    worker.deleteLater()
                    thread.deleteLater()
                else:
                    still_running = True
            else:
                still_running = True
        if still_running and _IN_FLIGHT_SCANS:
            QTimer.singleShot(50, self.reap_finished_threads)


_GLOBAL_SCAN_REAPER: _StorageThreadReaper | None = None


def _get_scan_reaper() -> _StorageThreadReaper:
    global _GLOBAL_SCAN_REAPER
    app = QCoreApplication.instance()
    if _GLOBAL_SCAN_REAPER is None:
        _GLOBAL_SCAN_REAPER = _StorageThreadReaper()
    if app is not None and _GLOBAL_SCAN_REAPER.thread() != app.thread():
        _GLOBAL_SCAN_REAPER.moveToThread(app.thread())
    return _GLOBAL_SCAN_REAPER


def active_storage_scan_count() -> int:
    """Return the number of background storage scan thread/worker pairs not yet reaped."""
    return len(_IN_FLIGHT_SCANS)


class _StorageScanWorker(QObject):
    """Worker running `analyze_folder` inside a managed QThread."""

    progress = Signal(object)
    finished = Signal(object)

    def __init__(
        self,
        scanner_fn: Callable[..., StorageAnalysisResult],
        request_id: int,
        root_path: Path,
        top_n: int,
        include_hidden: bool,
        cancel_event: threading.Event,
        progress_interval_s: float,
        chunk_size: int,
    ) -> None:
        super().__init__()
        self._scanner_fn = scanner_fn
        self._request_id = request_id
        self._root_path = root_path
        self._top_n = top_n
        self._include_hidden = include_hidden
        self._cancel_event = cancel_event
        self._progress_interval_s = progress_interval_s
        self._chunk_size = chunk_size

    def _on_progress(self, progress_obj: StorageProgress) -> None:
        if not self._cancel_event.is_set():
            self.progress.emit(progress_obj)

    @Slot()
    def run(self) -> None:
        result: StorageAnalysisResult
        try:
            if self._cancel_event.is_set():
                result = StorageAnalysisResult(
                    request_id=self._request_id,
                    root=self._root_path,
                    cancelled=True,
                    partial=True,
                )
            else:
                result = self._scanner_fn(
                    self._root_path,
                    request_id=self._request_id,
                    top_n=self._top_n,
                    include_hidden=self._include_hidden,
                    cancel_event=self._cancel_event,
                    progress_cb=self._on_progress,
                    progress_interval_s=self._progress_interval_s,
                    chunk_size=self._chunk_size,
                )
                if self._cancel_event.is_set():
                    result.cancelled = True
                    result.partial = True
        except Exception as exc:  # noqa: BLE001 - guarantee signal emission on failure
            result = StorageAnalysisResult(
                request_id=self._request_id,
                root=self._root_path,
                root_error=f"Unexpected storage analysis error: {exc}",
                cancelled=self._cancel_event.is_set(),
                partial=True,
            )
        finally:
            self.finished.emit(result)


class _StorageScanThread(QThread):
    """Unparented QThread executing `_StorageScanWorker.run` without a worker event loop.

    Keeping worker QObject affinity on the GUI thread guarantees destruction runs only on
    the GUI thread after `thread.wait()`, preventing GIL vs Qt mutex lock inversion.
    """

    def __init__(self, worker: _StorageScanWorker) -> None:
        super().__init__()
        self._worker: _StorageScanWorker | None = worker

    def run(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.run()


class StorageScanLoader(QObject):
    """Coordinates cancellable single-active background folder storage analysis.

    Uses cooperative `threading.Event` cancellation and never calls `QThread.terminate()`.
    If an operating-system syscall (e.g., an offline network drive) blocks temporarily,
    cancellation cannot interrupt the kernel call early; `shutdown()` returns False
    non-destructively while the module-level reaper retains ownership until exit.
    """

    scan_started = Signal(int, object)
    scan_progress = Signal(object)
    scan_finished = Signal(object)
    scan_cancelled = Signal(int)
    _thread_cleaned_up = Signal()

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        scanner_fn: Callable[..., StorageAnalysisResult] = analyze_folder,
    ) -> None:
        super().__init__(parent)
        self._scanner_fn = scanner_fn
        self._current_request_id: int = 0
        self._deliver_cancelled_id: int | None = None
        self._active_thread: QThread | None = None
        self._active_worker: _StorageScanWorker | None = None
        self._active_request_id: int | None = None
        self._active_cancel_event: threading.Event | None = None
        self._pending_scan: tuple[int, Path, int, bool, float, int] | None = None
        self._shutting_down: bool = False

    def is_busy(self) -> bool:
        """Return True while a scan thread is running or queued."""
        return self._active_thread is not None or self._pending_scan is not None

    def current_request_id(self) -> int:
        """Return the latest issued scan request ID."""
        return self._current_request_id

    def request_scan(
        self,
        root_path: Path | str,
        *,
        top_n: int = 100,
        include_hidden: bool = True,
        progress_interval_s: float = 0.12,
        chunk_size: int = DEFAULT_WORK_CHUNK_SIZE,
    ) -> int:
        """Cancel any active scan cleanly and start analyzing `root_path` off the GUI thread."""
        if self._shutting_down:
            return self._current_request_id

        target = root_path if isinstance(root_path, Path) else Path(root_path)
        self._current_request_id += 1
        req_id = self._current_request_id
        self._deliver_cancelled_id = None

        if self._active_cancel_event is not None:
            self._active_cancel_event.set()

        self._pending_scan = (
            req_id,
            target,
            top_n,
            include_hidden,
            progress_interval_s,
            chunk_size,
        )
        self.scan_started.emit(req_id, target)

        if self._active_thread is None:
            self._start_pending_scan()
        return req_id

    def cancel(self) -> None:
        """Cooperatively cancel an active scan while allowing its partial result delivery."""
        if self._shutting_down:
            self._pending_scan = None
            if self._active_cancel_event is not None:
                self._active_cancel_event.set()
            return

        if self._active_thread is None:
            if self._pending_scan is not None:
                cancelled_id = self._pending_scan[0]
                self._pending_scan = None
                self._current_request_id += 1
                self.scan_cancelled.emit(cancelled_id)
            return

        cancelled_pending_id = self._pending_scan[0] if self._pending_scan is not None else None
        self._pending_scan = None
        if (
            self._active_request_id is not None
            and self._active_request_id == self._current_request_id
        ):
            self._deliver_cancelled_id = self._active_request_id
            emitted_id = self._active_request_id
        else:
            self._deliver_cancelled_id = None
            self._current_request_id += 1
            emitted_id = cancelled_pending_id if cancelled_pending_id is not None else self._current_request_id

        if self._active_cancel_event is not None:
            self._active_cancel_event.set()
        self.scan_cancelled.emit(emitted_id)

    def shutdown(self, *, timeout_ms: int = 3000) -> bool:
        """Cooperatively cancel any active scan and wait up to `timeout_ms` for exit."""
        self._shutting_down = True
        self._deliver_cancelled_id = None
        self._current_request_id += 1
        self._pending_scan = None
        if self._active_cancel_event is not None:
            self._active_cancel_event.set()

        if self._active_thread is None:
            return True

        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        self._thread_cleaned_up.connect(loop.quit)

        try:
            timer.start(max(10, timeout_ms))
            while self._active_thread is not None and timer.isActive():
                loop.exec()
                if self._active_thread is None:
                    break
        finally:
            timer.stop()
            try:
                timer.timeout.disconnect(loop.quit)
            except (RuntimeError, TypeError):
                pass
            try:
                self._thread_cleaned_up.disconnect(loop.quit)
            except (RuntimeError, TypeError):
                pass
            timer.deleteLater()
            loop.deleteLater()

        return self._active_thread is None

    def _start_pending_scan(self) -> None:
        if self._shutting_down or self._pending_scan is None or self._active_thread is not None:
            return

        req_id, path, top_n, include_hidden, progress_interval_s, chunk_size = self._pending_scan
        self._pending_scan = None

        cancel_event = threading.Event()
        # Keep worker affinity on the GUI thread so QObject teardown never runs inside a
        # background thread event loop while holding Qt internal locks against the GIL.
        worker = _StorageScanWorker(
            self._scanner_fn,
            req_id,
            path,
            top_n,
            include_hidden,
            cancel_event,
            progress_interval_s,
            chunk_size,
        )
        thread = _StorageScanThread(worker)

        self._active_thread = thread
        self._active_worker = worker
        self._active_request_id = req_id
        self._active_cancel_event = cancel_event

        reaper = _get_scan_reaper()
        _IN_FLIGHT_SCANS[id(thread)] = (thread, worker)
        worker.progress.connect(self._on_worker_progress, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._on_worker_finished, Qt.ConnectionType.QueuedConnection)
        thread.finished.connect(reaper.reap_finished_threads, Qt.ConnectionType.QueuedConnection)
        thread.finished.connect(self._on_thread_finished, Qt.ConnectionType.QueuedConnection)
        thread.start()

    @Slot(object)
    def _on_worker_progress(self, progress_obj: object) -> None:
        if self._shutting_down or not isinstance(progress_obj, StorageProgress):
            return
        if progress_obj.request_id != self._current_request_id:
            return
        if self._deliver_cancelled_id == progress_obj.request_id:
            return
        self.scan_progress.emit(progress_obj)

    @Slot(object)
    def _on_worker_finished(self, result: object) -> None:
        if self._shutting_down or not isinstance(result, StorageAnalysisResult):
            return

        is_latest = result.request_id == self._current_request_id
        is_user_cancelled = (
            self._deliver_cancelled_id is not None
            and result.request_id == self._deliver_cancelled_id
        )
        if not is_latest and not is_user_cancelled:
            return

        if is_user_cancelled:
            self._deliver_cancelled_id = None
            result.cancelled = True
            result.partial = True

        self.scan_finished.emit(result)

    @Slot()
    def _on_thread_finished(self) -> None:
        thread = self._active_thread
        if thread is not None and id(thread) in _IN_FLIGHT_SCANS:
            if not thread.wait(3000):
                return
            entry = _IN_FLIGHT_SCANS.pop(id(thread), None)
            if entry is not None:
                _, worker = entry
                worker.deleteLater()
                thread.deleteLater()

        self._active_thread = None
        self._active_worker = None
        self._active_request_id = None
        self._active_cancel_event = None
        self._deliver_cancelled_id = None
        self._thread_cleaned_up.emit()

        if not self._shutting_down and self._pending_scan is not None:
            self._start_pending_scan()
