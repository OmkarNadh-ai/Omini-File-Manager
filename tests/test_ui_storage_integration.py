"""Stage 7 Step 4 GUI integration tests for Storage Analysis in MainWindow and SidebarWidget."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from omnifile.core.models import (
    DriveInfo,
    LocationEntry,
    RankedStorageItem,
    StorageAnalysisResult,
    StorageCategoryStat,
)
from omnifile.storage.database import DatabaseManager
from omnifile.ui.main_window import MainWindow
from omnifile.ui.storage_view import StorageAnalysisView
from omnifile.ui.storage_worker import StorageScanLoader, active_storage_scan_count


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_all_reaped(qapp: QApplication, *, timeout_s: float = 4.0) -> None:
    deadline = time.monotonic() + timeout_s
    while active_storage_scan_count() > 0 and time.monotonic() < deadline:
        time.sleep(0.02)
        qapp.processEvents()
    qapp.processEvents()
    assert active_storage_scan_count() == 0


def _make_window(
    tmp_path: Path,
    *,
    storage_loader: StorageScanLoader | None = None,
    shutdown_wait_ms: int = 1500,
) -> tuple[MainWindow, Path, Path]:
    dir_home = tmp_path / "Home"
    dir_docs = tmp_path / "Documents"
    dir_drive = tmp_path / "DriveC"
    for d in (dir_home, dir_docs, dir_drive):
        d.mkdir(exist_ok=True)
    (dir_home / "notes.txt").write_text("hello omnifile", encoding="utf-8")
    (dir_docs / "spec.md").write_text("# Spec", encoding="utf-8")

    db = DatabaseManager(tmp_path / "app.db")
    locations = [
        LocationEntry("Home", dir_home, "home"),
        LocationEntry("Documents", dir_docs, "documents"),
    ]
    drives = [
        DriveInfo(
            letter="C:",
            path=dir_drive,
            label="System (C:)",
            total_bytes=100 * 1024**3,
            free_bytes=60 * 1024**3,
            drive_type="fixed",
            is_accessible=True,
        )
    ]

    window = MainWindow(
        db=db,
        initial_dir=dir_home,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
        storage_loader=storage_loader,
        shutdown_wait_ms=shutdown_wait_ms,
    )
    window.resize(1100, 720)
    window.show()
    return window, dir_home, dir_docs


def test_storage_sidebar_navigation_back_forward_and_no_duplicate_views(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    window, dir_home, dir_docs = _make_window(tmp_path)
    qapp.processEvents()

    assert window.sidebar.storage_button.text() == "Storage Analysis"
    assert window.sidebar.storage_button.isCheckable() is True
    assert window.location_mode == "directory"
    assert window.details_panel.isVisible() is True

    initial_storage_view = window.storage_view
    assert len(window.findChildren(StorageAnalysisView)) == 1

    # Click Storage Analysis repeatedly: must reuse single view instance & avoid duplicate history
    window.sidebar.storage_button.click()
    qapp.processEvents()
    assert window.location_mode == "storage"
    assert window.current_path is None
    assert window.sidebar.storage_button.isChecked() is True
    assert window.sidebar.recent_button.isChecked() is False
    assert window.details_panel.isVisible() is False
    assert window.search_input.isEnabled() is False
    assert window.list_view_action.isEnabled() is False
    assert window.grid_view_action.isEnabled() is False
    assert window.up_action.isEnabled() is False
    assert window.new_folder_action.isEnabled() is False

    window.sidebar.storage_button.click()
    qapp.processEvents()
    assert window.sidebar.storage_button.isChecked() is True
    assert window.storage_view is initial_storage_view
    assert len(window.findChildren(StorageAnalysisView)) == 1
    assert window.back_action.isEnabled() is True

    # Refresh in Storage Analysis preserves mode & refreshes drive cards safely
    window.refresh_action.trigger()
    qapp.processEvents()
    assert window.location_mode == "storage"
    assert len(window.storage_view.drive_summaries()) == 1

    # Navigate to Recent Files, then Documents, then Back/Forward across all 3 modes
    window.sidebar.recent_button.click()
    qapp.processEvents()
    assert window.location_mode == "recent"
    assert window.sidebar.storage_button.isChecked() is False
    assert window.details_panel.isVisible() is True
    assert window.search_input.isEnabled() is True

    assert window.navigate_to(dir_docs) is True
    qapp.processEvents()
    assert window.location_mode == "directory"
    assert window.current_path == dir_docs
    assert window.storage_view is initial_storage_view

    # Back -> Recent -> Storage Analysis -> Home
    assert window.go_back() is True
    qapp.processEvents()
    assert window.location_mode == "recent"

    assert window.go_back() is True
    qapp.processEvents()
    assert window.location_mode == "storage"
    assert window.sidebar.storage_button.isChecked() is True
    assert window.details_panel.isVisible() is False

    assert window.go_back() is True
    qapp.processEvents()
    assert window.location_mode == "directory"
    assert window.current_path == dir_home
    assert window.details_panel.isVisible() is True
    assert window.search_input.isEnabled() is True

    # Forward -> Storage Analysis again cleanly
    assert window.go_forward() is True
    qapp.processEvents()
    assert window.location_mode == "storage"

    # Existing search/view browsing & details preview work normally after returning from Storage Analysis
    assert window.navigate_to(dir_home) is True
    window.search_input.setText("notes")
    qapp.processEvents()
    assert window.table_model.rowCount() >= 1
    assert window._proxy_model.rowCount() == 1  # noqa: SLF001
    window.file_view.selectRow(0)
    deadline = time.monotonic() + 3.0
    while window.details_panel.preview_widget.is_busy() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert window.details_panel.preview_state() == "text"

    assert window.close() is True
    _wait_all_reaped(qapp)


def test_storage_active_scan_continues_across_page_switch_and_external_loader_preserved(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    scan_target = tmp_path / "ScanRoot"
    scan_target.mkdir()

    scan_started = threading.Event()
    release_scan = threading.Event()

    def _gated_scanner(
        target: Path,
        *,
        request_id: int,
        cancel_event: threading.Event,
        **_kw: object,
    ) -> StorageAnalysisResult:
        if target == scan_target:
            scan_started.set()
            release_scan.wait(timeout=3.0)
        cancelled = cancel_event.is_set()
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=2 * 1024 * 1024,
            total_files=5,
            total_folders=1,
            largest_files=[
                RankedStorageItem(
                    name="bundle.zip",
                    path=target / "bundle.zip",
                    is_dir=False,
                    size_bytes=2 * 1024 * 1024,
                    extension=".zip",
                    category="Archives",
                )
            ],
            categories=[StorageCategoryStat("Archives", 5, 2 * 1024 * 1024, 100.0)],
            cancelled=cancelled,
            partial=cancelled,
        )

    shared_loader = StorageScanLoader(scanner_fn=_gated_scanner)
    window, dir_home, dir_docs = _make_window(tmp_path, storage_loader=shared_loader)
    qapp.processEvents()

    # Start active scan on Storage Analysis page
    window.sidebar.storage_button.click()
    qapp.processEvents()
    window.storage_view.select_folder(scan_target)
    window.storage_view.start_analysis()
    assert scan_started.wait(timeout=2.0) is True
    assert window.storage_view.is_scanning() is True

    # Navigate away to Documents while scan is still running: must not block or cancel scan
    t0 = time.monotonic()
    assert window.navigate_to(dir_docs) is True
    assert (time.monotonic() - t0) < 0.5
    assert window.location_mode == "directory"
    assert window.details_panel.isVisible() is True
    assert window.storage_view.is_scanning() is True

    # Returning while still scanning restores the live scanning state
    window.sidebar.storage_button.click()
    qapp.processEvents()
    assert window.storage_view.current_state() == "scanning"

    # Switch away again, let background scan complete, then return to completed results
    assert window.navigate_to(dir_home) is True
    release_scan.set()
    deadline = time.monotonic() + 3.0
    while window.storage_view.is_scanning() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert window.storage_view.current_state() == "completed"

    window.sidebar.storage_button.click()
    qapp.processEvents()
    assert window.storage_view.current_state() == "completed"
    assert window.storage_view.last_result() is not None
    assert window.storage_view.last_result().total_bytes == 2 * 1024 * 1024

    # Closing MainWindow must NOT permanently shut down the externally supplied shared_loader
    assert window.close() is True
    ext_done: list[StorageAnalysisResult] = []
    shared_loader.scan_finished.connect(ext_done.append)
    req_after = shared_loader.request_scan(dir_docs)
    deadline = time.monotonic() + 3.0
    while (shared_loader.is_busy() or not ext_done) and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert [r.request_id for r in ext_done] == [req_after]
    assert ext_done[0].cancelled is False
    assert shared_loader.shutdown(timeout_ms=1000) is True
    _wait_all_reaped(qapp)


def test_mainwindow_close_with_active_storage_scan_timeout_and_clean_exit(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    target = tmp_path / "BlockedRoot"
    target.mkdir()

    started = threading.Event()
    release = threading.Event()

    def _blocked_scanner(
        scan_path: Path,
        *,
        request_id: int,
        cancel_event: threading.Event,
        **_kw: object,
    ) -> StorageAnalysisResult:
        started.set()
        release.wait(timeout=3.0)
        return StorageAnalysisResult(
            request_id=request_id,
            root=scan_path,
            total_bytes=100,
            total_files=1,
            cancelled=cancel_event.is_set(),
            partial=cancel_event.is_set(),
        )

    # 1. Close times out cleanly when owned scan is blocked -> shows notice and stays open
    window, _home, _docs = _make_window(tmp_path, shutdown_wait_ms=40)
    window.storage_view._loader._scanner_fn = _blocked_scanner  # noqa: SLF001
    window.sidebar.storage_button.click()
    qapp.processEvents()
    window.storage_view.select_folder(target)
    window.storage_view.start_analysis()
    assert started.wait(timeout=2.0) is True
    assert active_storage_scan_count() == 1

    assert window.close() is False
    assert window.notice_banner.isVisible() is True
    assert "storage" in window.notice_label.text().lower()

    # Release blocked scan -> retry close succeeds and drains cleanly
    release.set()
    _wait_all_reaped(qapp)
    assert window.close() is True

    # 2. Fast cooperative cancel on close succeeds immediately
    started.clear()
    release.clear()
    window2, _home2, _docs2 = _make_window(tmp_path, shutdown_wait_ms=1500)
    window2.storage_view._loader._scanner_fn = _blocked_scanner  # noqa: SLF001
    window2.sidebar.storage_button.click()
    window2.storage_view.select_folder(target)
    window2.storage_view.start_analysis()
    assert started.wait(timeout=2.0) is True
    threading.Timer(0.03, release.set).start()
    assert window2.close() is True
    _wait_all_reaped(qapp)
