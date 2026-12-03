"""Stage 6 Step 3 GUI tests for PreviewLoader and PreviewWidget."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QSize, QTimer, Qt
from PySide6.QtGui import QColor, QImage, QPageSize, QPainter, QPdfWriter
from PySide6.QtWidgets import QApplication

from omnifile.core.preview import MAX_IMAGE_FILE_BYTES, PreviewKind
from omnifile.ui import preview_worker
from omnifile.ui.preview_widget import PreviewWidget
from omnifile.ui.preview_worker import PreviewLoader, PreviewResult, is_pdf_preview_available

# Minimal valid 1x1 GIF89a bytes (Qt ships qgif read plugin without GIF encoder)
_MINIMAL_GIF_BYTES = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\x00\x00\x00\x00\x00"
    b"!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00"
    b"\x02\x02D\x01\x00;"
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_until_idle(widget: PreviewWidget, qapp: QApplication, *, timeout_s: float = 4.0) -> None:
    deadline = time.monotonic() + timeout_s
    while widget.is_busy() and time.monotonic() < deadline:
        time.sleep(0.02)
        qapp.processEvents()
    qapp.processEvents()
    assert widget.is_busy() is False


def _write_test_image(path: Path, width: int, height: int, fmt: str) -> None:
    img = QImage(width, height, QImage.Format.Format_RGBA8888)
    img.fill(QColor("#2563eb"))
    assert img.save(str(path), fmt) is True


def _write_multipage_pdf(path: Path, pages: int = 2) -> None:
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    painter = QPainter(writer)
    for idx in range(pages):
        if idx > 0:
            writer.newPage()
        painter.drawText(100, 100, f"OmniFile PDF Page {idx + 1}")
    painter.end()


def test_text_and_truncated_text_preview(qapp: QApplication, tmp_path: Path) -> None:
    widget = PreviewWidget()
    widget.show()
    qapp.processEvents()

    note = tmp_path / "readme.md"
    note.write_text("# Heading\nLine 2\n", encoding="utf-8")
    widget.request_preview(note)
    assert widget.current_state() == "loading"
    _wait_until_idle(widget, qapp)

    assert widget.current_state() == "text"
    assert widget._text_edit.isReadOnly() is True  # noqa: SLF001
    assert "# Heading" in widget._text_edit.toPlainText()  # noqa: SLF001
    assert widget._text_truncation_label.isHidden() is True  # noqa: SLF001

    big_log = tmp_path / "huge.log"
    big_log.write_text("\n".join(f"entry {i}" for i in range(250)), encoding="utf-8")
    widget.request_preview(big_log)
    _wait_until_idle(widget, qapp)

    assert widget.current_state() == "text"
    assert widget._text_truncation_label.isHidden() is False  # noqa: SLF001
    assert "200 lines" in widget.displayed_message()

    assert widget.shutdown() is True
    widget.close()


def test_image_preview_formats_and_aspect_ratio(qapp: QApplication, tmp_path: Path) -> None:
    widget = PreviewWidget()
    widget.resize(280, 420)
    widget.show()
    qapp.processEvents()

    for ext, fmt in (("png", "PNG"), ("jpg", "JPG"), ("bmp", "BMP"), ("webp", "WEBP")):
        img_path = tmp_path / f"sample.{ext}"
        _write_test_image(img_path, 320, 160, fmt)
        widget.request_preview(img_path)
        _wait_until_idle(widget, qapp)

        assert widget.current_state() == "image"
        pix = widget._image_label.pixmap()  # noqa: SLF001
        assert not pix.isNull()
        # Preserve 2:1 aspect ratio
        assert abs((pix.width() / pix.height()) - 2.0) < 0.1
        assert "320 × 160 px" in widget._image_meta_label.text()  # noqa: SLF001

    gif_path = tmp_path / "tiny.gif"
    gif_path.write_bytes(_MINIMAL_GIF_BYTES)
    widget.request_preview(gif_path)
    _wait_until_idle(widget, qapp)
    assert widget.current_state() == "image"
    assert "1 × 1 px" in widget._image_meta_label.text()  # noqa: SLF001

    assert widget.shutdown() is True
    widget.close()


def test_oversized_corrupt_and_unsupported_previews(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget = PreviewWidget()
    widget.show()
    qapp.processEvents()

    # 1. Corrupt PNG bytes -> error state
    corrupt_png = tmp_path / "broken.png"
    corrupt_png.write_bytes(b"\x89PNG\r\n\x1a\ncorrupt-payload")
    widget.request_preview(corrupt_png)
    _wait_until_idle(widget, qapp)
    assert widget.current_state() == "error"
    assert "corrupt" in widget.displayed_message().lower() or "unreadable" in widget.displayed_message().lower()

    # 2. Unsupported binary extension -> unsupported state
    exe_file = tmp_path / "setup.exe"
    exe_file.write_bytes(b"MZ")
    widget.request_preview(exe_file)
    _wait_until_idle(widget, qapp)
    assert widget.current_state() == "unsupported"
    assert ".exe" in widget.displayed_message()

    # 3. Oversized image dimensions rejected before QImageReader.read()
    wide_png = tmp_path / "too_wide.png"
    _write_test_image(wide_png, 200, 100, "PNG")
    orig_size_fn = preview_worker.QImageReader.size
    read_called = {"flag": False}
    orig_read_fn = preview_worker.QImageReader.read

    def huge_size(self):  # noqa: ARG001
        return QSize(20_000, 100)

    def spy_read(self):
        read_called["flag"] = True
        return orig_read_fn(self)

    monkeypatch.setattr(preview_worker.QImageReader, "size", huge_size)
    monkeypatch.setattr(preview_worker.QImageReader, "read", spy_read)
    widget.request_preview(wide_png)
    _wait_until_idle(widget, qapp)
    assert widget.current_state() == "error"
    assert "dimensions" in widget.displayed_message().lower()
    assert read_called["flag"] is False
    monkeypatch.undo()
    assert orig_size_fn is not None

    # 4. Oversized file size detected from opened file handle (fstat)
    real_fstat = preview_worker.os.fstat

    def huge_fstat(fd):
        st = real_fstat(fd)
        return SimpleNamespace(
            st_mode=st.st_mode,
            st_size=MAX_IMAGE_FILE_BYTES + 1,
            st_dev=st.st_dev,
            st_ino=st.st_ino,
        )

    monkeypatch.setattr(preview_worker.os, "fstat", huge_fstat)
    widget.request_preview(wide_png)
    _wait_until_idle(widget, qapp)
    assert widget.current_state() == "error"
    assert "limit" in widget.displayed_message().lower()

    assert widget.shutdown() is True
    widget.close()


def test_pdf_preview_navigation_and_qtpdf_unavailable_fallback(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf_path = tmp_path / "manual.pdf"
    _write_multipage_pdf(pdf_path, pages=2)

    widget = PreviewWidget()
    widget.show()
    qapp.processEvents()

    if is_pdf_preview_available():
        pdf_thread_ids: list[tuple[str, int]] = []
        main_tid = threading.get_ident()
        real_pdf_cls = preview_worker._QtPdfDocument  # noqa: SLF001

        class SpyPdfDocument(real_pdf_cls):  # type: ignore[misc, valid-type]
            def __init__(self) -> None:
                pdf_thread_ids.append(("init", threading.get_ident()))
                super().__init__()

            def render(self, *args, **kwargs):
                pdf_thread_ids.append(("render", threading.get_ident()))
                return super().render(*args, **kwargs)

            def close(self) -> None:
                pdf_thread_ids.append(("close", threading.get_ident()))
                super().close()

        monkeypatch.setattr(preview_worker, "_QtPdfDocument", SpyPdfDocument)
        widget.request_preview(pdf_path)
        _wait_until_idle(widget, qapp)

        assert widget.current_state() == "pdf"
        assert len(pdf_thread_ids) == 3
        assert [op for op, _tid in pdf_thread_ids] == ["init", "render", "close"]
        tids = {tid for _op, tid in pdf_thread_ids}
        assert len(tids) == 1
        assert main_tid not in tids
        monkeypatch.undo()
        assert not widget._pdf_image_label.pixmap().isNull()  # noqa: SLF001
        assert widget._pdf_page_label.text() == "Page 1 of 2"  # noqa: SLF001
        assert widget._pdf_prev_btn.isEnabled() is False  # noqa: SLF001
        assert widget._pdf_next_btn.isEnabled() is True  # noqa: SLF001

        # Navigate to page 2 asynchronously
        widget._pdf_next_btn.click()  # noqa: SLF001
        _wait_until_idle(widget, qapp)
        assert widget.current_state() == "pdf"
        assert widget._pdf_page_label.text() == "Page 2 of 2"  # noqa: SLF001
        assert widget._pdf_prev_btn.isEnabled() is True  # noqa: SLF001
        assert widget._pdf_next_btn.isEnabled() is False  # noqa: SLF001

        # Navigate back to page 1
        widget._pdf_prev_btn.click()  # noqa: SLF001
        _wait_until_idle(widget, qapp)
        assert widget._pdf_page_label.text() == "Page 1 of 2"  # noqa: SLF001

        # Corrupted PDF reports error cleanly
        bad_pdf = tmp_path / "corrupt.pdf"
        bad_pdf.write_bytes(b"%PDF-1.4\nnot-a-valid-pdf")
        widget.request_preview(bad_pdf)
        _wait_until_idle(widget, qapp)
        assert widget.current_state() == "error"
        assert "pdf" in widget.displayed_message().lower()

    # Fallback when QtPdf backend is unavailable
    monkeypatch.setattr(preview_worker, "_QtPdfDocument", None)
    widget.request_preview(pdf_path)
    _wait_until_idle(widget, qapp)
    assert widget.current_state() == "unsupported"
    assert "qtpdf" in widget.displayed_message().lower()

    assert widget.shutdown() is True
    widget.close()


def test_stale_request_rejection_cancellation_worker_exception_and_shutdown(
    qapp: QApplication, tmp_path: Path
) -> None:
    slow_file = tmp_path / "slow.txt"
    fast_file = tmp_path / "fast.txt"
    slow_file.write_text("slow", encoding="utf-8")
    fast_file.write_text("fast", encoding="utf-8")

    slow_entered = threading.Event()
    release_slow = threading.Event()
    delivered_ids: list[int] = []

    def gated_loader(path: Path, *, request_id: int, page_index: int, max_size: QSize, cancel_event: threading.Event):  # noqa: ARG001
        if path == slow_file:
            slow_entered.set()
            release_slow.wait(timeout=2.0)
            # Even if returned without cancelled=True, PreviewLoader must discard stale request_id
            return PreviewResult(
                request_id=request_id,
                path=path,
                kind=PreviewKind.TEXT,
                message=None,
            )
        return preview_worker.load_preview_sync(
            path,
            request_id=request_id,
            page_index=page_index,
            max_size=max_size,
            cancel_event=cancel_event,
        )

    loader = PreviewLoader(loader_fn=gated_loader)
    loader.preview_ready.connect(lambda res: delivered_ids.append(res.request_id))
    widget = PreviewWidget(loader=loader)
    widget.show()
    qapp.processEvents()

    # 1. Request 1 blocked, superseded by Request 2 -> stale Request 1 discarded
    req1 = widget.request_preview(slow_file)
    assert slow_entered.wait(timeout=2.0) is True
    req2 = widget.request_preview(fast_file)
    assert req2 > req1
    release_slow.set()
    _wait_until_idle(widget, qapp)

    assert delivered_ids == [req2]
    assert widget.current_state() == "text"
    assert widget._text_edit.toPlainText() == "fast"  # noqa: SLF001

    # 2. Cancellation via widget.clear() discards active blocked request
    slow_entered.clear()
    release_slow.clear()
    delivered_ids.clear()

    widget.request_preview(slow_file)
    assert slow_entered.wait(timeout=2.0) is True
    widget.clear()
    assert widget.current_state() == "empty"
    release_slow.set()
    _wait_until_idle(widget, qapp)
    assert delivered_ids == []
    assert widget.current_state() == "empty"

    # 3. Worker raising unexpected exception produces structured error state
    def exploding_loader(*_args, **kwargs):
        raise RuntimeError("boom")

    err_loader = PreviewLoader(loader_fn=exploding_loader)
    err_widget = PreviewWidget(loader=err_loader)
    err_widget.request_preview(fast_file)
    _wait_until_idle(err_widget, qapp)
    assert err_widget.current_state() == "error"
    assert "boom" in err_widget.displayed_message()
    assert err_widget.shutdown() is True
    err_widget.close()

    # 4. Safe shutdown while worker is running waits cleanly without QThread errors
    slow_entered.clear()
    release_slow.clear()
    widget.request_preview(slow_file)
    assert slow_entered.wait(timeout=2.0) is True
    threading.Timer(0.05, release_slow.set).start()
    assert widget.shutdown(timeout_ms=2000) is True
    assert widget.is_busy() is False
    widget.close()


def test_small_images_not_upscaled_and_pdf_invalid_or_zero_page_errors(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget = PreviewWidget()
    widget.resize(300, 420)
    widget.show()
    qapp.processEvents()

    # 1. Small image (48x32) and 1x1 GIF must not be upscaled beyond native size
    small_png = tmp_path / "small.png"
    _write_test_image(small_png, 48, 32, "PNG")
    widget.request_preview(small_png)
    _wait_until_idle(widget, qapp)
    assert widget.current_state() == "image"
    pix = widget._image_label.pixmap()  # noqa: SLF001
    assert (pix.width(), pix.height()) == (48, 32)

    gif_path = tmp_path / "tiny.gif"
    gif_path.write_bytes(_MINIMAL_GIF_BYTES)
    widget.request_preview(gif_path)
    _wait_until_idle(widget, qapp)
    gif_pix = widget._image_label.pixmap()  # noqa: SLF001
    assert (gif_pix.width(), gif_pix.height()) == (1, 1)

    # 2. Negative and out-of-range PDF page indices return explicit errors (no silent clamping)
    if is_pdf_preview_available():
        pdf_path = tmp_path / "two_pages.pdf"
        _write_multipage_pdf(pdf_path, pages=2)

        neg_res = preview_worker.load_preview_sync(pdf_path, request_id=1, page_index=-1)
        assert neg_res.error_code == "invalid_page_index"
        widget.request_preview(pdf_path, page_index=-2)
        _wait_until_idle(widget, qapp)
        assert widget.current_state() == "error"
        assert "invalid" in widget.displayed_message().lower()

        oor_res = preview_worker.load_preview_sync(pdf_path, request_id=2, page_index=5)
        assert oor_res.error_code == "invalid_page_index"
        widget.request_preview(pdf_path, page_index=99)
        _wait_until_idle(widget, qapp)
        assert widget.current_state() == "error"
        assert "out of range" in widget.displayed_message().lower()

        # 3. Zero-page PDF handled gracefully
        real_pdf_cls = preview_worker._QtPdfDocument  # noqa: SLF001

        class ZeroPagePdf(real_pdf_cls):  # type: ignore[misc, valid-type]
            def pageCount(self) -> int:
                return 0

        monkeypatch.setattr(preview_worker, "_QtPdfDocument", ZeroPagePdf)
        widget.request_preview(pdf_path)
        _wait_until_idle(widget, qapp)
        assert widget.current_state() == "error"
        assert "no pages" in widget.displayed_message().lower()
        monkeypatch.undo()

    assert widget.close() is True


def test_rapid_coalescing_close_timeout_retry_and_image_pdf_cancellation(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = []
    for idx in range(5):
        f = tmp_path / f"item_{idx}.txt"
        f.write_text(f"body-{idx}", encoding="utf-8")
        files.append(f)

    first_started = threading.Event()
    release_first = threading.Event()
    loaded_names: list[str] = []

    def coalescing_loader(path: Path, *, request_id: int, page_index: int, max_size: QSize, cancel_event: threading.Event):
        loaded_names.append(path.name)
        if path == files[0]:
            first_started.set()
            release_first.wait(timeout=2.0)
        return preview_worker.load_preview_sync(
            path,
            request_id=request_id,
            page_index=page_index,
            max_size=max_size,
            cancel_event=cancel_event,
        )

    # 1. Three+ rapid requests coalesce intermediate pending items, rendering only the latest
    loader = PreviewLoader(loader_fn=coalescing_loader)
    widget = PreviewWidget(loader=loader, shutdown_wait_ms=40)
    widget.show()
    qapp.processEvents()

    widget.request_preview(files[0])
    assert first_started.wait(timeout=2.0) is True
    widget.request_preview(files[1])
    widget.request_preview(files[2])
    widget.request_preview(files[3])
    widget.request_preview(files[4])
    release_first.set()
    _wait_until_idle(widget, qapp)

    assert loaded_names == ["item_0.txt", "item_4.txt"]
    assert widget.current_state() == "text"
    assert widget._text_edit.toPlainText() == "body-4"  # noqa: SLF001

    # 2. Shutdown timeout returns False, preserves thread ownership, prevents pending start, and retry succeeds
    first_started.clear()
    release_first.clear()
    loaded_names.clear()

    widget.request_preview(files[0])
    assert first_started.wait(timeout=2.0) is True
    widget.request_preview(files[4])  # Queued as _pending_request while files[0] is blocked

    # Close hits short 40ms timeout -> refused cleanly, running thread retained
    # Nested close() during shutdown loop must not trigger duplicate shutdown/cleanup
    shutdown_calls = 0
    orig_shutdown = widget.shutdown

    def spy_shutdown(*, timeout_ms: int = 3000) -> bool:
        nonlocal shutdown_calls
        shutdown_calls += 1
        return orig_shutdown(timeout_ms=timeout_ms)

    monkeypatch.setattr(widget, "shutdown", spy_shutdown)
    QTimer.singleShot(10, widget.close)
    assert widget.close() is False
    assert shutdown_calls == 1
    monkeypatch.undo()
    assert loader.is_busy() is True
    assert loader._active_thread is not None  # noqa: SLF001
    assert loader._active_thread.isRunning() is True  # noqa: SLF001
    assert loader._pending_request is None  # noqa: SLF001

    # Repeated close while still blocked remains safe
    assert widget.close() is False

    # Release blocked worker -> retry shutdown/close completes and pending files[4] never runs
    release_first.set()
    deadline = time.monotonic() + 2.0
    while loader.is_busy() and time.monotonic() < deadline:
        time.sleep(0.01)
        qapp.processEvents()
    assert loader.shutdown(timeout_ms=1000) is True
    assert loader._active_thread is None  # noqa: SLF001
    assert loaded_names == ["item_0.txt"]
    assert widget.close() is True

    # 3. Close during active decoding completes cleanly when worker finishes within timeout
    gate_started = threading.Event()
    gate_release = threading.Event()

    def close_during_load(path: Path, *, request_id: int, page_index: int, max_size: QSize, cancel_event: threading.Event):
        gate_started.set()
        gate_release.wait(timeout=2.0)
        return preview_worker.load_preview_sync(
            path,
            request_id=request_id,
            page_index=page_index,
            max_size=max_size,
            cancel_event=cancel_event,
        )

    close_widget = PreviewWidget(loader=PreviewLoader(loader_fn=close_during_load), shutdown_wait_ms=1500)
    close_widget.request_preview(files[0])
    assert gate_started.wait(timeout=2.0) is True
    threading.Timer(0.03, gate_release.set).start()
    assert close_widget.close() is True
    assert close_widget.is_busy() is False

    # 4. Cancellation during real image loading (_load_image_result)
    img_path = tmp_path / "cancel_img.png"
    _write_test_image(img_path, 120, 90, "PNG")
    cancel_evt = threading.Event()
    orig_img_size = preview_worker.QImageReader.size
    img_read_called = {"flag": False}
    orig_img_read = preview_worker.QImageReader.read

    def cancel_during_img_size(self):
        cancel_evt.set()
        return orig_img_size(self)

    def spy_img_read(self):
        img_read_called["flag"] = True
        return orig_img_read(self)

    monkeypatch.setattr(preview_worker.QImageReader, "size", cancel_during_img_size)
    monkeypatch.setattr(preview_worker.QImageReader, "read", spy_img_read)
    img_cancel_res = preview_worker.load_preview_sync(img_path, request_id=10, cancel_event=cancel_evt)
    assert img_cancel_res.cancelled is True
    assert img_read_called["flag"] is False
    monkeypatch.undo()

    # 5. Cancellation during real PDF loading/rendering (_load_pdf_result)
    if is_pdf_preview_available():
        pdf_path = tmp_path / "cancel_pdf.pdf"
        _write_multipage_pdf(pdf_path, pages=2)
        pdf_cancel_evt = threading.Event()
        real_pdf_cls = preview_worker._QtPdfDocument  # noqa: SLF001
        pdf_ops: list[str] = []

        class CancelSpyPdf(real_pdf_cls):  # type: ignore[misc, valid-type]
            def load(self, *args, **kwargs):
                pdf_ops.append("load")
                pdf_cancel_evt.set()
                return super().load(*args, **kwargs)

            def render(self, *args, **kwargs):
                pdf_ops.append("render")
                return super().render(*args, **kwargs)

            def close(self) -> None:
                pdf_ops.append("close")
                super().close()

        monkeypatch.setattr(preview_worker, "_QtPdfDocument", CancelSpyPdf)
        pdf_cancel_res = preview_worker.load_preview_sync(
            pdf_path, request_id=11, cancel_event=pdf_cancel_evt
        )
        assert pdf_cancel_res.cancelled is True
        assert pdf_ops == ["load", "close"]
        monkeypatch.undo()

    # 6. Repeated PreviewWidget creation and destruction without warnings or thread leaks
    for idx in range(5):
        w = PreviewWidget()
        w.request_preview(files[idx])
        assert w.close() is True
        w.deleteLater()
        qapp.processEvents()
    assert preview_worker.active_preview_run_count() == 0
    assert preview_worker._IN_FLIGHT_RUNS == {}  # noqa: SLF001


def test_loader_destruction_after_shutdown_timeout_drains_worker_and_thread_cleanly(
    qapp: QApplication, tmp_path: Path
) -> None:
    target = tmp_path / "blocked.txt"
    target.write_text("blocked-body", encoding="utf-8")

    started = threading.Event()
    release = threading.Event()

    def blocked_loader(
        path: Path,
        *,
        request_id: int,
        page_index: int,
        max_size: QSize,
        cancel_event: threading.Event,
    ) -> PreviewResult:
        started.set()
        release.wait(timeout=3.0)
        return preview_worker.load_preview_sync(
            path,
            request_id=request_id,
            page_index=page_index,
            max_size=max_size,
            cancel_event=cancel_event,
        )

    loader: PreviewLoader | None = PreviewLoader(loader_fn=blocked_loader)
    loader.request_preview(target)
    assert started.wait(timeout=2.0) is True

    active_thread = loader._active_thread  # noqa: SLF001
    active_worker = loader._active_worker  # noqa: SLF001
    assert active_thread is not None and active_worker is not None

    lifecycle_events: list[str] = []
    loader.destroyed.connect(lambda: lifecycle_events.append("loader_destroyed"))
    active_worker.destroyed.connect(lambda: lifecycle_events.append("worker_destroyed"))
    active_thread.destroyed.connect(lambda: lifecycle_events.append("thread_destroyed"))

    # 1. Shutdown times out while blocked and returns False
    assert loader.shutdown(timeout_ms=20) is False
    assert preview_worker.active_preview_run_count() == 1
    assert active_thread.isRunning() is True

    # 2. Destroy PreviewLoader while the worker thread is still blocked
    loader.deleteLater()
    loader = None
    # Release local test refs so ONLY _IN_FLIGHT_RUNS holds (thread, worker)
    del active_worker
    del active_thread
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()

    assert "loader_destroyed" in lifecycle_events
    assert preview_worker.active_preview_run_count() == 1

    # 3. Release worker -> global reaper must clean up both worker & thread and drain registry
    release.set()
    deadline = time.monotonic() + 3.0
    while (
        preview_worker.active_preview_run_count() > 0
        or "thread_destroyed" not in lifecycle_events
    ) and time.monotonic() < deadline:
        time.sleep(0.01)
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()

    assert preview_worker.active_preview_run_count() == 0
    assert preview_worker._IN_FLIGHT_RUNS == {}  # noqa: SLF001
    assert "worker_destroyed" in lifecycle_events
    assert "thread_destroyed" in lifecycle_events

    # 4. Verify normal timeout + retry still works when loader stays alive
    started.clear()
    release.clear()
    retry_loader = PreviewLoader(loader_fn=blocked_loader)
    retry_loader.request_preview(target)
    assert started.wait(timeout=2.0) is True
    assert retry_loader.shutdown(timeout_ms=20) is False
    release.set()
    deadline = time.monotonic() + 3.0
    while retry_loader.is_busy() and time.monotonic() < deadline:
        time.sleep(0.01)
        qapp.processEvents()
    assert retry_loader.shutdown(timeout_ms=500) is True
    assert preview_worker.active_preview_run_count() == 0


def test_worker_teardown_concurrent_deferred_delete_deadlock_regression(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Repeated QApplication.exec + QTimer trials verify worker teardown cannot deadlock GUI DeferredDelete."""
    child_code = r'''
import os
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QCoreApplication, QEvent, QItemSelectionModel, QTimer
from PySide6.QtWidgets import QApplication

from omnifile.ui import preview_worker
from omnifile.ui.main_window import MainWindow

app = QApplication([])
with tempfile.TemporaryDirectory() as td:
    base = Path(td)
    fa = base / "FolderA"
    fb = base / "FolderB"
    fa.mkdir()
    fb.mkdir()
    (fa / "alpha.txt").write_text("Alpha stale check", encoding="utf-8")
    (fb / "beta.txt").write_text("Beta latest preview", encoding="utf-8")

    win = MainWindow(
        initial_dir=fa,
        locations_provider=lambda: [],
        drives_provider=lambda: [],
        search_debounce_ms=0,
        confirm_shutdown_fn=lambda _p: True,
    )
    win.show()

    step = 0
    settled_checks = 0

    def _finish_when_settled() -> None:
        global settled_checks
        settled_checks += 1
        pw = win.details_panel.preview_widget
        if (pw.is_busy() or pw.current_state() != "text") and settled_checks < 100:
            QTimer.singleShot(20, _finish_when_settled)
            return
        assert win.current_path == fb
        assert pw.current_state() == "text"
        assert "Beta latest preview" in pw._text_edit.toPlainText()
        assert win.close() is True
        win.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QTimer.singleShot(50, app.quit)

    def _tick() -> None:
        global step
        if step >= 80:
            timer.stop()
            # End on FolderB so beta.txt must be the final non-stale preview.
            win.navigate_to(fb)
            sm = win.file_view.selectionModel()
            assert sm is not None
            sm.select(
                win._proxy_model.index(0, 0),
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
            )
            QTimer.singleShot(20, _finish_when_settled)
            return
        win.navigate_to(fb if step % 2 == 0 else fa)
        sm = win.file_view.selectionModel()
        if sm is not None:
            sm.select(
                win._proxy_model.index(0, 0),
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
            )
            if step % 5 == 0:
                sm.clearSelection()
        step += 1

    timer = QTimer()
    timer.timeout.connect(_tick)
    timer.start(2)
    QTimer.singleShot(10000, lambda: (setattr(app, "_timed_out", True), app.quit()))
    app.exec()
    assert getattr(app, "_timed_out", False) is False

QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
app.processEvents()
assert preview_worker.active_preview_run_count() == 0
assert preview_worker._IN_FLIGHT_RUNS == {}
print("PREVIEW_TRIAL_OK")
'''

    for trial in range(6):
        proc = subprocess.Popen(
            [sys.executable, "-c", child_code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=12.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5.0)
            pytest.fail(f"Preview worker deadlock/timeout reproduced on trial {trial + 1}/6")
        assert proc.returncode == 0, f"Trial {trial + 1} failed ({proc.returncode}): {stderr}"
        assert "PREVIEW_TRIAL_OK" in stdout

    # Also verify in-process QEventLoop + QTimer cancellation/stale-suppression + thread drain
    slow = tmp_path / "slow_inproc.txt"
    fast = tmp_path / "fast_inproc.txt"
    slow.write_text("slow body", encoding="utf-8")
    fast.write_text("fast body", encoding="utf-8")

    started = threading.Event()
    release = threading.Event()
    real_load = preview_worker.load_preview_sync

    def _gated(path: Path, *, request_id: int, page_index: int, max_size: QSize, cancel_event: threading.Event):
        if path == slow:
            started.set()
            release.wait(timeout=2.0)
            return PreviewResult(request_id=request_id, path=path, kind=PreviewKind.TEXT, message=None)
        return real_load(path, request_id=request_id, page_index=page_index, max_size=max_size, cancel_event=cancel_event)

    loader = PreviewLoader(loader_fn=_gated)
    widget = PreviewWidget(loader=loader)
    widget.show()
    qapp.processEvents()

    widget.request_preview(slow)
    assert started.wait(timeout=2.0) is True
    widget.request_preview(fast)
    release.set()

    loop = QEventLoop()
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(loop.quit)
    watchdog.start(4000)

    def _poll_done() -> None:
        if not widget.is_busy() and preview_worker.active_preview_run_count() == 0:
            loop.quit()
            return
        QTimer.singleShot(15, _poll_done)

    QTimer.singleShot(15, _poll_done)
    loop.exec()
    assert watchdog.isActive() is True
    watchdog.stop()

    assert widget.current_state() == "text"
    assert widget._text_edit.toPlainText() == "fast body"  # noqa: SLF001
    assert widget.close() is True
    widget.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    assert preview_worker.active_preview_run_count() == 0
    assert preview_worker._IN_FLIGHT_RUNS == {}  # noqa: SLF001
