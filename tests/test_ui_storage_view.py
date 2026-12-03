"""Stage 7 Step 3 GUI tests for StorageAnalysisView."""

from __future__ import annotations

import gc
import os
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QFileDialog

from omnifile.core.models import (
    DriveStorageSummary,
    RankedStorageItem,
    StorageAnalysisResult,
    StorageCategoryStat,
    StorageProgress,
)
from omnifile.ui.storage_charts import StorageUsageBar
from omnifile.ui.storage_view import StorageAnalysisView
from omnifile.ui.storage_worker import StorageScanLoader, active_storage_scan_count


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_view_idle(
    view: StorageAnalysisView,
    qapp: QApplication,
    *,
    timeout_s: float = 4.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    while view.is_scanning() and time.monotonic() < deadline:
        time.sleep(0.02)
        qapp.processEvents()
    qapp.processEvents()
    assert view.is_scanning() is False


def _wait_all_reaped(qapp: QApplication, *, timeout_s: float = 4.0) -> None:
    deadline = time.monotonic() + timeout_s
    while active_storage_scan_count() > 0 and time.monotonic() < deadline:
        time.sleep(0.02)
        qapp.processEvents()
    qapp.processEvents()
    assert active_storage_scan_count() == 0


def _wait_loader_idle(
    loader: StorageScanLoader,
    qapp: QApplication,
    *,
    timeout_s: float = 4.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    while loader.is_busy() and time.monotonic() < deadline:
        time.sleep(0.01)
        qapp.processEvents()
    qapp.processEvents()
    assert loader.is_busy() is False


def _wait_event_pumping(
    event: threading.Event,
    qapp: QApplication,
    *,
    timeout_s: float = 3.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    while not event.is_set() and time.monotonic() < deadline:
        qapp.processEvents()
        event.wait(timeout=0.01)
    assert event.is_set() is True


def _sample_drives() -> list[DriveStorageSummary]:
    return [
        DriveStorageSummary(
            letter="C:",
            path=Path("C:/"),
            label="System",
            drive_type="fixed",
            total_bytes=500 * 1024**3,
            used_bytes=200 * 1024**3,
            free_bytes=300 * 1024**3,
            usage_percent=40.0,
            is_accessible=True,
        ),
        DriveStorageSummary(
            letter="Z:",
            path=Path("Z:/"),
            label="Offline Share",
            drive_type="network",
            total_bytes=None,
            used_bytes=None,
            free_bytes=None,
            usage_percent=None,
            is_accessible=False,
            error="Network drive disconnected",
        ),
    ]


def test_storage_view_initial_drive_overview_and_explicit_folder_selection(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scanner_called = False

    def _unexpected_scanner(target: Path, **_kw: object) -> StorageAnalysisResult:
        nonlocal scanner_called
        scanner_called = True
        return StorageAnalysisResult(request_id=0, root=target)

    loader = StorageScanLoader(scanner_fn=_unexpected_scanner)
    view = StorageAnalysisView(loader=loader, drives_provider=_sample_drives)
    view.resize(960, 700)
    view.show()
    qapp.processEvents()

    assert view.current_state() == "initial"
    assert view.selected_folder() is None
    assert view.selected_folder_text() == "No folder selected"
    assert view._analyze_btn.isEnabled() is False  # noqa: SLF001
    assert view._cancel_btn.isEnabled() is False  # noqa: SLF001
    assert view._progress_bar.isHidden() is True  # noqa: SLF001

    bars = view.findChildren(StorageUsageBar)
    assert len(bars) == 2
    assert bars[0].usage_percent() == pytest.approx(40.0)
    assert len(view.drive_summaries()) == 2

    # Cancelled folder dialog keeps initial state cleanly
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: "")
    view._select_folder_btn.click()  # noqa: SLF001
    qapp.processEvents()
    assert view.current_state() == "initial"
    assert scanner_called is False

    # Selecting a folder prepares UI without auto-scanning
    chosen_dir = tmp_path / "ProjectFiles"
    chosen_dir.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(chosen_dir))
    view._select_folder_btn.click()  # noqa: SLF001
    qapp.processEvents()

    assert view.current_state() == "selected"
    assert view.selected_folder() == chosen_dir
    assert view.selected_folder_text() == str(chosen_dir)
    assert view._analyze_btn.isEnabled() is True  # noqa: SLF001
    assert view._cancel_btn.isEnabled() is False  # noqa: SLF001
    assert scanner_called is False

    # Empty drives edge case renders dedicated message
    view_empty_drives = StorageAnalysisView(loader=loader, drives_provider=lambda: [])
    assert view_empty_drives._empty_drives_label.isHidden() is False  # noqa: SLF001
    assert len(view_empty_drives.findChildren(StorageUsageBar)) == 0

    assert view.shutdown() is True
    assert view_empty_drives.shutdown() is True
    view.close()
    view_empty_drives.close()
    _wait_all_reaped(qapp)


def test_storage_view_scan_progress_completion_partial_and_empty_states(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    target_dir = tmp_path / "Workspace"
    target_dir.mkdir()
    empty_dir = tmp_path / "EmptyDir"
    empty_dir.mkdir()
    partial_dir = tmp_path / "PartialDir"
    partial_dir.mkdir()

    gui_thread_id = threading.get_ident()
    worker_threads: list[int] = []
    progress_gate = threading.Event()
    release_gate = threading.Event()

    def _mock_scanner(
        target: Path,
        *,
        request_id: int,
        progress_cb,
        **_kw: object,
    ) -> StorageAnalysisResult:
        worker_threads.append(threading.get_ident())
        if target == target_dir:
            progress_cb(
                StorageProgress(
                    request_id=request_id,
                    current_dir=str(target / "src"),
                    files_scanned=3,
                    folders_scanned=1,
                    total_bytes=4096,
                    skipped_items=0,
                )
            )
            progress_gate.set()
            release_gate.wait(timeout=3.0)
            return StorageAnalysisResult(
                request_id=request_id,
                root=target,
                total_bytes=12 * 1024 * 1024,
                total_files=14,
                total_folders=3,
                largest_files=[
                    RankedStorageItem(
                        name="archive.zip",
                        path=target / "archive.zip",
                        is_dir=False,
                        size_bytes=8 * 1024 * 1024,
                        extension=".zip",
                        category="Archives",
                    ),
                    RankedStorageItem(
                        name="report.pdf",
                        path=target / "docs" / "report.pdf",
                        is_dir=False,
                        size_bytes=4 * 1024 * 1024,
                        extension=".pdf",
                        category="Documents",
                    ),
                ],
                largest_folders=[
                    RankedStorageItem(
                        name="docs",
                        path=target / "docs",
                        is_dir=True,
                        size_bytes=4 * 1024 * 1024,
                        file_count=5,
                        folder_count=1,
                    )
                ],
                direct_children=[
                    RankedStorageItem(
                        name="docs",
                        path=target / "docs",
                        is_dir=True,
                        size_bytes=4 * 1024 * 1024,
                        file_count=5,
                        folder_count=1,
                    )
                ],
                categories=[
                    StorageCategoryStat("Archives", 1, 8 * 1024 * 1024, 66.67),
                    StorageCategoryStat("Documents", 13, 4 * 1024 * 1024, 33.33),
                ],
            )
        if target == empty_dir:
            return StorageAnalysisResult(request_id=request_id, root=target)
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=2048,
            total_files=2,
            total_folders=1,
            skipped_dirs=1,
            skipped_files=2,
            partial=True,
            errors=["Access denied: restricted"],
            categories=[StorageCategoryStat("Code & Config", 2, 2048, 100.0)],
        )

    loader = StorageScanLoader(scanner_fn=_mock_scanner)
    view = StorageAnalysisView(loader=loader, drives_provider=_sample_drives)
    view.resize(980, 740)
    view.show()
    qapp.processEvents()

    # 1. Start scan & verify background execution + progress state
    view.select_folder(target_dir)
    view._analyze_btn.click()  # noqa: SLF001
    assert view.is_scanning() is True
    assert view.current_state() == "scanning"
    assert view._analyze_btn.isEnabled() is False  # noqa: SLF001
    assert view._cancel_btn.isEnabled() is True  # noqa: SLF001
    assert view._progress_bar.isHidden() is False  # noqa: SLF001

    assert progress_gate.wait(timeout=2.0) is True
    deadline = time.monotonic() + 2.0
    while "3 files" not in view.status_message() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert "3 files" in view.status_message()
    assert "1 folders" in view.status_message()

    release_gate.set()
    _wait_view_idle(view, qapp)

    assert worker_threads and all(tid != gui_thread_id for tid in worker_threads)
    assert view.current_state() == "completed"
    assert view.notice_message() == ""
    assert view._metric_total_size._value_label.text() == "12.0 MB"  # noqa: SLF001
    assert view._metric_total_files._value_label.text() == "14"  # noqa: SLF001
    assert view._metric_total_folders._value_label.text() == "3"  # noqa: SLF001
    assert len(view._category_chart.categories()) == 2  # noqa: SLF001
    assert len(view._folder_chart.folders()) == 1  # noqa: SLF001
    assert view._files_table.rowCount() == 2  # noqa: SLF001
    assert view._folders_table.rowCount() == 1  # noqa: SLF001

    # 2. Empty folder state
    view.select_folder(empty_dir)
    view._analyze_btn.click()  # noqa: SLF001
    _wait_view_idle(view, qapp)
    assert view.current_state() == "empty"
    assert "empty" in view.status_message().lower()

    # 3. Completed with skipped/partial warning banner
    view.select_folder(partial_dir)
    view._analyze_btn.click()  # noqa: SLF001
    _wait_view_idle(view, qapp)
    assert view.current_state() == "completed"
    assert "skipped 1 folders and 2 files" in view.notice_message()
    assert "Access denied" in view.notice_message()

    assert view.shutdown() is True
    view.close()
    _wait_all_reaped(qapp)


def test_storage_view_cancellation_partial_empty_and_failure_states(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    partial_cancel_dir = tmp_path / "CancelPartial"
    empty_cancel_dir = tmp_path / "CancelEmpty"
    missing_dir = tmp_path / "DoesNotExist"
    crash_dir = tmp_path / "CrashDir"
    for d in (partial_cancel_dir, empty_cancel_dir, crash_dir):
        d.mkdir()

    started = threading.Event()

    def _cancellable_or_failing_scanner(
        target: Path,
        *,
        request_id: int,
        cancel_event: threading.Event,
        **_kw: object,
    ) -> StorageAnalysisResult:
        if target in (partial_cancel_dir, empty_cancel_dir):
            started.set()
            cancel_event.wait(timeout=3.0)
            if target == partial_cancel_dir:
                return StorageAnalysisResult(
                    request_id=request_id,
                    root=target,
                    total_bytes=1024,
                    total_files=1,
                    total_folders=0,
                    largest_files=[
                        RankedStorageItem(
                            name="partial.txt",
                            path=target / "partial.txt",
                            is_dir=False,
                            size_bytes=1024,
                            category="Documents",
                        )
                    ],
                    categories=[StorageCategoryStat("Documents", 1, 1024, 100.0)],
                    cancelled=True,
                    partial=True,
                )
            return StorageAnalysisResult(
                request_id=request_id,
                root=target,
                cancelled=True,
                partial=True,
            )
        if target == missing_dir:
            return StorageAnalysisResult(
                request_id=request_id,
                root=target,
                root_error="Folder does not exist.",
                partial=True,
            )
        raise RuntimeError("Simulated spill storage failure")

    loader = StorageScanLoader(scanner_fn=_cancellable_or_failing_scanner)
    view = StorageAnalysisView(loader=loader, drives_provider=_sample_drives)
    view.show()
    qapp.processEvents()

    # 1. Cancelled with partial results
    view.select_folder(partial_cancel_dir)
    view._analyze_btn.click()  # noqa: SLF001
    assert started.wait(timeout=2.0) is True
    view._cancel_btn.click()  # noqa: SLF001
    _wait_view_idle(view, qapp)

    assert view.current_state() == "cancelled_partial"
    assert "partial" in view.notice_message().lower()
    assert view._files_table.rowCount() == 1  # noqa: SLF001

    # 2. Cancelled before recording any items
    started.clear()
    view.select_folder(empty_cancel_dir)
    view._analyze_btn.click()  # noqa: SLF001
    assert started.wait(timeout=2.0) is True
    view._cancel_btn.click()  # noqa: SLF001
    _wait_view_idle(view, qapp)

    assert view.current_state() == "cancelled_empty"
    assert "cancelled" in view.notice_message().lower()

    # 3. Unavailable / missing folder
    view.select_folder(missing_dir)
    view._analyze_btn.click()  # noqa: SLF001
    _wait_view_idle(view, qapp)
    assert view.current_state() == "unavailable"
    assert "Folder does not exist." in view.notice_message()

    # 4. Unexpected worker failure
    view.select_folder(crash_dir)
    view._analyze_btn.click()  # noqa: SLF001
    _wait_view_idle(view, qapp)
    assert view.current_state() == "failed"
    assert "Simulated spill storage failure" in view.notice_message()

    assert view.shutdown() is True
    view.close()
    _wait_all_reaped(qapp)


def test_storage_view_responsive_resizing_and_destruction_during_active_scan(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    very_long_folder = tmp_path / ("VeryLongSegment_" * 6)
    very_long_folder.mkdir()

    scan_started = threading.Event()
    release_scan = threading.Event()
    scan_cancelled_in_worker = False

    def _blocked_scanner(
        target: Path,
        *,
        request_id: int,
        cancel_event: threading.Event,
        progress_cb,
        **_kw: object,
    ) -> StorageAnalysisResult:
        nonlocal scan_cancelled_in_worker
        scan_started.set()
        release_scan.wait(timeout=3.0)
        scan_cancelled_in_worker = cancel_event.is_set()
        # Trigger progress/finished emission even after view deletion to verify signal disconnect
        progress_cb(
            StorageProgress(
                request_id=request_id,
                current_dir=str(target),
                files_scanned=5,
                folders_scanned=1,
                total_bytes=500,
                skipped_items=0,
            )
        )
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=500,
            total_files=5,
            total_folders=1,
            cancelled=scan_cancelled_in_worker,
            partial=scan_cancelled_in_worker,
        )

    loader = StorageScanLoader(scanner_fn=_blocked_scanner)
    view = StorageAnalysisView(loader=loader, drives_provider=_sample_drives)
    view.show()
    view.select_folder(very_long_folder)

    # Exercise responsive layout tiers across wide, medium, and narrow sizes
    for width, height in ((1100, 800), (660, 560), (360, 320), (960, 680)):
        view.resize(width, height)
        qapp.processEvents()
        view.repaint()
    assert view.selected_folder_text() == str(very_long_folder)
    assert len(view._selected_path_label.text()) <= len(str(very_long_folder))  # noqa: SLF001

    # Start active scan and destroy the view while worker thread is blocked
    destroyed_seen = threading.Event()
    view.destroyed.connect(lambda _obj=None: destroyed_seen.set())
    view.start_analysis()
    assert scan_started.wait(timeout=2.0) is True
    assert active_storage_scan_count() == 1

    view.deleteLater()
    del view
    gc.collect()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    assert destroyed_seen.is_set() is True

    # Now release worker; signals must safely ignore/drop without crashing or leaking threads
    release_scan.set()
    _wait_all_reaped(qapp)
    assert scan_cancelled_in_worker is True
    assert loader.shutdown(timeout_ms=1000) is True


def test_storage_view_reselect_during_scan_and_owned_loader_close_destruction(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    folder_one = tmp_path / "FolderOne"
    folder_two = tmp_path / "FolderTwo"
    folder_one.mkdir()
    folder_two.mkdir()

    started = threading.Event()
    release = threading.Event()

    def _gated_scanner(
        target: Path,
        *,
        request_id: int,
        cancel_event: threading.Event,
        **_kw: object,
    ) -> StorageAnalysisResult:
        started.set()
        release.wait(timeout=3.0)
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=256,
            total_files=2,
            cancelled=cancel_event.is_set(),
            partial=cancel_event.is_set(),
        )

    loader = StorageScanLoader(scanner_fn=_gated_scanner)
    view = StorageAnalysisView(loader=loader, drives_provider=_sample_drives)
    view.show()

    # Start scan on folder_one, then select folder_two before completion:
    # abandoned cancelled scan must not overwrite folder_two's "selected" state.
    view.select_folder(folder_one)
    view.start_analysis()
    assert started.wait(timeout=2.0) is True

    view.select_folder(folder_two)
    assert view.current_state() == "selected"
    assert view.is_scanning() is False
    release.set()

    deadline = time.monotonic() + 3.0
    while loader.is_busy() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert view.current_state() == "selected"
    assert view.selected_folder() == folder_two

    # Verify non-blocking closeEvent + owned default loader destruction drains cleanly
    started.clear()
    release.clear()
    view.close()
    assert view.shutdown() is True
    _wait_all_reaped(qapp)

    # Owned-loader view destruction test with a real temp folder scan blocked by mock
    owned_view = StorageAnalysisView(drives_provider=_sample_drives)
    owned_view._loader._scanner_fn = _gated_scanner  # noqa: SLF001
    owned_view.show()
    owned_view.select_folder(folder_one)
    owned_view.start_analysis()
    assert started.wait(timeout=2.0) is True
    assert active_storage_scan_count() == 1

    # close() cancels without blocking the GUI thread, then deleteLater destroys view + child loader
    t0 = time.monotonic()
    owned_view.close()
    assert (time.monotonic() - t0) < 0.5
    owned_destroyed = threading.Event()
    owned_view.destroyed.connect(lambda _obj=None: owned_destroyed.set())
    owned_view.deleteLater()
    del owned_view
    gc.collect()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    assert owned_destroyed.is_set() is True

    release.set()
    _wait_all_reaped(qapp)


def test_storage_view_external_loader_ownership_and_isolation(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    view_dir = tmp_path / "ViewFolder"
    ext_dir = tmp_path / "ExternalFolder"
    after_dir = tmp_path / "AfterShutdownFolder"
    for d in (view_dir, ext_dir, after_dir):
        d.mkdir()

    gate_started = threading.Event()
    gate_release = threading.Event()
    ext_started = threading.Event()
    ext_release = threading.Event()
    observed_cancels: dict[str, bool] = {}

    def _scanner(
        target: Path,
        *,
        request_id: int,
        cancel_event: threading.Event,
        **_kw: object,
    ) -> StorageAnalysisResult:
        if target == view_dir:
            gate_started.set()
            gate_release.wait(timeout=3.0)
        elif target == ext_dir:
            gate_started.set()
            ext_started.set()
            ext_release.wait(timeout=3.0)
        cancelled = cancel_event.is_set()
        observed_cancels[target.name] = cancelled
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=128,
            total_files=1,
            cancelled=cancelled,
            partial=cancelled,
        )

    external_loader = StorageScanLoader(scanner_fn=_scanner)
    ext_results: list[StorageAnalysisResult] = []
    external_loader.scan_finished.connect(ext_results.append)

    # 1. view.shutdown() must not shut down an external loader
    view1 = StorageAnalysisView(loader=external_loader, drives_provider=_sample_drives)
    view1.select_folder(after_dir)
    view1.start_analysis()
    _wait_view_idle(view1, qapp)
    assert view1.shutdown() is True
    view1.close()

    # External loader must still accept new requests after view1.shutdown()
    ext_results.clear()
    req_ext = external_loader.request_scan(after_dir)
    _wait_loader_idle(external_loader, qapp)
    assert [r.request_id for r in ext_results] == [req_ext]
    assert ext_results[0].cancelled is False

    # 2. Unrelated scan started on external loader must NOT be cancelled by view close/shutdown/destroy
    ext_results.clear()
    observed_cancels.clear()
    gate_started.clear()
    gate_release.clear()

    view2 = StorageAnalysisView(loader=external_loader, drives_provider=_sample_drives)
    view2.show()
    req_unrelated = external_loader.request_scan(ext_dir)
    _wait_event_pumping(gate_started, qapp)
    assert view2.is_scanning() is False

    view2.close()
    assert view2.shutdown() is True
    destroyed2 = threading.Event()
    view2.destroyed.connect(lambda _obj=None: destroyed2.set())
    view2.deleteLater()
    del view2
    gc.collect()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    assert destroyed2.is_set() is True

    gate_release.set()
    ext_release.set()
    _wait_loader_idle(external_loader, qapp)
    assert ext_results[0].request_id == req_unrelated
    assert ext_results[0].cancelled is False
    assert observed_cancels["ExternalFolder"] is False

    # 3. View starts scan (req_view), external caller supersedes it with req_ext ->
    # destroying view while req_ext is actively running must NOT cancel req_ext
    ext_results.clear()
    observed_cancels.clear()
    gate_started.clear()
    gate_release.clear()
    ext_started.clear()
    ext_release.clear()

    view3 = StorageAnalysisView(loader=external_loader, drives_provider=_sample_drives)
    view3.show()
    view3.select_folder(view_dir)
    req_view = view3.start_analysis()
    assert req_view is not None
    _wait_event_pumping(gate_started, qapp)

    # External component takes over the shared loader with a newer request
    req_superseded_by_ext = external_loader.request_scan(ext_dir)
    assert view3.is_scanning() is False
    gate_release.set()
    _wait_event_pumping(ext_started, qapp)

    view3.close()
    destroyed3 = threading.Event()
    view3.destroyed.connect(lambda _obj=None: destroyed3.set())
    view3.deleteLater()
    del view3
    gc.collect()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    assert destroyed3.is_set() is True

    ext_release.set()
    _wait_loader_idle(external_loader, qapp)
    assert [r.request_id for r in ext_results] == [req_superseded_by_ext]
    assert ext_results[0].cancelled is False
    assert observed_cancels["ExternalFolder"] is False

    # 4. View-owned active scan on an external loader IS cancelled when that view is destroyed,
    # and the external loader stays usable afterward
    ext_results.clear()
    observed_cancels.clear()
    gate_started.clear()
    gate_release.clear()

    view4 = StorageAnalysisView(loader=external_loader, drives_provider=_sample_drives)
    view4.show()
    view4.select_folder(view_dir)
    view4.start_analysis()
    _wait_event_pumping(gate_started, qapp)

    view4.deleteLater()
    del view4
    gc.collect()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()

    gate_release.set()
    _wait_loader_idle(external_loader, qapp)
    _wait_all_reaped(qapp)
    assert observed_cancels["ViewFolder"] is True

    req_post = external_loader.request_scan(after_dir)
    _wait_loader_idle(external_loader, qapp)
    assert ext_results[-1].request_id == req_post
    assert ext_results[-1].cancelled is False
    assert external_loader.shutdown(timeout_ms=1000) is True
    _wait_all_reaped(qapp)


def test_storage_view_repeated_analyze_cancel_cycles_and_pending_coalesce(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    folder_a = tmp_path / "CycleA"
    folder_b = tmp_path / "CycleB"
    folder_a.mkdir()
    folder_b.mkdir()

    started = threading.Event()
    release = threading.Event()
    should_block = {"value": True}

    def _cycle_scanner(
        target: Path,
        *,
        request_id: int,
        cancel_event: threading.Event,
        **_kw: object,
    ) -> StorageAnalysisResult:
        if should_block["value"]:
            started.set()
            release.wait(timeout=3.0)
        cancelled = cancel_event.is_set()
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=512 if not cancelled else 64,
            total_files=2 if not cancelled else 1,
            categories=[StorageCategoryStat("Documents", 1, 64, 100.0)],
            cancelled=cancelled,
            partial=cancelled,
        )

    loader = StorageScanLoader(scanner_fn=_cycle_scanner)
    view = StorageAnalysisView(loader=loader, drives_provider=_sample_drives)
    view.show()

    # Cycle 1: Analyze -> Cancel
    view.select_folder(folder_a)
    view._analyze_btn.click()  # noqa: SLF001
    assert started.wait(timeout=2.0) is True
    view._cancel_btn.click()  # noqa: SLF001
    release.set()
    _wait_view_idle(view, qapp)
    assert view.current_state() == "cancelled_partial"

    # Cycle 2: Re-analyze same folder to completion
    should_block["value"] = False
    view._analyze_btn.click()  # noqa: SLF001
    _wait_view_idle(view, qapp)
    assert view.current_state() == "completed"
    assert view.last_result() is not None
    assert view.last_result().total_bytes == 512

    # Cycle 3: Analyze -> Cancel again
    should_block["value"] = True
    started.clear()
    release.clear()
    view._analyze_btn.click()  # noqa: SLF001
    assert started.wait(timeout=2.0) is True
    view.cancel_analysis()
    release.set()
    _wait_view_idle(view, qapp)
    assert view.current_state() == "cancelled_partial"

    # Active scan + queued pending request via loader, then cancel before pending runs
    started.clear()
    release.clear()
    view.select_folder(folder_a)
    req1 = loader.request_scan(folder_a)
    assert started.wait(timeout=2.0) is True
    req2 = loader.request_scan(folder_b)
    assert req2 > req1
    loader.cancel()
    release.set()
    deadline = time.monotonic() + 3.0
    while loader.is_busy() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    # View must still be in "selected" for folder_a (external loader calls must not take over)
    assert view.current_state() == "selected"

    # Subsequent scan started from view works cleanly
    should_block["value"] = False
    view.select_folder(folder_b)
    view._analyze_btn.click()  # noqa: SLF001
    _wait_view_idle(view, qapp)
    assert view.current_state() == "completed"
    assert view.last_result() is not None
    assert view.last_result().root == folder_b

    assert view.shutdown() is True
    assert loader.shutdown(timeout_ms=1000) is True
    view.close()
    _wait_all_reaped(qapp)


def test_storage_view_ranked_table_long_names_and_narrow_column_sizing(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    deep_dir = (
        tmp_path
        / ("DeepDirectorySegmentAlpha_" * 2)
        / ("NestedSubdirectoryBeta_" * 2)
        / ("InnerLayerGamma_" * 2)
    )
    deep_dir.mkdir(parents=True)
    long_file_name = ("VeryLongArtifactArchiveFilename_" * 4) + "report.zip"
    long_folder_name = ("VeryLongFolderContainerName_" * 3) + "assets"

    def _rich_scanner(target: Path, *, request_id: int, **_kw: object) -> StorageAnalysisResult:
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=4 * 1024 * 1024,
            total_files=12,
            total_folders=3,
            largest_files=[
                RankedStorageItem(
                    name=long_file_name,
                    path=deep_dir / long_file_name,
                    is_dir=False,
                    size_bytes=3 * 1024 * 1024,
                    extension=".zip",
                    category="Archives",
                )
            ],
            largest_folders=[
                RankedStorageItem(
                    name=long_folder_name,
                    path=deep_dir / long_folder_name,
                    is_dir=True,
                    size_bytes=4 * 1024 * 1024,
                    file_count=12,
                    folder_count=3,
                )
            ],
            direct_children=[
                RankedStorageItem(
                    name=long_folder_name,
                    path=deep_dir / long_folder_name,
                    is_dir=True,
                    size_bytes=4 * 1024 * 1024,
                    file_count=12,
                    folder_count=3,
                )
            ],
            categories=[StorageCategoryStat("Archives", 12, 4 * 1024 * 1024, 100.0)],
        )

    loader = StorageScanLoader(scanner_fn=_rich_scanner)
    view = StorageAnalysisView(loader=loader, drives_provider=_sample_drives)
    view.resize(1000, 760)
    view.show()
    view.select_folder(deep_dir)
    view.start_analysis()
    _wait_view_idle(view, qapp)

    assert view.current_state() == "completed"

    for width, height in ((1000, 760), (380, 640)):
        view.resize(width, height)
        qapp.processEvents()
        for table in (view._files_table, view._folders_table):  # noqa: SLF001
            loc_col = table.columnCount() - 1
            name_w = table.columnWidth(0)
            loc_w = table.columnWidth(loc_col)
            total_col_w = sum(table.columnWidth(c) for c in range(table.columnCount()))
            assert name_w >= 48
            assert loc_w < total_col_w * 0.65

    assert view.shutdown() is True
    assert loader.shutdown(timeout_ms=1000) is True
    view.close()
    _wait_all_reaped(qapp)
