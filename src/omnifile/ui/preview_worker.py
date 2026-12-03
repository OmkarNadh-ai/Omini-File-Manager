"""Asynchronous background preview loader for text, image, and PDF files."""

from __future__ import annotations

import os
import stat
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QCoreApplication,
    QEventLoop,
    QIODevice,
    QObject,
    QSize,
    QThread,
    QTimer,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtGui import QImage, QImageReader

from omnifile.core.preview import (
    MAX_IMAGE_FILE_BYTES,
    MAX_PDF_FILE_BYTES,
    PreviewHandleError,
    PreviewKind,
    TextPreviewResult,
    inspect_preview_target,
    open_verified_regular_file,
    read_text_preview,
    validate_image_limits,
)

try:
    from PySide6.QtPdf import QPdfDocument as _QtPdfDocument
except ImportError:  # pragma: no cover - optional QtPdf build fallback
    _QtPdfDocument = None

DEFAULT_PREVIEW_MAX_SIZE = QSize(640, 640)
# Retain both (QThread, _PreviewWorker) pairs independently of PreviewLoader lifetime
# until the global GUI-thread reaper confirms the OS thread has exited.
_IN_FLIGHT_RUNS: dict[int, tuple[QThread, QObject]] = {}


class _ThreadReaper(QObject):
    """Global GUI-thread reaper ensuring unparented preview threads drain cleanly."""

    @Slot()
    def reap_finished_threads(self) -> None:
        sender = self.sender()
        if isinstance(sender, QThread):
            sender.quit()
            if sender.wait(3000):
                entry = _IN_FLIGHT_RUNS.pop(id(sender), None)
                if entry is not None:
                    _, worker = entry
                    worker.deleteLater()
                    sender.deleteLater()
            else:
                QTimer.singleShot(50, self.reap_finished_threads)
            return

        still_running = False
        for tid, (thread, worker) in list(_IN_FLIGHT_RUNS.items()):
            if not thread.isRunning():
                thread.quit()
                if thread.wait(3000):
                    _IN_FLIGHT_RUNS.pop(tid, None)
                    worker.deleteLater()
                    thread.deleteLater()
                else:
                    still_running = True
            else:
                still_running = True
        if still_running and _IN_FLIGHT_RUNS:
            QTimer.singleShot(50, self.reap_finished_threads)


_GLOBAL_REAPER: _ThreadReaper | None = None


def _get_thread_reaper() -> _ThreadReaper:
    global _GLOBAL_REAPER
    app = QCoreApplication.instance()
    if _GLOBAL_REAPER is None:
        _GLOBAL_REAPER = _ThreadReaper()
    if app is not None and _GLOBAL_REAPER.thread() != app.thread():
        _GLOBAL_REAPER.moveToThread(app.thread())
    return _GLOBAL_REAPER


def active_preview_run_count() -> int:
    """Return the number of preview thread/worker pairs not yet fully reaped."""
    return len(_IN_FLIGHT_RUNS)


@dataclass(frozen=True, slots=True)
class PreviewResult:
    """Structured preview output returned from the background worker to the GUI thread."""

    request_id: int
    path: Path
    kind: PreviewKind
    cancelled: bool = False
    text_result: TextPreviewResult | None = None
    image: QImage | None = None
    image_dimensions: tuple[int, int] | None = None
    image_format: str | None = None
    page_index: int = 0
    page_count: int = 0
    message: str | None = None
    error_code: str | None = None


def is_pdf_preview_available() -> bool:
    """Return True when PySide6.QtPdf is available in the runtime environment."""
    return _QtPdfDocument is not None


def _compute_scaled_size(orig_width: int, orig_height: int, max_size: QSize) -> QSize:
    """Compute aspect-ratio-preserving target pixel dimensions bounded by `max_size`."""
    max_w = max(1, max_size.width())
    max_h = max(1, max_size.height())
    if orig_width <= max_w and orig_height <= max_h:
        return QSize(orig_width, orig_height)
    scaled = QSize(orig_width, orig_height).scaled(max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio)
    return QSize(max(1, scaled.width()), max(1, scaled.height()))


def _read_verified_bounded_bytes(
    path: Path,
    *,
    max_bytes: int,
    size_limit_message: str,
    cancel_event: threading.Event | None = None,
) -> tuple[bytes | None, PreviewKind | None, str | None, str | None]:
    """Safely open a verified regular file, validate handle size, and read at most max_bytes."""
    try:
        lst = os.lstat(path)
        is_symlink = stat.S_ISLNK(lst.st_mode)
        expected_stat = os.stat(path) if is_symlink else lst
    except FileNotFoundError:
        return None, PreviewKind.MISSING, "File no longer exists.", "not_found"
    except PermissionError:
        return None, PreviewKind.UNAVAILABLE, "Permission denied when inspecting file.", "permission_denied"
    except OSError as exc:
        return None, PreviewKind.UNAVAILABLE, str(exc) or "File is inaccessible.", "io_error"

    if stat.S_ISDIR(expected_stat.st_mode):
        return None, PreviewKind.DIRECTORY, "Folders cannot be previewed.", "is_directory"
    if not stat.S_ISREG(expected_stat.st_mode):
        return None, PreviewKind.UNAVAILABLE, "Only regular files can be previewed.", "not_regular_file"

    if cancel_event is not None and cancel_event.is_set():
        return None, None, None, "cancelled"

    try:
        with open_verified_regular_file(path, expected_stat) as handle:
            fst = os.fstat(handle.fileno())
            if fst.st_size > max_bytes:
                return None, PreviewKind.UNAVAILABLE, size_limit_message, "file_too_large"
            chunk = handle.read(max_bytes + 1)
    except PreviewHandleError as exc:
        return None, PreviewKind.UNAVAILABLE, str(exc), exc.error_code
    except FileNotFoundError:
        return None, PreviewKind.MISSING, "File no longer exists.", "not_found"
    except PermissionError:
        return None, PreviewKind.UNAVAILABLE, "Permission denied when reading file.", "permission_denied"
    except OSError as exc:
        return None, PreviewKind.UNAVAILABLE, str(exc) or "Could not read file for preview.", "io_error"

    if len(chunk) > max_bytes:
        return None, PreviewKind.UNAVAILABLE, size_limit_message, "file_too_large"

    return chunk, None, None, None


def _load_text_result(path: Path, request_id: int) -> PreviewResult:
    text_res = read_text_preview(path)
    return PreviewResult(
        request_id=request_id,
        path=path,
        kind=text_res.kind,
        text_result=text_res,
        message=text_res.message,
        error_code=text_res.error_code,
    )


def _load_image_result(
    path: Path,
    request_id: int,
    max_size: QSize,
    cancel_event: threading.Event | None,
) -> PreviewResult:
    limit_mb = MAX_IMAGE_FILE_BYTES // (1024 * 1024)
    raw, err_kind, err_msg, err_code = _read_verified_bounded_bytes(
        path,
        max_bytes=MAX_IMAGE_FILE_BYTES,
        size_limit_message=f"Image exceeds the {limit_mb} MB preview file-size limit.",
        cancel_event=cancel_event,
    )
    if err_code == "cancelled":
        return PreviewResult(request_id=request_id, path=path, kind=PreviewKind.IMAGE, cancelled=True)
    if raw is None or err_kind is not None:
        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=err_kind or PreviewKind.UNAVAILABLE,
            message=err_msg,
            error_code=err_code,
        )

    if cancel_event is not None and cancel_event.is_set():
        return PreviewResult(request_id=request_id, path=path, kind=PreviewKind.IMAGE, cancelled=True)

    byte_array = QByteArray(raw)
    buf = QBuffer(byte_array)
    if not buf.open(QIODevice.OpenModeFlag.ReadOnly):
        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=PreviewKind.UNAVAILABLE,
            message="Could not open image buffer for decoding.",
            error_code="io_error",
        )

    try:
        reader = QImageReader(buf)
        reader.setAutoTransform(True)
        orig_size = reader.size()
        fmt_bytes = bytes(reader.format())
        image_format = fmt_bytes.decode("ascii", errors="ignore").upper() or None

        if not orig_size.isValid() or orig_size.width() <= 0 or orig_size.height() <= 0:
            detail = reader.errorString()
            return PreviewResult(
                request_id=request_id,
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                message=f"Corrupted or unreadable image file ({detail})." if detail else "Corrupted or unreadable image file.",
                error_code="corrupt_image",
            )

        orig_w = orig_size.width()
        orig_h = orig_size.height()
        ok, limit_msg = validate_image_limits(
            file_size_bytes=len(raw),
            width=orig_w,
            height=orig_h,
        )
        if not ok:
            return PreviewResult(
                request_id=request_id,
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                message=limit_msg,
                error_code="image_too_large",
            )

        target_size = _compute_scaled_size(orig_w, orig_h, max_size)
        if target_size != orig_size:
            reader.setScaledSize(target_size)

        if cancel_event is not None and cancel_event.is_set():
            return PreviewResult(request_id=request_id, path=path, kind=PreviewKind.IMAGE, cancelled=True)

        image = reader.read()
        if image.isNull():
            detail = reader.errorString() or "Unsupported or corrupted image data."
            return PreviewResult(
                request_id=request_id,
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                message=f"Could not decode image: {detail}",
                error_code="corrupt_image",
            )

        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=PreviewKind.IMAGE,
            image=image,
            image_dimensions=(orig_w, orig_h),
            image_format=image_format,
        )
    finally:
        buf.close()


def _load_pdf_result(
    path: Path,
    request_id: int,
    page_index: int,
    max_size: QSize,
    cancel_event: threading.Event | None,
) -> PreviewResult:
    pdf_cls = _QtPdfDocument
    if pdf_cls is None:
        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=PreviewKind.UNSUPPORTED,
            message="PDF preview is unavailable because PySide6 QtPdf is not installed.",
            error_code="pdf_backend_unavailable",
        )

    if page_index < 0:
        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=PreviewKind.UNAVAILABLE,
            page_index=page_index,
            message=f"Invalid PDF page number ({page_index + 1}).",
            error_code="invalid_page_index",
        )

    limit_mb = MAX_PDF_FILE_BYTES // (1024 * 1024)
    raw, err_kind, err_msg, err_code = _read_verified_bounded_bytes(
        path,
        max_bytes=MAX_PDF_FILE_BYTES,
        size_limit_message=f"PDF exceeds the {limit_mb} MB preview file-size limit.",
        cancel_event=cancel_event,
    )
    if err_code == "cancelled":
        return PreviewResult(request_id=request_id, path=path, kind=PreviewKind.PDF, cancelled=True)
    if raw is None or err_kind is not None:
        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=err_kind or PreviewKind.UNAVAILABLE,
            message=err_msg,
            error_code=err_code,
        )

    if cancel_event is not None and cancel_event.is_set():
        return PreviewResult(request_id=request_id, path=path, kind=PreviewKind.PDF, cancelled=True)

    byte_array = QByteArray(raw)
    buf = QBuffer(byte_array)
    if not buf.open(QIODevice.OpenModeFlag.ReadOnly):
        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=PreviewKind.UNAVAILABLE,
            message="Could not open PDF buffer for rendering.",
            error_code="io_error",
        )

    # Create, use, and release QPdfDocument strictly inside this worker thread.
    doc = pdf_cls()
    try:
        doc.load(buf)
        if cancel_event is not None and cancel_event.is_set():
            return PreviewResult(request_id=request_id, path=path, kind=PreviewKind.PDF, cancelled=True)

        if doc.status() != pdf_cls.Status.Ready:
            pdf_err = doc.error()
            if pdf_err in {
                pdf_cls.Error.IncorrectPassword,
                pdf_cls.Error.UnsupportedSecurityScheme,
            }:
                return PreviewResult(
                    request_id=request_id,
                    path=path,
                    kind=PreviewKind.UNAVAILABLE,
                    message="This PDF is password-protected or encrypted and cannot be previewed.",
                    error_code="pdf_password_protected",
                )
            return PreviewResult(
                request_id=request_id,
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                message="Corrupted or unreadable PDF document.",
                error_code="corrupt_pdf",
            )

        page_count = doc.pageCount()
        if page_count <= 0:
            return PreviewResult(
                request_id=request_id,
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                page_count=0,
                message="This PDF document contains no pages.",
                error_code="empty_pdf",
            )

        if page_index >= page_count:
            return PreviewResult(
                request_id=request_id,
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                page_index=page_index,
                page_count=page_count,
                message=f"Requested PDF page {page_index + 1} is out of range (1–{page_count}).",
                error_code="invalid_page_index",
            )

        target_page = page_index
        pt_size = doc.pagePointSize(target_page)
        pt_w = max(1, int(round(pt_size.width()))) if pt_size.isValid() else max_size.width()
        pt_h = max(1, int(round(pt_size.height()))) if pt_size.isValid() else max_size.height()
        render_size = _compute_scaled_size(pt_w, pt_h, max_size)

        if cancel_event is not None and cancel_event.is_set():
            return PreviewResult(request_id=request_id, path=path, kind=PreviewKind.PDF, cancelled=True)

        rendered = doc.render(target_page, render_size)
        if rendered.isNull():
            return PreviewResult(
                request_id=request_id,
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                message="Could not render PDF page.",
                error_code="corrupt_pdf",
            )

        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=PreviewKind.PDF,
            image=rendered,
            page_index=target_page,
            page_count=page_count,
        )
    finally:
        doc.close()
        buf.close()


def load_preview_sync(
    path: Path,
    *,
    request_id: int,
    page_index: int = 0,
    max_size: QSize = DEFAULT_PREVIEW_MAX_SIZE,
    cancel_event: threading.Event | None = None,
) -> PreviewResult:
    """Inspect `path` and produce a bounded PreviewResult off the GUI thread."""
    if cancel_event is not None and cancel_event.is_set():
        return PreviewResult(request_id=request_id, path=path, kind=PreviewKind.UNAVAILABLE, cancelled=True)

    try:
        inspection = inspect_preview_target(path)
        if inspection.kind == PreviewKind.TEXT:
            return _load_text_result(path, request_id)
        if inspection.kind == PreviewKind.IMAGE:
            return _load_image_result(path, request_id, max_size, cancel_event)
        if inspection.kind == PreviewKind.PDF:
            return _load_pdf_result(path, request_id, page_index, max_size, cancel_event)
        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=inspection.kind,
            message=inspection.message,
            error_code=inspection.error_code,
        )
    except Exception as exc:  # noqa: BLE001 - guarantee structured error result from worker
        return PreviewResult(
            request_id=request_id,
            path=path,
            kind=PreviewKind.UNAVAILABLE,
            message=f"Unexpected error loading preview: {exc}",
            error_code="unexpected_error",
        )


class _PreviewWorker(QObject):
    """Single-task worker executed inside a managed QThread."""

    finished = Signal(object)

    def __init__(
        self,
        loader_fn: Callable[..., PreviewResult],
        request_id: int,
        path: Path,
        page_index: int,
        max_size: QSize,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self._loader_fn = loader_fn
        self._request_id = request_id
        self._path = path
        self._page_index = page_index
        self._max_size = QSize(max_size)
        self._cancel_event = cancel_event

    @Slot()
    def run(self) -> None:
        try:
            if self._cancel_event.is_set():
                result = PreviewResult(
                    request_id=self._request_id,
                    path=self._path,
                    kind=PreviewKind.UNAVAILABLE,
                    cancelled=True,
                )
            else:
                result = self._loader_fn(
                    self._path,
                    request_id=self._request_id,
                    page_index=self._page_index,
                    max_size=self._max_size,
                    cancel_event=self._cancel_event,
                )
        except Exception as exc:  # noqa: BLE001 - worker must never die without emitting
            result = PreviewResult(
                request_id=self._request_id,
                path=self._path,
                kind=PreviewKind.UNAVAILABLE,
                message=f"Unexpected error loading preview: {exc}",
                error_code="unexpected_error",
            )
        finally:
            self.finished.emit(result)


class _PreviewThread(QThread):
    """Unparented QThread running `_PreviewWorker.run` without a background Qt event loop.

    Keeping `_PreviewWorker` on the GUI thread ensures C++/Shiboken QObject destruction
    runs only on the GUI thread after `thread.wait()`, avoiding GIL vs QBasicMutex inversion.
    """

    def __init__(self, worker: _PreviewWorker) -> None:
        super().__init__()
        self._worker: _PreviewWorker | None = worker

    def run(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.run()


class PreviewLoader(QObject):
    """Coordinates debounced/latest-wins async preview loading on a single managed QThread."""

    preview_started = Signal(int, object)
    preview_ready = Signal(object)
    _thread_cleaned_up = Signal()

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        loader_fn: Callable[..., PreviewResult] = load_preview_sync,
    ) -> None:
        super().__init__(parent)
        self._loader_fn = loader_fn
        self._current_request_id: int = 0
        self._active_thread: QThread | None = None
        self._active_worker: _PreviewWorker | None = None
        self._active_cancel_event: threading.Event | None = None
        self._pending_request: tuple[int, Path, int, QSize] | None = None
        self._shutting_down: bool = False

    def is_busy(self) -> bool:
        """Return True while a background preview QThread has not yet finished."""
        return self._active_thread is not None or self._pending_request is not None

    def current_request_id(self) -> int:
        """Return the latest issued preview request ID."""
        return self._current_request_id

    def request_preview(
        self,
        path: Path | str,
        *,
        page_index: int = 0,
        max_size: QSize = DEFAULT_PREVIEW_MAX_SIZE,
    ) -> int:
        """Schedule an asynchronous preview load, superseding any in-flight request."""
        if self._shutting_down:
            return self._current_request_id

        target = path if isinstance(path, Path) else Path(path)
        self._current_request_id += 1
        req_id = self._current_request_id

        if self._active_cancel_event is not None:
            self._active_cancel_event.set()

        self._pending_request = (req_id, target, page_index, QSize(max_size))
        self.preview_started.emit(req_id, target)

        if self._active_thread is None:
            self._start_pending_request()
        return req_id

    def cancel(self) -> None:
        """Cancel any pending or active preview request and invalidate stale results."""
        self._current_request_id += 1
        self._pending_request = None
        if self._active_cancel_event is not None:
            self._active_cancel_event.set()

    def shutdown(self, *, timeout_ms: int = 3000) -> bool:
        """Cancel active/pending work and wait safely until the QThread finishes.

        Returns True only when no QThread remains running; returns False on timeout
        while preserving thread ownership so a retry can finish safely later.
        """
        self._shutting_down = True
        self.cancel()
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

    def _start_pending_request(self) -> None:
        if self._shutting_down or self._pending_request is None or self._active_thread is not None:
            return

        req_id, path, page_index, max_size = self._pending_request
        self._pending_request = None

        cancel_event = threading.Event()
        # Keep worker affinity on the GUI thread so QObject teardown never runs inside a
        # background thread event loop while holding Qt internal locks against the GIL.
        worker = _PreviewWorker(
            self._loader_fn,
            req_id,
            path,
            page_index,
            max_size,
            cancel_event,
        )
        thread = _PreviewThread(worker)

        self._active_thread = thread
        self._active_worker = worker
        self._active_cancel_event = cancel_event

        reaper = _get_thread_reaper()
        _IN_FLIGHT_RUNS[id(thread)] = (thread, worker)
        worker.finished.connect(self._on_worker_finished, Qt.ConnectionType.QueuedConnection)
        # Global reaper cleans up (thread, worker) safely on the GUI thread after thread.wait().
        thread.finished.connect(reaper.reap_finished_threads, Qt.ConnectionType.QueuedConnection)
        thread.finished.connect(self._on_thread_finished, Qt.ConnectionType.QueuedConnection)
        thread.start()

    @Slot(object)
    def _on_worker_finished(self, result: object) -> None:
        if (
            not self._shutting_down
            and isinstance(result, PreviewResult)
            and not result.cancelled
            and result.request_id == self._current_request_id
        ):
            self.preview_ready.emit(result)

    @Slot()
    def _on_thread_finished(self) -> None:
        thread = self._active_thread
        if thread is not None and id(thread) in _IN_FLIGHT_RUNS:
            # Ensure global reaper drains before clearing loader state if needed.
            if not thread.wait(3000):
                return
            entry = _IN_FLIGHT_RUNS.pop(id(thread), None)
            if entry is not None:
                _, worker = entry
                worker.deleteLater()
                thread.deleteLater()

        self._active_thread = None
        self._active_worker = None
        self._active_cancel_event = None
        self._thread_cleaned_up.emit()

        if not self._shutting_down and self._pending_request is not None:
            self._start_pending_request()
