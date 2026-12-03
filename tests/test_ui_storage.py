"""Stage 7 Step 2 tests for StorageScanLoader and QPainter storage chart widgets."""

from __future__ import annotations

import gc
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QSize, QTimer, Qt
from PySide6.QtWidgets import QApplication

from omnifile.core.models import (
    DriveStorageSummary,
    RankedStorageItem,
    StorageAnalysisResult,
    StorageCategoryStat,
    StorageProgress,
)
from omnifile.core.storage_analysis import analyze_folder
from omnifile.ui.storage_charts import (
    CategoryDistributionWidget,
    FolderSizeBarChart,
    StorageUsageBar,
)
from omnifile.ui.storage_worker import (
    _IN_FLIGHT_SCANS,
    StorageScanLoader,
    active_storage_scan_count,
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_loader_idle(
    loader: StorageScanLoader,
    qapp: QApplication,
    *,
    timeout_s: float = 4.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    while loader.is_busy() and time.monotonic() < deadline:
        time.sleep(0.02)
        qapp.processEvents()
    qapp.processEvents()
    assert loader.is_busy() is False


def _wait_all_reaped(qapp: QApplication, *, timeout_s: float = 4.0) -> None:
    deadline = time.monotonic() + timeout_s
    while active_storage_scan_count() > 0 and time.monotonic() < deadline:
        time.sleep(0.02)
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    assert active_storage_scan_count() == 0


def test_storage_worker_success_progress_and_partial_results(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    root = tmp_path / "ScanTarget"
    root.mkdir()
    for i in range(15):
        sub = root / f"folder_{i:02d}"
        sub.mkdir()
        (sub / "data.txt").write_bytes(b"T" * (100 + i))

    worker_threads: list[int] = []
    main_thread_id = threading.get_ident()

    def _inspecting_scanner(
        target: Path,
        *,
        request_id: int,
        top_n: int,
        include_hidden: bool,
        cancel_event: threading.Event,
        progress_cb: Callable[[StorageProgress], None],
        progress_interval_s: float,
        chunk_size: int,
    ) -> StorageAnalysisResult:
        worker_threads.append(threading.get_ident())
        return analyze_folder(
            target,
            request_id=request_id,
            top_n=top_n,
            include_hidden=include_hidden,
            cancel_event=cancel_event,
            progress_cb=progress_cb,
            progress_interval_s=0.0001,
            chunk_size=chunk_size,
        )

    loader = StorageScanLoader(scanner_fn=_inspecting_scanner)
    progress_events: list[StorageProgress] = []
    finished_results: list[StorageAnalysisResult] = []
    loader.scan_progress.connect(progress_events.append)
    loader.scan_finished.connect(finished_results.append)

    req_id = loader.request_scan(root, progress_interval_s=0.0001)
    assert req_id == 1
    assert loader.is_busy() is True
    _wait_loader_idle(loader, qapp)

    assert len(worker_threads) == 1
    assert worker_threads[0] != main_thread_id
    assert len(progress_events) >= 1
    assert all(p.request_id == req_id for p in progress_events)

    assert len(finished_results) == 1
    res = finished_results[0]
    assert res.cancelled is False
    assert res.partial is False
    assert res.total_files == 15
    assert res.total_folders == 15

    # Partial result (e.g. skipped directories) preserves partial=True through worker.
    def _partial_scanner(target: Path, *, request_id: int, **_kw: object) -> StorageAnalysisResult:
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=400,
            total_files=2,
            total_folders=1,
            skipped_dirs=1,
            errors=["Permission denied"],
            partial=True,
        )

    partial_loader = StorageScanLoader(scanner_fn=_partial_scanner)
    partial_results: list[StorageAnalysisResult] = []
    partial_loader.scan_finished.connect(partial_results.append)
    partial_loader.request_scan(root)
    _wait_loader_idle(partial_loader, qapp)
    assert len(partial_results) == 1
    assert partial_results[0].partial is True
    assert partial_results[0].skipped_dirs == 1

    assert loader.shutdown() is True
    assert partial_loader.shutdown() is True
    _wait_all_reaped(qapp)


def test_storage_worker_exception_and_cooperative_cancellation(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    # 1. Worker exception produces clean error result without crashing GUI loop.
    def _exploding_scanner(*_a: object, **_kw: object) -> StorageAnalysisResult:
        raise RuntimeError("boom in background scanner")

    err_loader = StorageScanLoader(scanner_fn=_exploding_scanner)
    err_results: list[StorageAnalysisResult] = []
    err_loader.scan_finished.connect(err_results.append)
    err_loader.request_scan(tmp_path)
    _wait_loader_idle(err_loader, qapp)

    assert len(err_results) == 1
    assert err_results[0].partial is True
    assert err_results[0].root_error is not None
    assert "boom in background scanner" in err_results[0].root_error
    assert err_loader.shutdown() is True

    # 2. User cancel emits scan_cancelled AND delivers marked partial result.
    entered = threading.Event()
    proceed = threading.Event()

    def _cancellable_scanner(
        target: Path,
        *,
        request_id: int,
        cancel_event: threading.Event,
        progress_cb: Callable[[StorageProgress], None],
        **_kw: object,
    ) -> StorageAnalysisResult:
        entered.set()
        progress_cb(
            StorageProgress(
                request_id=request_id,
                current_dir=str(target),
                files_scanned=3,
                folders_scanned=1,
                total_bytes=300,
                skipped_items=0,
            )
        )
        # Wait until cancel_event triggers cleanly (never terminate()).
        cancel_event.wait(timeout=3.0)
        proceed.set()
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=300,
            total_files=3,
            total_folders=1,
            cancelled=cancel_event.is_set(),
            partial=True,
        )

    cancel_loader = StorageScanLoader(scanner_fn=_cancellable_scanner)
    cancelled_ids: list[int] = []
    cancel_results: list[StorageAnalysisResult] = []
    cancel_loader.scan_cancelled.connect(cancelled_ids.append)
    cancel_loader.scan_finished.connect(cancel_results.append)

    req = cancel_loader.request_scan(tmp_path)
    assert entered.wait(timeout=2.0) is True
    cancel_loader.cancel()
    assert proceed.wait(timeout=2.0) is True
    _wait_loader_idle(cancel_loader, qapp)

    assert cancelled_ids == [req]
    assert len(cancel_results) == 1
    assert cancel_results[0].request_id == req
    assert cancel_results[0].cancelled is True
    assert cancel_results[0].partial is True
    assert cancel_results[0].total_files == 3

    assert cancel_loader.shutdown() is True
    _wait_all_reaped(qapp)


def test_storage_worker_supersede_coalescing_and_destroyed_loader_shutdown(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    folder_a = tmp_path / "FolderA"
    folder_b = tmp_path / "FolderB"
    folder_c = tmp_path / "FolderC"
    for d in (folder_a, folder_b, folder_c):
        d.mkdir()

    a_started = threading.Event()
    release_a = threading.Event()
    calls: list[str] = []

    def _gated_scanner(
        target: Path,
        *,
        request_id: int,
        cancel_event: threading.Event,
        **_kw: object,
    ) -> StorageAnalysisResult:
        calls.append(target.name)
        if target == folder_a:
            a_started.set()
            release_a.wait(timeout=3.0)
            # Even if returning cancelled=False, stale ID must be rejected by loader!
            return StorageAnalysisResult(request_id=request_id, root=target, total_files=999)
        return StorageAnalysisResult(
            request_id=request_id,
            root=target,
            total_bytes=42,
            total_files=1,
            cancelled=cancel_event.is_set(),
        )

    loader = StorageScanLoader(scanner_fn=_gated_scanner)
    results: list[StorageAnalysisResult] = []
    loader.scan_finished.connect(results.append)

    # Rapidly request A -> B -> C: B is coalesced away, stale A discarded, only C delivered.
    loader.request_scan(folder_a)
    assert a_started.wait(timeout=2.0) is True
    loader.request_scan(folder_b)
    req_c = loader.request_scan(folder_c)
    release_a.set()
    _wait_loader_idle(loader, qapp)

    assert calls == ["FolderA", "FolderC"]
    assert [r.request_id for r in results] == [req_c]
    assert results[0].root == folder_c
    assert loader.shutdown() is True
    _wait_all_reaped(qapp)

    # Shutdown timeout returns False without terminate(), and global reaper drains after loader destruction.
    a_started.clear()
    release_a.clear()
    ephemeral_loader = StorageScanLoader(scanner_fn=_gated_scanner)
    ephemeral_loader.request_scan(folder_a)
    assert a_started.wait(timeout=2.0) is True

    assert ephemeral_loader.shutdown(timeout_ms=30) is False
    assert active_storage_scan_count() == 1

    ephemeral_loader.deleteLater()
    del ephemeral_loader
    gc.collect()
    qapp.processEvents()

    # Worker finishes late on blocked OS call; global reaper still drains thread/worker cleanly.
    release_a.set()
    _wait_all_reaped(qapp)


def test_storage_charts_empty_zero_normal_small_and_long_label_rendering(
    qapp: QApplication,
) -> None:
    # 1. StorageUsageBar states: unavailable, 0 capacity, normal, warning, critical, tiny size
    bar = StorageUsageBar()
    bar.resize(220, 16)
    bar.show()

    bar.set_summary(
        DriveStorageSummary(
            letter="Z:",
            path=Path("Z:\\"),
            label="Offline",
            drive_type="network",
            is_accessible=False,
            error="Disconnected",
        )
    )
    assert bar.usage_percent() == 0.0
    assert "Disconnected" in bar.accessibleDescription()
    assert not bar.grab().isNull()

    bar.set_usage(total_bytes=0, used_bytes=0, free_bytes=0, usage_percent=0.0, label="Empty")
    assert not bar.grab().isNull()

    for pct in (45.0, 84.0, 96.5):
        bar.set_usage(
            total_bytes=1000,
            used_bytes=int(pct * 10),
            free_bytes=1000 - int(pct * 10),
            usage_percent=pct,
            label="System",
        )
        assert bar.usage_percent() == pct
        assert not bar.grab().isNull()

    # Tiny size must not crash paintEvent.
    bar.resize(8, 4)
    bar.repaint()
    bar.close()

    # 2. CategoryDistributionWidget: empty, zero-byte files, normal + very long category label
    cat_widget = CategoryDistributionWidget()
    cat_widget.resize(280, 220)
    cat_widget.show()
    qapp.processEvents()

    assert "No categorized files" in cat_widget.summary_text()
    assert not cat_widget.grab().isNull()

    zero_byte_cats = [
        StorageCategoryStat("Documents", file_count=4, total_bytes=0, share_percent=0.0),
        StorageCategoryStat("Images", file_count=2, total_bytes=0, share_percent=0.0),
    ]
    cat_widget.set_categories(zero_byte_cats, 0)
    assert "file count" in cat_widget.summary_text().lower()
    assert not cat_widget.grab().isNull()

    long_cat_name = "Extremely_Long_Custom_Archive_And_System_Classification_Label_" * 2
    cats = [
        StorageCategoryStat("Documents", file_count=10, total_bytes=700_000, share_percent=70.0),
        StorageCategoryStat(long_cat_name, file_count=2, total_bytes=300_000, share_percent=30.0),
    ]
    cat_widget.set_categories(cats, 1_000_000)
    assert "2 categories" in cat_widget.summary_text()
    assert long_cat_name in cat_widget.accessibleDescription()

    cat_widget.resize(130, 120)
    cat_widget.repaint()
    assert not cat_widget.grab().isNull()
    cat_widget.close()

    # 3. FolderSizeBarChart: empty, zero-byte folders, normal, small width, and long folder names
    folder_chart = FolderSizeBarChart(max_bars=5)
    folder_chart.resize(340, 200)
    folder_chart.show()
    assert not folder_chart.grab().isNull()

    zero_folder = RankedStorageItem(
        name="EmptyTree",
        path=Path("C:/EmptyTree"),
        is_dir=True,
        size_bytes=0,
        category="Folder",
        file_count=0,
        folder_count=2,
    )
    folder_chart.set_folders([zero_folder], 0)
    assert not folder_chart.grab().isNull()

    long_folder = RankedStorageItem(
        name="VeryLongDirectoryName_" + ("Segment_" * 8),
        path=Path("C:/Long"),
        is_dir=True,
        size_bytes=800_000,
        category="Folder",
        file_count=50,
        folder_count=3,
    )
    normal_folder = RankedStorageItem(
        name="Media",
        path=Path("C:/Media"),
        is_dir=True,
        size_bytes=200_000,
        category="Folder",
        file_count=12,
        folder_count=1,
    )
    folder_chart.set_folders([long_folder, normal_folder], 1_000_000)
    assert len(folder_chart.folders()) == 2
    assert "Media" in folder_chart.accessibleDescription()
    assert not folder_chart.grab().isNull()

    # Very narrow size collapses inline size label cleanly without crash.
    folder_chart.resize(QSize(110, 80))
    folder_chart.repaint()
    assert not folder_chart.grab().isNull()
    folder_chart.close()


def test_storage_worker_teardown_concurrent_deferred_delete_regression(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    """Bounded QApplication.exec + QTimer trials verify storage worker teardown never deadlocks."""
    child_code = r'''
import os
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QLabel

from omnifile.core.models import StorageAnalysisResult
from omnifile.ui.storage_worker import (
    _IN_FLIGHT_SCANS,
    StorageScanLoader,
    active_storage_scan_count,
)

app = QApplication([])
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    (root / "sample.bin").write_bytes(b"abc")

    def _fast_scan(path: Path, *, request_id: int, cancel_event, **_kw):
        return StorageAnalysisResult(
            request_id=request_id,
            root=path,
            total_bytes=3,
            total_files=1,
            cancelled=cancel_event.is_set(),
        )

    loader = StorageScanLoader(scanner_fn=_fast_scan)
    step = 0
    delivered = []
    loader.scan_finished.connect(lambda res: delivered.append(res.request_id))

    def _finish() -> None:
        assert loader.shutdown(timeout_ms=2000) is True
        loader.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QTimer.singleShot(50, app.quit)

    def _tick() -> None:
        global step
        if step >= 60:
            timer.stop()
            QTimer.singleShot(30, _finish)
            return
        # Mix worker superseding/cancellation with GUI QFrame/QLabel DeferredDelete churn
        loader.request_scan(root)
        if step % 3 == 0:
            loader.cancel()
        temp_frame = QFrame()
        QLabel("crumb", temp_frame).deleteLater()
        temp_frame.deleteLater()
        step += 1

    timer = QTimer()
    timer.timeout.connect(_tick)
    timer.start(2)
    QTimer.singleShot(10000, lambda: (setattr(app, "_timed_out", True), app.quit()))
    app.exec()
    assert getattr(app, "_timed_out", False) is False

QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
app.processEvents()
assert active_storage_scan_count() == 0
assert _IN_FLIGHT_SCANS == {}
print("STORAGE_TRIAL_OK")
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
            pytest.fail(f"Storage worker deadlock/timeout reproduced on trial {trial + 1}/6")
        assert proc.returncode == 0, f"Trial {trial + 1} failed ({proc.returncode}): {stderr}"
        assert "STORAGE_TRIAL_OK" in stdout

    # Verify in-process QTimer + QEventLoop worker termination & _IN_FLIGHT_SCANS drain
    target = tmp_path / "ScanDir"
    target.mkdir()
    (target / "f.txt").write_text("data", encoding="utf-8")

    loader = StorageScanLoader(scanner_fn=analyze_folder)
    seen: list[StorageAnalysisResult] = []
    loader.scan_finished.connect(seen.append)
    req_id = loader.request_scan(target)
    worker_ref = loader._active_worker  # noqa: SLF001
    thread_ref = loader._active_thread  # noqa: SLF001
    assert worker_ref is not None and thread_ref is not None
    events: list[str] = []
    worker_ref.destroyed.connect(lambda: events.append("worker_destroyed"))
    thread_ref.destroyed.connect(lambda: events.append("thread_destroyed"))

    loop = QEventLoop()
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(loop.quit)
    watchdog.start(4000)

    def _wait_drain() -> None:
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if (
            seen
            and active_storage_scan_count() == 0
            and "worker_destroyed" in events
            and "thread_destroyed" in events
        ):
            loop.quit()
            return
        QTimer.singleShot(15, _wait_drain)

    QTimer.singleShot(15, _wait_drain)
    loop.exec()
    assert watchdog.isActive() is True
    watchdog.stop()

    assert [r.request_id for r in seen] == [req_id]
    assert loader.shutdown() is True
    del worker_ref, thread_ref
    loader.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    assert active_storage_scan_count() == 0
    assert _IN_FLIGHT_SCANS == {}
