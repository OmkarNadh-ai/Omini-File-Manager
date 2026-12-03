"""Stage 6 Step 6 end-to-end integration tests across preview, DetailsPanel, and Recent Files."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPageSize, QPainter, QPdfWriter
from PySide6.QtWidgets import QApplication

from omnifile.core.models import DriveInfo, LocationEntry
from omnifile.storage.database import DatabaseManager
from omnifile.ui import preview_worker
from omnifile.ui.main_window import MainWindow
from omnifile.ui.preview_worker import PreviewResult, active_preview_run_count, is_pdf_preview_available


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_png(path: Path, width: int = 320, height: int = 180) -> None:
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
        painter.drawText(100, 100, f"Stage 6 Integration PDF Page {idx + 1}")
    painter.end()


def _wait_preview_idle(window: MainWindow, qapp: QApplication, *, timeout_s: float = 4.0) -> None:
    deadline = time.monotonic() + timeout_s
    while window.details_panel.preview_widget.is_busy() and time.monotonic() < deadline:
        time.sleep(0.02)
        qapp.processEvents()
    qapp.processEvents()
    assert window.details_panel.preview_widget.is_busy() is False


def _select_name(window: MainWindow, name: str) -> None:
    sel_model = window.file_view.selectionModel()
    assert sel_model is not None
    sel_model.clearSelection()
    flags = QItemSelectionModel.SelectionFlag.Select
    if window.view_mode == "list":
        flags |= QItemSelectionModel.SelectionFlag.Rows
    for row in range(window._proxy_model.rowCount()):
        idx = window._proxy_model.index(row, 0)
        entry = window._proxy_model.entry_at_proxy_index(idx)
        if entry is not None and entry.name == name:
            sel_model.select(idx, flags)
            sel_model.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.NoUpdate)
            return
    raise AssertionError(f"Item {name!r} not found in proxy model")


def _proxy_names(window: MainWindow) -> list[str]:
    return [
        entry.name
        for row in range(window._proxy_model.rowCount())
        if (entry := window._proxy_model.entry_at_proxy_index(window._proxy_model.index(row, 0)))
        is not None
    ]


def _make_window(
    tmp_path: Path,
    *,
    open_file_fn: object | None = None,
    confirm_clear_recent_fn: object | None = None,
    shutdown_wait_ms: int = 1500,
) -> tuple[MainWindow, DatabaseManager, Path, Path]:
    docs = tmp_path / "Docs"
    other = tmp_path / "Other"
    for folder in (
        docs,
        other,
        tmp_path / "Desktop",
        tmp_path / "Downloads",
        tmp_path / "Pictures",
        tmp_path / "DriveC",
        tmp_path / "DriveD",
    ):
        folder.mkdir(parents=True, exist_ok=True)

    db = DatabaseManager(tmp_path / "state" / "omnifile.db")
    locations = [
        LocationEntry("Home", docs, "home"),
        LocationEntry("Desktop", tmp_path / "Desktop", "desktop"),
        LocationEntry("Documents", other, "documents"),
        LocationEntry("Downloads", tmp_path / "Downloads", "downloads"),
        LocationEntry("Pictures", tmp_path / "Pictures", "pictures"),
    ]
    drives = [
        DriveInfo(letter="C:", path=tmp_path / "DriveC", label="System"),
        DriveInfo(letter="D:", path=tmp_path / "DriveD", label="Data"),
    ]
    kwargs: dict[str, object] = {
        "db": db,
        "initial_dir": docs,
        "locations_provider": lambda: locations,
        "drives_provider": lambda: drives,
        "search_debounce_ms": 0,
        "shutdown_wait_ms": shutdown_wait_ms,
    }
    if open_file_fn is not None:
        kwargs["open_file_fn"] = open_file_fn
    if confirm_clear_recent_fn is not None:
        kwargs["confirm_clear_recent_fn"] = confirm_clear_recent_fn

    window = MainWindow(**kwargs)  # type: ignore[arg-type]
    window.show()
    return window, db, docs, other


def test_stage6_end_to_end_preview_and_recent_files_workflows(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    opened_paths: list[str] = []
    confirm_calls: list[bool] = []

    def _confirm_clear(_parent: object) -> bool:
        confirm_calls.append(True)
        return True

    window, db, docs, other = _make_window(
        tmp_path,
        open_file_fn=opened_paths.append,
        confirm_clear_recent_fn=_confirm_clear,
    )
    try:
        notes_file = docs / "a_notes.txt"
        photo_file = docs / "b_photo.png"
        pdf_file = docs / "c_manual.pdf"
        unsupported_file = docs / "d_binary.exe"
        corrupt_img = docs / "e_corrupt.png"
        other_file = other / "z_other.txt"

        notes_file.write_text("Stage 6 integration text preview", encoding="utf-8")
        _write_png(photo_file, 320, 180)
        _write_pdf(pdf_file, pages=2)
        unsupported_file.write_bytes(b"MZ\x90\x00")
        corrupt_img.write_bytes(b"\x89PNG\r\n\x1a\nbroken")
        other_file.write_text("Other folder doc", encoding="utf-8")

        window.refresh()
        qapp.processEvents()
        panel = window.details_panel
        pw = panel.preview_widget

        # 1. Select + open supported text file -> preview rendered AND recorded in Recent Files.
        _select_name(window, "a_notes.txt")
        _wait_preview_idle(window, qapp)
        assert pw.current_state() == "text"
        assert "Stage 6 integration text preview" in pw._text_edit.toPlainText()
        notes_proxy_idx = window._proxy_model.index(_proxy_names(window).index("a_notes.txt"), 0)
        window.file_view.doubleClicked.emit(notes_proxy_idx)
        qapp.processEvents()
        assert opened_paths[-1] == str(notes_file)
        assert [r.name for r in db.get_recent_files(limit=10)] == ["a_notes.txt"]

        # 2. Select + open image -> preview rendered AND recorded in Recent Files.
        _select_name(window, "b_photo.png")
        _wait_preview_idle(window, qapp)
        assert pw.current_state() == "image"
        assert not pw._image_label.pixmap().isNull()
        assert "320 × 180 px" in pw._image_meta_label.text()
        window.open_selected()
        qapp.processEvents()
        assert opened_paths[-1] == str(photo_file)

        # 3. Select PDF -> verify page navigation.
        _select_name(window, "c_manual.pdf")
        _wait_preview_idle(window, qapp)
        if is_pdf_preview_available():
            assert pw.current_state() == "pdf"
            assert pw._pdf_page_label.text() == "Page 1 of 2"
            pw._pdf_next_btn.click()
            _wait_preview_idle(window, qapp)
            assert pw._pdf_page_label.text() == "Page 2 of 2"
            pw._pdf_prev_btn.click()
            _wait_preview_idle(window, qapp)
            assert pw._pdf_page_label.text() == "Page 1 of 2"
        else:
            assert pw.current_state() == "unsupported"

        # 4. Select unsupported & corrupt files -> safe error/unsupported states.
        _select_name(window, "d_binary.exe")
        _wait_preview_idle(window, qapp)
        assert pw.current_state() == "unsupported"
        assert ".exe" in pw.displayed_message()

        _select_name(window, "e_corrupt.png")
        _wait_preview_idle(window, qapp)
        assert pw.current_state() == "error"
        assert pw.displayed_message() != ""

        # 6. Navigate directory -> Recent Files -> Other -> Back/Forward.
        window.sidebar.recent_button.click()
        qapp.processEvents()
        assert window.location_mode == "recent"
        assert window.current_path is None
        assert _proxy_names(window) == ["b_photo.png", "a_notes.txt"]

        assert window.navigate_to(other) is True
        assert window.current_path == other
        _select_name(window, "z_other.txt")
        _wait_preview_idle(window, qapp)
        assert pw.current_state() == "text"

        assert window.go_back() is True
        assert window.location_mode == "recent"
        assert window.current_path is None
        assert window.go_back() is True
        assert window.location_mode == "directory"
        assert window.current_path == docs
        assert window.go_forward() is True
        assert window.location_mode == "recent"

        # 7 & 8. List/Grid switch, search, sort, select, inspect inside Recent Files.
        _select_name(window, "a_notes.txt")
        _wait_preview_idle(window, qapp)
        assert pw.current_state() == "text"

        window.set_view_mode("grid", persist=False)
        assert window.view_stack.currentWidget() is window.grid_view
        assert [e.name for e in window.grid_view.selected_entries()] == ["a_notes.txt"]

        window.search_input.setText("a_notes")
        qapp.processEvents()
        assert _proxy_names(window) == ["a_notes.txt"]
        window.clear_search()
        assert _proxy_names(window) == ["b_photo.png", "a_notes.txt"]

        window.set_view_mode("list", persist=False)
        window.file_view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        assert _proxy_names(window) == ["a_notes.txt", "b_photo.png"]

        # 9, 10, 11. Remove single entry, then Clear after confirmation -> disk files intact.
        _select_name(window, "b_photo.png")
        assert window.remove_recent_selected() >= 1
        assert photo_file.exists() is True
        assert _proxy_names(window) == ["a_notes.txt"]

        assert window.clear_recent_history() is True
        assert confirm_calls == [True]
        assert db.get_recent_files(limit=10) == []
        assert window.view_stack.currentWidget() is window.empty_state
        for untouched in (notes_file, photo_file, pdf_file, unsupported_file, corrupt_img, other_file):
            assert untouched.exists() is True
    finally:
        window.close()
        qapp.processEvents()
        assert active_preview_run_count() == 0


def test_stage6_integration_stale_preview_suppression_and_active_worker_shutdown(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    slow_entered = threading.Event()
    release_slow = threading.Event()
    real_load = preview_worker.load_preview_sync

    def _gated_load(
        path: Path,
        *,
        request_id: int,
        page_index: int = 0,
        max_size: QSize = preview_worker.DEFAULT_PREVIEW_MAX_SIZE,
        cancel_event: threading.Event | None = None,
    ) -> PreviewResult:
        if path.name == "slow_file.txt":
            slow_entered.set()
            release_slow.wait(timeout=3.0)
        return real_load(
            path,
            request_id=request_id,
            page_index=page_index,
            max_size=max_size,
            cancel_event=cancel_event,
        )

    window, _db, docs, _other = _make_window(tmp_path, shutdown_wait_ms=40)
    window.details_panel.preview_widget.loader._loader_fn = _gated_load
    try:
        slow_file = docs / "slow_file.txt"
        fast_file = docs / "fast_file.txt"
        slow_file.write_text("stale slow text", encoding="utf-8")
        fast_file.write_text("latest fast text", encoding="utf-8")
        window.refresh()

        # 5. Navigate rapidly from slow_file -> fast_file: stale result must never replace fast_file.
        _select_name(window, "slow_file.txt")
        assert slow_entered.wait(timeout=2.0) is True
        _select_name(window, "fast_file.txt")
        release_slow.set()
        _wait_preview_idle(window, qapp)
        assert window.details_panel.preview_widget.current_state() == "text"
        assert "latest fast text" in window.details_panel.preview_widget._text_edit.toPlainText()

        # 12. Shutdown while preview worker is active: timeout blocks close cleanly, retry drains & closes.
        slow_entered.clear()
        release_slow.clear()
        _select_name(window, "slow_file.txt")
        assert slow_entered.wait(timeout=2.0) is True
        assert window.details_panel.preview_widget.is_busy() is True

        assert window.close() is False
        assert window.notice_banner.isVisible() is True
        assert active_preview_run_count() == 1

        release_slow.set()
        _wait_preview_idle(window, qapp)
        assert window.close() is True
        assert active_preview_run_count() == 0
    finally:
        release_slow.set()
        window.close()
        qapp.processEvents()
        assert active_preview_run_count() == 0
