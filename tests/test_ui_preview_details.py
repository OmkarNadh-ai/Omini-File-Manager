"""Stage 6 Step 4 GUI integration tests for DetailsPanel preview and MainWindow lifecycle."""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPageSize, QPainter, QPdfWriter
from PySide6.QtWidgets import QApplication

from omnifile.core import file_ops
from omnifile.core.models import DriveInfo, FileEntry, LocationEntry
from omnifile.core.preview import PreviewKind
from omnifile.ui import preview_worker
from omnifile.ui.details_panel import DetailsPanel
from omnifile.ui.main_window import MainWindow
from omnifile.ui.preview_worker import (
    PreviewLoader,
    PreviewResult,
    active_preview_run_count,
    is_pdf_preview_available,
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_for_details_preview(
    panel: DetailsPanel,
    qapp: QApplication,
    *,
    timeout_s: float = 4.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    while panel.preview_widget.is_busy() and time.monotonic() < deadline:
        time.sleep(0.02)
        qapp.processEvents()
    qapp.processEvents()
    assert panel.preview_widget.is_busy() is False


def _write_png(path: Path, width: int = 240, height: int = 120) -> None:
    img = QImage(width, height, QImage.Format.Format_RGBA8888)
    img.fill(QColor("#2563eb"))
    assert img.save(str(path), "PNG") is True


def _write_pdf(path: Path, pages: int = 2) -> None:
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    painter = QPainter(writer)
    for idx in range(pages):
        if idx > 0:
            writer.newPage()
        painter.drawText(100, 100, f"Details PDF Page {idx + 1}")
    painter.end()


def _select_by_names(window: MainWindow, names: list[str]) -> None:
    wanted = set(names)
    sel_model = window.file_view.selectionModel()
    assert sel_model is not None
    sel_model.clearSelection()
    flags = QItemSelectionModel.SelectionFlag.Select
    if window.view_mode == "list":
        flags |= QItemSelectionModel.SelectionFlag.Rows
    for row in range(window._proxy_model.rowCount()):  # noqa: SLF001
        idx = window._proxy_model.index(row, 0)  # noqa: SLF001
        entry = window._proxy_model.entry_at_proxy_index(idx)  # noqa: SLF001
        if entry is not None and entry.name in wanted:
            sel_model.select(idx, flags)


def _make_workspace(base: Path) -> tuple[Path, Path, list[LocationEntry], list[DriveInfo]]:
    docs = base / "Documents"
    sub = docs / "SubFolder"
    sub.mkdir(parents=True)
    (sub / "inner.txt").write_text("inner", encoding="utf-8")

    (docs / "a_note.txt").write_text("Hello Details Preview", encoding="utf-8")
    _write_png(docs / "b_photo.png", 240, 120)
    _write_pdf(docs / "c_manual.pdf", pages=2)
    (docs / "d_app.exe").write_bytes(b"MZ\x90\x00")
    (docs / "e_corrupt.png").write_bytes(b"\x89PNG\r\n\x1a\nbroken")

    locations = [
        LocationEntry("Home", docs, "home", exists=True),
        LocationEntry("Desktop", base / "Desktop", "desktop", exists=False),
        LocationEntry("Documents", docs, "documents", exists=True),
        LocationEntry("Downloads", base / "Downloads", "downloads", exists=False),
        LocationEntry("Pictures", base / "Pictures", "pictures", exists=False),
    ]
    drives = [
        DriveInfo("C:", Path("C:\\"), label="System", drive_type="fixed", is_accessible=True),
    ]
    return docs, sub, locations, drives


def test_details_panel_previews_in_list_and_grid_views(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs, _sub, locations, drives = _make_workspace(tmp_path)
    window = MainWindow(
        initial_dir=docs,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    window.resize(1120, 700)
    window.show()
    qapp.processEvents()

    panel = window.details_panel
    assert panel.is_showing_placeholder() is True
    assert panel.preview_state() == "empty"

    # 1. Text file preview in List View
    _select_by_names(window, ["a_note.txt"])
    _wait_for_details_preview(panel, qapp)
    assert panel.is_showing_placeholder() is False
    assert panel.preview_state() == "text"
    assert panel.preview_widget._text_edit.toPlainText() == "Hello Details Preview"  # noqa: SLF001
    fields = panel.displayed_fields()
    assert fields["name"] == "a_note.txt"
    assert fields["type"] == "Text Document"
    assert fields["warning"] == ""

    # 2. Image file preview in List View
    _select_by_names(window, ["b_photo.png"])
    _wait_for_details_preview(panel, qapp)
    assert panel.preview_state() == "image"
    assert not panel.preview_widget._image_label.pixmap().isNull()  # noqa: SLF001
    assert "240 × 120 px" in panel.preview_widget._image_meta_label.text()  # noqa: SLF001
    assert panel.displayed_fields()["type"] == "PNG Image"

    # 3. Switch to Grid View and preview PDF (plus page controls) & unsupported & corrupt files
    window.set_view_mode("grid")
    qapp.processEvents()
    assert panel.preview_state() == "image"  # View switch preserves selection & preview

    _select_by_names(window, ["c_manual.pdf"])
    _wait_for_details_preview(panel, qapp)
    if is_pdf_preview_available():
        assert panel.preview_state() == "pdf"
        assert panel.preview_widget._pdf_page_label.text() == "Page 1 of 2"  # noqa: SLF001
        panel.preview_widget._pdf_next_btn.click()  # noqa: SLF001
        _wait_for_details_preview(panel, qapp)
        assert panel.preview_widget._pdf_page_label.text() == "Page 2 of 2"  # noqa: SLF001
    else:
        assert panel.preview_state() == "unsupported"

    _select_by_names(window, ["d_app.exe"])
    _wait_for_details_preview(panel, qapp)
    assert panel.preview_state() == "unsupported"
    assert panel.preview_widget.isHidden() is False
    assert ".exe" in panel.preview_widget.displayed_message()

    _select_by_names(window, ["e_corrupt.png"])
    _wait_for_details_preview(panel, qapp)
    assert panel.preview_state() == "error"
    assert panel.preview_widget.isHidden() is False
    assert "corrupt" in panel.preview_widget.displayed_message().lower() or "unreadable" in panel.preview_widget.displayed_message().lower()

    # 4. Directory selection clears preview without scanning subfolders
    scandir_calls = 0
    real_scandir = file_ops.os.scandir

    def count_scandir(path):
        nonlocal scandir_calls
        scandir_calls += 1
        return real_scandir(path)

    monkeypatch.setattr(file_ops.os, "scandir", count_scandir)
    _select_by_names(window, ["SubFolder"])
    qapp.processEvents()
    assert scandir_calls == 0
    assert panel.preview_state() == "empty"
    assert panel.preview_widget.isHidden() is True
    assert panel.displayed_fields()["name"] == "SubFolder"
    assert "Folder" in panel.displayed_fields()["size"]

    # 5. Multi-selection clears preview and shows summary
    _select_by_names(window, ["a_note.txt", "b_photo.png"])
    qapp.processEvents()
    assert panel.preview_state() == "empty"
    assert panel.preview_widget.isHidden() is True
    assert "2 items selected" == panel.displayed_fields()["name"]

    # 6. Clearing selection restores placeholder and clears preview
    window.grid_view.selectionModel().clearSelection()
    qapp.processEvents()
    assert panel.is_showing_placeholder() is True
    assert panel.preview_state() == "empty"

    assert window.close() is True
    assert active_preview_run_count() == 0


def test_details_panel_unavailable_same_item_refresh_and_stale_prevention(
    qapp: QApplication, tmp_path: Path
) -> None:
    slow_file = tmp_path / "slow.txt"
    fast_file = tmp_path / "fast.txt"
    slow_file.write_text("slow-content", encoding="utf-8")
    fast_file.write_text("fast-content", encoding="utf-8")
    folder = tmp_path / "Folder"
    folder.mkdir()

    slow_entered = threading.Event()
    release_slow = threading.Event()
    requested_paths: list[str] = []

    def gated_loader(
        path: Path,
        *,
        request_id: int,
        page_index: int,
        max_size: QSize,
        cancel_event: threading.Event,
    ) -> PreviewResult:
        requested_paths.append(path.name)
        if path == slow_file:
            slow_entered.set()
            release_slow.wait(timeout=2.0)
            # Even if returning an uncancelled result, loader ID checks must discard stale slow_file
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
    panel = DetailsPanel(preview_loader=loader, shutdown_wait_ms=1000)
    panel.show()
    qapp.processEvents()

    slow_entry = FileEntry(
        name="slow.txt",
        path=slow_file,
        is_dir=False,
        extension=".txt",
        size_bytes=12,
        modified_at=datetime(2026, 6, 1, 10, 0),
    )
    fast_entry = FileEntry(
        name="fast.txt",
        path=fast_file,
        is_dir=False,
        extension=".txt",
        size_bytes=12,
        modified_at=datetime(2026, 6, 1, 10, 0),
    )
    folder_entry = FileEntry(name="Folder", path=folder, is_dir=True)

    # 1. Rapid A -> B selection discards stale A
    panel.show_selection([slow_entry])
    assert slow_entered.wait(timeout=2.0) is True
    assert panel.preview_state() == "loading"

    panel.show_selection([fast_entry])
    release_slow.set()
    _wait_for_details_preview(panel, qapp)
    assert panel.preview_state() == "text"
    assert panel.preview_widget._text_edit.toPlainText() == "fast-content"  # noqa: SLF001

    # 2. Same-item refresh does NOT trigger redundant preview worker call
    count_before = len(requested_paths)
    panel.show_selection([fast_entry])
    qapp.processEvents()
    assert len(requested_paths) == count_before

    # Updated file metadata signature DOES trigger fresh preview request
    fast_file.write_text("fast-updated", encoding="utf-8")
    updated_fast = FileEntry(
        name="fast.txt",
        path=fast_file,
        is_dir=False,
        extension=".txt",
        size_bytes=99,
        modified_at=datetime(2026, 6, 1, 11, 0),
    )
    panel.show_selection([updated_fast])
    _wait_for_details_preview(panel, qapp)
    assert len(requested_paths) == count_before + 1
    assert panel.preview_widget._text_edit.toPlainText() == "fast-updated"  # noqa: SLF001

    # 3. Clearing selection while slow preview is loading prevents stale result from appearing
    slow_entered.clear()
    release_slow.clear()
    panel.show_selection([slow_entry])
    assert slow_entered.wait(timeout=2.0) is True
    panel.show_selection([])
    assert panel.is_showing_placeholder() is True
    assert panel.preview_state() == "empty"
    release_slow.set()
    _wait_for_details_preview(panel, qapp)
    assert panel.is_showing_placeholder() is True
    assert panel.preview_state() == "empty"

    # 4. Selecting folder while slow preview is loading suppresses stale result
    slow_entered.clear()
    release_slow.clear()
    panel.show_selection([slow_entry])
    assert slow_entered.wait(timeout=2.0) is True
    panel.show_selection([folder_entry])
    assert panel.preview_state() == "empty"
    release_slow.set()
    _wait_for_details_preview(panel, qapp)
    assert panel.preview_state() == "empty"
    assert panel.displayed_fields()["name"] == "Folder"

    # 5. Unavailable file shows warning and keeps preview cleared without launching worker
    count_before_missing = len(requested_paths)
    missing_entry = FileEntry(
        name="missing.txt",
        path=tmp_path / "missing.txt",
        is_dir=False,
        extension=".txt",
    )
    panel.show_selection([missing_entry])
    qapp.processEvents()
    assert len(requested_paths) == count_before_missing
    assert panel.preview_state() == "empty"
    assert "no longer available" in panel.displayed_fields()["warning"]

    assert panel.close() is True
    assert active_preview_run_count() == 0


def test_mainwindow_close_with_active_preview_timeout_and_retry(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs, _sub, locations, drives = _make_workspace(tmp_path)

    started = threading.Event()
    release = threading.Event()
    real_load = preview_worker.load_preview_sync

    def gated_load(
        path: Path,
        *,
        request_id: int,
        page_index: int = 0,
        max_size: QSize = preview_worker.DEFAULT_PREVIEW_MAX_SIZE,
        cancel_event: threading.Event | None = None,
    ) -> PreviewResult:
        if path.name == "a_note.txt":
            started.set()
            release.wait(timeout=3.0)
        return real_load(
            path,
            request_id=request_id,
            page_index=page_index,
            max_size=max_size,
            cancel_event=cancel_event,
        )

    monkeypatch.setattr(preview_worker, "load_preview_sync", gated_load)

    # 1. Close times out when preview is blocked -> MainWindow stays open cleanly
    window = MainWindow(
        initial_dir=docs,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
        shutdown_wait_ms=40,
    )
    # Also replace DetailsPanel's loader _loader_fn so injected thread uses gated_load
    window.details_panel.preview_widget.loader._loader_fn = gated_load  # noqa: SLF001
    window.show()
    qapp.processEvents()

    _select_by_names(window, ["a_note.txt"])
    assert started.wait(timeout=2.0) is True
    assert window.details_panel.preview_widget.is_busy() is True

    assert window.close() is False
    assert window.notice_banner.isVisible() is True
    assert "preview" in window.notice_label.text().lower()
    assert window.details_panel.preview_widget.is_busy() is True
    assert active_preview_run_count() == 1

    # 2. Release blocked preview -> retry MainWindow.close() succeeds and drains cleanly
    release.set()
    deadline = time.monotonic() + 3.0
    while window.details_panel.preview_widget.is_busy() and time.monotonic() < deadline:
        time.sleep(0.01)
        qapp.processEvents()

    assert window.close() is True
    assert active_preview_run_count() == 0

    # 3. MainWindow.close() waits for fast active preview automatically without timeout
    started.clear()
    release.clear()
    window2 = MainWindow(
        initial_dir=docs,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
        shutdown_wait_ms=1500,
    )
    window2.details_panel.preview_widget.loader._loader_fn = gated_load  # noqa: SLF001
    window2.show()
    qapp.processEvents()

    _select_by_names(window2, ["a_note.txt"])
    assert started.wait(timeout=2.0) is True
    threading.Timer(0.03, release.set).start()
    assert window2.close() is True
    assert active_preview_run_count() == 0
