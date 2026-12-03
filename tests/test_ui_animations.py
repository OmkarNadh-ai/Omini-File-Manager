"""Stage 9 Phase 2 unit tests for reusable Qt animation helpers and lifecycle safety."""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import (
    QAbstractAnimation,
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QItemSelectionModel,
    QParallelAnimationGroup,
    QPoint,
    QSequentialAnimationGroup,
    Qt,
)
from PySide6.QtGui import QColor, QImage, QPageSize, QPainter, QPdfWriter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsColorizeEffect,
    QGraphicsOpacityEffect,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from omnifile.core.models import FileEntry, LocationEntry
from omnifile.core.preview import PreviewKind
from omnifile.ui.animations import (
    DURATION_DETAILS_MS,
    DURATION_FOLDER_NAV_MS,
    DURATION_PREVIEW_MS,
    DURATION_SELECTION_MS,
    DURATION_VIEW_SWITCH_MS,
    OMNIFILE_REDUCED_MOTION_ENV,
    SPI_GETCLIENTAREAANIMATION,
    active_animation_count,
    animate_fade_slide,
    animate_opacity,
    animate_selection_pulse,
    animate_slide,
    effective_duration,
    get_reduced_motion_override,
    has_active_animation,
    is_reduced_motion_enabled,
    set_reduced_motion,
    stop_widget_animations,
)
from omnifile.ui.details_panel import DetailsPanel
from omnifile.ui.main_window import MainWindow
from omnifile.ui.preview_widget import PreviewWidget
from omnifile.ui.preview_worker import (
    PreviewResult,
    active_preview_run_count,
    is_pdf_preview_available,
)
from omnifile.ui.theme import ThemeManager, get_active_theme_manager


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_until(predicate, *, timeout_ms: int = 1500) -> bool:
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        QTest.qWait(10)
    QCoreApplication.processEvents()
    return bool(predicate())


def test_animation_duration_constants_and_reduced_motion_detection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert 180 <= DURATION_FOLDER_NAV_MS <= 220
    assert 160 <= DURATION_PREVIEW_MS <= 200
    assert 140 <= DURATION_DETAILS_MS <= 180
    assert 180 <= DURATION_VIEW_SWITCH_MS <= 220
    assert 100 <= DURATION_SELECTION_MS <= 140

    orig_override = get_reduced_motion_override()
    try:
        set_reduced_motion(None)
        monkeypatch.delenv(OMNIFILE_REDUCED_MOTION_ENV, raising=False)

        # Windows SPI_GETCLIENTAREAANIMATION: value=0 means animations disabled (reduced motion ON)
        spi_calls: list[int] = []

        class _FakeUser32Disabled:
            def SystemParametersInfoW(self, action, _param, pv_param, _winini) -> int:
                spi_calls.append(int(action.value))
                pv_param._obj.value = 0
                return 1

        assert (
            is_reduced_motion_enabled(
                platform_override="win32",
                env_override="",
                user32_override=_FakeUser32Disabled(),
            )
            is True
        )
        assert spi_calls == [SPI_GETCLIENTAREAANIMATION]

        class _FakeUser32Enabled:
            def SystemParametersInfoW(self, _action, _param, pv_param, _winini) -> int:
                pv_param._obj.value = 1
                return 1

        assert (
            is_reduced_motion_enabled(
                platform_override="win32",
                env_override="",
                user32_override=_FakeUser32Enabled(),
            )
            is False
        )

        # Failed SPI call or unsupported non-Windows platform fails safely to False
        class _FakeUser32Fail:
            def SystemParametersInfoW(self, *_args) -> int:
                return 0

        assert (
            is_reduced_motion_enabled(
                platform_override="win32",
                env_override="",
                user32_override=_FakeUser32Fail(),
            )
            is False
        )
        assert (
            is_reduced_motion_enabled(
                platform_override="linux",
                env_override="",
                user32_override=_FakeUser32Disabled(),
            )
            is False
        )

        # Environment variable override takes precedence over Windows SPI
        assert (
            is_reduced_motion_enabled(
                platform_override="win32",
                env_override="1",
                user32_override=_FakeUser32Enabled(),
            )
            is True
        )
        monkeypatch.setenv(OMNIFILE_REDUCED_MOTION_ENV, "true")
        assert effective_duration(200) == 0

        # Programmatic override supersedes environment and SPI
        set_reduced_motion(False)
        assert is_reduced_motion_enabled(platform_override="win32") is False
        assert effective_duration(200) == 200
        set_reduced_motion(True)
        assert is_reduced_motion_enabled(platform_override="linux", env_override="0") is True
        assert effective_duration(200) == 0
    finally:
        set_reduced_motion(orig_override)


def test_opacity_slide_fade_slide_and_pulse_completion_clean_effects(
    qapp: QApplication,
) -> None:
    set_reduced_motion(False)
    try:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(10, 12, 10, 12)
        child = QWidget(container)
        child.resize(120, 40)
        layout.addWidget(child)
        container.resize(160, 80)
        container.show()
        qapp.processEvents()

        rest_pos = QPoint(child.pos())

        # 1. Opacity completion removes temporary QGraphicsOpacityEffect when idle
        finished_opacity = False
        grp_opacity = animate_opacity(
            child,
            start_opacity=0.2,
            end_opacity=1.0,
            duration_ms=40,
            on_finished=lambda: nonlocal_set("op"),
        )

        markers: list[str] = []

        def nonlocal_set(tag: str) -> None:
            nonlocal finished_opacity
            markers.append(tag)
            if tag == "op":
                finished_opacity = True

        assert isinstance(grp_opacity, QParallelAnimationGroup)
        assert grp_opacity.animationCount() == 1
        assert grp_opacity.animationAt(0).easingCurve().type() == QEasingCurve.Type.OutCubic
        assert isinstance(child.graphicsEffect(), QGraphicsOpacityEffect)
        assert has_active_animation(child) is True

        assert _wait_until(lambda: finished_opacity)
        qapp.processEvents()
        assert has_active_animation(child) is False
        assert child.graphicsEffect() is None
        assert active_animation_count() == 0

        # 2. Slide completion restores exact rest position without creating opacity effect
        grp_slide = animate_slide(
            child,
            start_offset=(14, -6),
            duration_ms=40,
            on_finished=lambda: markers.append("slide"),
        )
        assert isinstance(grp_slide, QParallelAnimationGroup)
        assert child.graphicsEffect() is None
        assert child.pos() != rest_pos
        assert _wait_until(lambda: "slide" in markers)
        assert child.pos() == rest_pos
        assert child.graphicsEffect() is None

        # 3. Fade + Slide combination animates both and leaves zero effect / exact pos on finish
        grp_combo = animate_fade_slide(
            child,
            start_opacity=0.0,
            end_opacity=1.0,
            start_offset=(-12, 4),
            duration_ms=45,
            on_finished=lambda: markers.append("combo"),
        )
        assert isinstance(grp_combo, QParallelAnimationGroup)
        assert grp_combo.animationCount() == 2
        assert isinstance(child.graphicsEffect(), QGraphicsOpacityEffect)
        assert _wait_until(lambda: "combo" in markers)
        qapp.processEvents()
        assert child.pos() == rest_pos
        assert child.graphicsEffect() is None

        # 4. Sequential selection pulse uses QSequentialAnimationGroup and cleans up
        grp_pulse = animate_selection_pulse(
            child,
            dip_opacity=0.82,
            duration_ms=48,
            on_finished=lambda: markers.append("pulse"),
        )
        assert isinstance(grp_pulse, QSequentialAnimationGroup)
        assert grp_pulse.animationCount() == 2
        assert _wait_until(lambda: "pulse" in markers)
        qapp.processEvents()
        assert child.graphicsEffect() is None
        assert active_animation_count() == 0

        container.close()
        container.deleteLater()
        qapp.processEvents()
    finally:
        set_reduced_motion(None)


def test_cancellation_replacement_preserves_rest_pos_and_single_active_group(
    qapp: QApplication,
) -> None:
    set_reduced_motion(False)
    try:
        host = QWidget()
        target = QWidget(host)
        target.move(24, 18)
        target.resize(100, 40)
        host.resize(200, 120)
        host.show()
        qapp.processEvents()

        stale_finished_calls = 0

        def _stale_cb() -> None:
            nonlocal stale_finished_calls
            stale_finished_calls += 1

        first = animate_fade_slide(
            target,
            start_opacity=0.0,
            end_opacity=1.0,
            start_offset=(20, 0),
            duration_ms=300,
            on_finished=_stale_cb,
        )
        assert first is not None
        assert target.pos() == QPoint(44, 18)
        QTest.qWait(35)
        qapp.processEvents()

        # Rapid replacement mid-flight must stop `first`, restore true rest pos (24, 18),
        # and prevent `first` from firing its finished callback or drifting target pos.
        completed_second = False

        def _second_cb() -> None:
            nonlocal completed_second
            completed_second = True

        second = animate_fade_slide(
            target,
            start_opacity=0.25,
            end_opacity=1.0,
            start_offset=(-16, 0),
            duration_ms=50,
            on_finished=_second_cb,
        )
        assert second is not None
        assert second is not first
        assert first.state() == QAbstractAnimation.State.Stopped
        assert target.pos() == QPoint(8, 18)
        assert active_animation_count() == 1

        assert _wait_until(lambda: completed_second)
        qapp.processEvents()
        assert stale_finished_calls == 0
        assert target.pos() == QPoint(24, 18)
        assert target.graphicsEffect() is None
        assert active_animation_count() == 0

        # Explicit cancellation restores rest pos and removes graphics effect immediately
        third = animate_fade_slide(
            target,
            start_offset=(10, 10),
            duration_ms=300,
        )
        assert third is not None
        assert has_active_animation(target) is True
        stop_widget_animations(target, restore=True)
        qapp.processEvents()
        assert has_active_animation(target) is False
        assert target.pos() == QPoint(24, 18)
        assert target.graphicsEffect() is None
        assert active_animation_count() == 0

        host.close()
        host.deleteLater()
        qapp.processEvents()
    finally:
        set_reduced_motion(None)


def test_widget_destruction_during_active_animation_cleans_up_safely(
    qapp: QApplication,
) -> None:
    set_reduced_motion(False)
    try:
        widget = QWidget()
        widget.resize(120, 80)
        widget.show()
        qapp.processEvents()

        destroyed = False
        widget.destroyed.connect(lambda *_a: None)

        def _mark_destroyed(*_a) -> None:
            nonlocal destroyed
            destroyed = True

        widget.destroyed.connect(_mark_destroyed)
        grp = animate_fade_slide(
            widget,
            start_offset=(12, 0),
            duration_ms=400,
        )
        assert grp is not None
        assert active_animation_count() == 1

        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapp.processEvents()

        assert destroyed is True
        assert active_animation_count() == 0
    finally:
        set_reduced_motion(None)


def test_reduced_motion_completes_immediately_and_off_thread_is_safe_noop(
    qapp: QApplication,
) -> None:
    widget = QWidget()
    widget.move(12, 16)
    widget.resize(100, 60)
    widget.show()
    qapp.processEvents()

    try:
        done: list[str] = []
        set_reduced_motion(True)
        res = animate_fade_slide(
            widget,
            start_opacity=0.0,
            end_opacity=1.0,
            start_offset=(16, 0),
            duration_ms=200,
            on_finished=lambda: done.append("instant"),
        )
        assert res is None
        assert done == ["instant"]
        assert widget.pos() == QPoint(12, 16)
        assert widget.graphicsEffect() is None
        assert active_animation_count() == 0

        # Reduced-motion fade-out leaves target end_opacity=0.35 cleanly
        res_dim = animate_opacity(
            widget,
            start_opacity=1.0,
            end_opacity=0.35,
            duration_ms=160,
            on_finished=lambda: done.append("dimmed"),
        )
        assert res_dim is None
        assert done == ["instant", "dimmed"]
        effect = widget.graphicsEffect()
        assert isinstance(effect, QGraphicsOpacityEffect)
        assert effect.opacity() == pytest.approx(0.35)

        # Off-GUI-thread calls safely no-op without mutating widget or crashing
        set_reduced_motion(False)
        off_thread_res: list[object] = []

        def _worker() -> None:
            off_thread_res.append(animate_opacity(widget, duration_ms=120))

        t = threading.Thread(target=_worker)
        t.start()
        t.join(timeout=2.0)
        assert off_thread_res == [None]
        assert active_animation_count() == 0

        # stop_widget_animations called off the GUI thread is also a safe no-op
        grp = animate_opacity(widget, duration_ms=300)
        assert grp is not None
        assert has_active_animation(widget) is True

        t_stop = threading.Thread(target=lambda: stop_widget_animations(widget, restore=True))
        t_stop.start()
        t_stop.join(timeout=2.0)
        assert has_active_animation(widget) is True
        stop_widget_animations(widget, restore=True)
        assert has_active_animation(widget) is False

        # Existing non-opacity QGraphicsEffect is preserved (never overwritten or removed)
        colorize = QGraphicsColorizeEffect(widget)
        widget.setGraphicsEffect(colorize)
        markers: list[str] = []
        slide_with_existing = animate_fade_slide(
            widget,
            start_offset=(8, 0),
            duration_ms=40,
            on_finished=lambda: markers.append("kept"),
        )
        assert slide_with_existing is not None
        assert slide_with_existing.animationCount() == 1
        assert widget.graphicsEffect() is colorize
        assert _wait_until(lambda: "kept" in markers)
        assert widget.graphicsEffect() is colorize

        op_with_existing = animate_opacity(
            widget,
            duration_ms=40,
            on_finished=lambda: markers.append("op_noop"),
        )
        assert op_with_existing is None
        assert markers[-1] == "op_noop"
        assert widget.graphicsEffect() is colorize
    finally:
        set_reduced_motion(None)
        widget.close()
        widget.deleteLater()
        qapp.processEvents()


def test_phase3_navigation_directions_rapid_switching_and_breadcrumbs(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    root = tmp_path / "Workspace"
    sub_a = root / "Alpha"
    sub_a_deep = sub_a / "Deep"
    sub_b = root / "Beta"
    sub_empty = root / "Empty"
    for folder in (root, sub_a, sub_a_deep, sub_b, sub_empty):
        folder.mkdir(parents=True, exist_ok=True)
    (root / "root.txt").write_text("root", encoding="utf-8")
    (sub_a / "a.txt").write_text("a", encoding="utf-8")
    (sub_a_deep / "deep.txt").write_text("deep", encoding="utf-8")
    (sub_b / "b.txt").write_text("b", encoding="utf-8")

    locations = [
        LocationEntry("Root", root, "home", True),
        LocationEntry("Alpha", sub_a, "folder", True),
    ]

    set_reduced_motion(False)
    window: MainWindow | None = None
    try:
        window = MainWindow(
            initial_dir=root,
            locations_provider=lambda: locations,
            drives_provider=lambda: [],
            search_debounce_ms=0,
            confirm_shutdown_fn=lambda _parent: True,
        )
        window.resize(960, 540)
        window.show()
        qapp.processEvents()

        # Initial load must not leave startup animations running
        assert window.current_path == root
        assert active_animation_count() == 0

        # 1. Forward navigation into Alpha triggers forward slide (+dx -> 0) and breadcrumb fade
        assert window.navigate_to(sub_a) is True
        assert window._last_transition_direction == "forward"  # noqa: SLF001
        active_view = window.view_stack.currentWidget()
        assert active_view is window.file_view
        assert has_active_animation(active_view) is True
        assert active_view.pos().x() > 0
        assert has_active_animation(window.breadcrumbs.trail_container()) is True

        # Breadcrumb buttons remain immediately interactive while trail fade is still running
        root_crumb_btn = next(
            b
            for b in window.breadcrumbs.trail_container().findChildren(QPushButton)
            if b.text() == "Workspace"
        )
        assert root_crumb_btn.isEnabled() is True

        # Let forward animation settle cleanly without leaked effects
        assert _wait_until(lambda: active_animation_count() == 0)
        assert active_view.pos() == QPoint(0, 0)
        assert active_view.graphicsEffect() is None
        assert window.breadcrumbs.trail_container().graphicsEffect() is None

        # 2. Deeper navigation -> Go Back uses reverse (-dx) direction
        assert window.navigate_to(sub_a_deep) is True
        assert _wait_until(lambda: active_animation_count() == 0)
        assert window.go_back() is True
        assert window.current_path == sub_a
        assert window._last_transition_direction == "back"  # noqa: SLF001
        assert window.view_stack.currentWidget().pos().x() < 0

        # 3. Go Forward uses forward (+dx) direction
        assert window.go_forward() is True
        assert window.current_path == sub_a_deep
        assert window._last_transition_direction == "forward"  # noqa: SLF001
        assert window.view_stack.currentWidget().pos().x() > 0

        # 4. Go Up and real parent breadcrumb button click both use reverse ("back") direction
        assert window.go_up() is True
        assert window.current_path == sub_a
        assert window._last_transition_direction == "back"  # noqa: SLF001
        assert window.view_stack.currentWidget().pos().x() < 0

        workspace_btn = next(
            b
            for b in window.breadcrumbs.trail_container().findChildren(QPushButton)
            if b.text() == "Workspace"
        )
        workspace_btn.click()
        assert window.current_path == root
        assert window._last_transition_direction == "back"  # noqa: SLF001
        assert window.view_stack.currentWidget().pos().x() < 0

        # 5. Same-path refresh skips unnecessary navigation & breadcrumb animations
        assert _wait_until(lambda: active_animation_count() == 0)
        window.refresh()
        assert has_active_animation(window.view_stack.currentWidget()) is False
        assert has_active_animation(window.breadcrumbs.trail_container()) is False

        # 6. Rapid consecutive navigation (including empty folder -> populated folder): latest wins cleanly
        assert window.navigate_to(sub_a) is True
        assert window.navigate_to(sub_empty) is True
        assert window.view_stack.currentWidget() is window.empty_state
        assert has_active_animation(window.file_view) is False
        assert window.navigate_to(sub_b) is True
        assert window.current_path == sub_b
        assert window.view_stack.currentWidget() is window.file_view
        assert has_active_animation(window.empty_state) is False
        assert window._table_model.rowCount() == 1  # noqa: SLF001
        assert window._table_model.entry_at(0).name == "b.txt"  # noqa: SLF001

        assert _wait_until(lambda: active_animation_count() == 0)
        assert window.file_view.pos() == QPoint(0, 0)
        assert window.file_view.graphicsEffect() is None
        assert window.empty_state.graphicsEffect() is None

        # 7. Reduced motion completes navigation and breadcrumb transitions immediately
        set_reduced_motion(True)
        assert window.navigate_to(sub_a) is True
        assert window.current_path == sub_a
        assert active_animation_count() == 0
        assert window.file_view.pos() == QPoint(0, 0)
        assert window.file_view.graphicsEffect() is None
        assert window.breadcrumbs.trail_container().graphicsEffect() is None
    finally:
        set_reduced_motion(None)
        if window is not None:
            window.close()
            window.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0


def test_phase3_list_grid_transitions_scroll_selection_preservation_and_rapid_toggle(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    many_dir = tmp_path / "Many"
    many_dir.mkdir()
    for i in range(60):
        (many_dir / f"file_{i:02d}.txt").write_text("x", encoding="utf-8")

    set_reduced_motion(False)
    window: MainWindow | None = None
    try:
        window = MainWindow(
            initial_dir=many_dir,
            locations_provider=lambda: [],
            drives_provider=lambda: [],
            search_debounce_ms=0,
            confirm_shutdown_fn=lambda _parent: True,
        )
        window.resize(900, 420)
        window.show()
        qapp.processEvents()

        # Select an off-screen item and toggle List -> Grid -> List rapidly
        target_idx = window._proxy_model.index(45, 0)  # noqa: SLF001
        window.file_view.selectionModel().select(
            target_idx,
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
        )
        qapp.processEvents()

        window.set_view_mode("grid", persist=False)
        assert window.view_mode == "grid"
        assert window.view_stack.currentWidget() is window.grid_view
        assert has_active_animation(window.grid_view) is True
        assert has_active_animation(window.file_view) is False
        assert window.grid_view.viewport().rect().intersects(
            window.grid_view.visualRect(target_idx)
        ) is True

        # Rapid switch back mid-animation stops grid fade cleanly and starts list fade
        window.set_view_mode("list", persist=False)
        assert window.view_mode == "list"
        assert window.view_stack.currentWidget() is window.file_view
        assert has_active_animation(window.grid_view) is False
        assert window.grid_view.graphicsEffect() is None
        assert has_active_animation(window.file_view) is True
        assert [e.name for e in window.file_view.selected_entries()] == ["file_45.txt"]
        assert window.file_view.viewport().rect().intersects(
            window.file_view.visualRect(target_idx)
        ) is True

        # Repeated toggles clean up effects completely once settled
        window.set_view_mode("grid", persist=False)
        assert _wait_until(lambda: active_animation_count() == 0)
        assert window.grid_view.graphicsEffect() is None
        assert window.file_view.graphicsEffect() is None

        # Without selection, non-zero scroll position is preserved across List -> Grid
        window.file_view.selectionModel().clearSelection()
        window.set_view_mode("list", persist=False)
        assert _wait_until(lambda: active_animation_count() == 0)
        mid_idx = window._proxy_model.index(30, 0)  # noqa: SLF001
        window.file_view.scrollTo(mid_idx, window.file_view.ScrollHint.PositionAtTop)
        qapp.processEvents()
        assert window.file_view.verticalScrollBar().value() > 0

        window.set_view_mode("grid", persist=False)
        qapp.processEvents()
        assert window.grid_view.verticalScrollBar().value() > 0

        # Reduced motion switches immediately with zero active animations
        set_reduced_motion(True)
        window.set_view_mode("list", persist=False)
        assert active_animation_count() == 0
        assert window.file_view.graphicsEffect() is None
        assert window.grid_view.graphicsEffect() is None
    finally:
        set_reduced_motion(None)
        if window is not None:
            window.close()
            window.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0


def _make_entry(path: Path) -> FileEntry:
    stat_res = path.stat()
    is_dir = path.is_dir()
    return FileEntry(
        name=path.name,
        path=path,
        is_dir=is_dir,
        size_bytes=None if is_dir else stat_res.st_size,
        modified_at=datetime.fromtimestamp(stat_res.st_mtime),
        extension="" if is_dir else path.suffix.lower(),
        is_hidden=False,
    )


def _write_test_png(path: Path, width: int = 180, height: int = 100) -> None:
    img = QImage(width, height, QImage.Format.Format_RGBA8888)
    img.fill(QColor("#2563eb"))
    assert img.save(str(path), "PNG") is True


def _write_test_pdf(path: Path) -> None:
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    painter = QPainter(writer)
    painter.drawText(80, 80, "Phase 4 PDF Preview")
    painter.end()


def test_phase4_details_panel_metadata_placeholder_and_rapid_selection(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    folder = tmp_path / "SubFolder"
    folder.mkdir()
    note_a = tmp_path / "alpha.txt"
    note_b = tmp_path / "beta.txt"
    note_a.write_text("Alpha contents", encoding="utf-8")
    note_b.write_text("Beta contents", encoding="utf-8")

    entry_dir = _make_entry(folder)
    entry_a = _make_entry(note_a)
    entry_b = _make_entry(note_b)

    set_reduced_motion(False)
    panel: DetailsPanel | None = None
    try:
        panel = DetailsPanel()
        panel.resize(320, 620)
        panel.show()
        qapp.processEvents()

        # Startup stays on placeholder without running a phantom initial animation
        assert panel._stack.currentIndex() == 0  # noqa: SLF001
        assert active_animation_count() == 0

        # Selecting a folder updates metadata immediately and animates _metadata_container only
        panel.show_selection([entry_dir])
        assert panel._stack.currentIndex() == 1  # noqa: SLF001
        assert panel._item_name_label.text() == "SubFolder"  # noqa: SLF001
        assert panel.preview_state() == "empty"
        assert has_active_animation(panel._metadata_container) is True  # noqa: SLF001
        assert has_active_animation(panel) is False

        # Rapid selection changes replace active metadata motion cleanly without drifting
        panel.show_selection([entry_a])
        assert panel._item_name_label.text() == "alpha.txt"  # noqa: SLF001
        assert has_active_animation(panel._metadata_container) is True  # noqa: SLF001

        panel.show_selection([entry_b])
        assert panel._item_name_label.text() == "beta.txt"  # noqa: SLF001
        assert has_active_animation(panel._metadata_container) is True  # noqa: SLF001

        # Wait for preview + animations to finish cleanly and check position restored to layout origin
        assert _wait_until(
            lambda: not panel.preview_widget.is_busy() and active_animation_count() == 0
        )
        assert panel.preview_state() == "text"
        rest_pos = QPoint(panel._metadata_container.pos())  # noqa: SLF001
        assert rest_pos == QPoint(16, 16)
        assert panel._metadata_container.graphicsEffect() is None  # noqa: SLF001

        # Repeating exact same single selection should not re-trigger redundant animation
        panel.show_selection([entry_b])
        assert active_animation_count() == 0

        # Multi-selection summarizes immediately and animates _metadata_container without drifting rest pos
        panel.show_selection([entry_a, entry_b])
        assert panel._item_name_label.text() == "2 items selected"  # noqa: SLF001
        assert panel.preview_state() == "empty"
        assert has_active_animation(panel._metadata_container) is True  # noqa: SLF001
        assert _wait_until(lambda: active_animation_count() == 0)
        assert panel._metadata_container.pos() == rest_pos  # noqa: SLF001

        # Clearing selection mid-new-animation restores placeholder immediately and cleans up metadata motion
        panel.show_selection([entry_a])
        assert has_active_animation(panel._metadata_container) is True  # noqa: SLF001
        panel.show_selection([])
        assert panel._stack.currentIndex() == 0  # noqa: SLF001
        assert panel.preview_state() == "empty"
        assert has_active_animation(panel._metadata_container) is False  # noqa: SLF001
        assert panel._metadata_container.graphicsEffect() is None  # noqa: SLF001
        assert has_active_animation(panel._placeholder_page) is True  # noqa: SLF001

        assert _wait_until(lambda: active_animation_count() == 0)
        assert panel._placeholder_page.graphicsEffect() is None  # noqa: SLF001
    finally:
        set_reduced_motion(None)
        if panel is not None:
            panel.close()
            panel.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0


def test_phase4_details_panel_has_no_parent_child_competing_opacity_effects(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    note = tmp_path / "preview_check.txt"
    note.write_text("hello world", encoding="utf-8")
    entry = _make_entry(note)

    set_reduced_motion(False)
    panel: DetailsPanel | None = None
    try:
        panel = DetailsPanel()
        panel.resize(320, 620)
        panel.show()
        qapp.processEvents()

        # Verify _metadata_container is not an ancestor of preview_widget
        assert panel._metadata_container.isAncestorOf(panel.preview_widget) is False  # noqa: SLF001

        panel.show_selection([entry])
        # Wait until preview worker delivers text result so preview page fades in
        assert _wait_until(
            lambda: panel.preview_state() == "text"
            and not panel.preview_widget.is_busy()
        )
        # While metadata or preview fades are running, no ancestor of preview_widget holds a QGraphicsEffect
        content_widget = panel.findChild(QWidget, "DetailsContentWidget")
        scroll_widget = panel.findChild(QWidget, "DetailsScrollArea")
        assert panel.graphicsEffect() is None
        assert scroll_widget is not None and scroll_widget.graphicsEffect() is None
        assert content_widget is not None and content_widget.graphicsEffect() is None
        assert panel.preview_widget.graphicsEffect() is None

        assert _wait_until(lambda: active_animation_count() == 0)
    finally:
        set_reduced_motion(None)
        if panel is not None:
            panel.close()
            panel.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0


def test_phase4_preview_widget_fades_loaded_pages_across_preview_kinds(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    text_file = tmp_path / "readme.txt"
    text_file.write_text("Line 1\nLine 2", encoding="utf-8")
    png_file = tmp_path / "photo.png"
    _write_test_png(png_file)
    unsupported_file = tmp_path / "binary.exe"
    unsupported_file.write_bytes(b"MZ\x90\x00")
    corrupt_png = tmp_path / "broken.png"
    corrupt_png.write_bytes(b"\x89PNG\r\n\x1a\ncorrupted")

    cases: list[tuple[Path, str, str]] = [
        (text_file, "text", "_text_page"),
        (png_file, "image", "_image_page"),
        (unsupported_file, "unsupported", "_unsupported_page"),
        (corrupt_png, "error", "_error_page"),
    ]
    if is_pdf_preview_available():
        pdf_file = tmp_path / "doc.pdf"
        _write_test_pdf(pdf_file)
        cases.append((pdf_file, "pdf", "_pdf_page"))

    set_reduced_motion(False)
    widget: PreviewWidget | None = None
    try:
        widget = PreviewWidget()
        widget.resize(280, 320)
        widget.show()
        qapp.processEvents()

        assert widget.current_state() == "empty"
        assert active_animation_count() == 0

        for path, expected_state, page_attr in cases:
            widget.request_preview(path)
            assert widget.current_state() == "loading"
            assert has_active_animation(widget._loading_page) is False  # noqa: SLF001

            assert _wait_until(
                lambda: widget.current_state() == expected_state and not widget.is_busy()
            )
            target_page = getattr(widget, page_attr)
            assert isinstance(target_page, QWidget)
            assert widget._stack.currentWidget() is target_page  # noqa: SLF001
            assert has_active_animation(target_page) is True

            assert _wait_until(lambda: active_animation_count() == 0)
            assert target_page.graphicsEffect() is None
    finally:
        set_reduced_motion(None)
        if widget is not None:
            widget.close()
            widget.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0


def test_phase4_preview_widget_clear_supersede_and_stale_result_suppression(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    file_one = tmp_path / "one.txt"
    file_two = tmp_path / "two.txt"
    file_one.write_text("First preview", encoding="utf-8")
    file_two.write_text("Second preview", encoding="utf-8")

    set_reduced_motion(False)
    widget: PreviewWidget | None = None
    try:
        widget = PreviewWidget()
        widget.resize(280, 320)
        widget.show()
        qapp.processEvents()

        # Load file_one -> start fade -> clear() cancels fade immediately
        req1 = widget.request_preview(file_one)
        assert _wait_until(
            lambda: widget.current_state() == "text" and not widget.is_busy()
        )
        assert has_active_animation(widget._text_page) is True  # noqa: SLF001

        widget.clear()
        assert widget.current_state() == "empty"
        assert widget._stack.currentWidget() is widget._empty_page  # noqa: SLF001
        assert has_active_animation(widget._text_page) is False  # noqa: SLF001
        assert widget._text_page.graphicsEffect() is None  # noqa: SLF001
        assert active_animation_count() == 0

        # Delivering a stale PreviewResult for req1 after clear() does NOT update or animate
        widget._on_preview_ready(  # noqa: SLF001
            PreviewResult(
                request_id=req1,
                path=file_one,
                kind=PreviewKind.UNSUPPORTED,
                message="stale",
            )
        )
        assert widget.current_state() == "empty"
        assert active_animation_count() == 0

        # Superseding an active fade with a new request_preview stops previous page fade cleanly
        req2 = widget.request_preview(file_one)
        assert _wait_until(
            lambda: widget.current_state() == "text" and not widget.is_busy()
        )
        assert has_active_animation(widget._text_page) is True  # noqa: SLF001

        req3 = widget.request_preview(file_two)
        assert req3 > req2
        assert widget.current_state() == "loading"
        assert has_active_animation(widget._text_page) is False  # noqa: SLF001
        assert widget._text_page.graphicsEffect() is None  # noqa: SLF001

        # Cancelled result matching req3 or stale req2 is ignored
        widget._on_preview_ready(  # noqa: SLF001
            PreviewResult(
                request_id=req2,
                path=file_one,
                kind=PreviewKind.UNAVAILABLE,
                message="stale error",
            )
        )
        widget._on_preview_ready(  # noqa: SLF001
            PreviewResult(
                request_id=req3,
                path=file_two,
                kind=PreviewKind.UNAVAILABLE,
                cancelled=True,
                message="cancelled",
            )
        )
        assert widget.current_state() != "error"

        assert _wait_until(
            lambda: widget.current_state() == "text"
            and not widget.is_busy()
            and active_animation_count() == 0
        )
        assert "Second preview" in widget._text_edit.toPlainText()  # noqa: SLF001
        assert widget._text_page.graphicsEffect() is None  # noqa: SLF001
    finally:
        set_reduced_motion(None)
        if widget is not None:
            widget.close()
            widget.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0


def test_phase4_details_and_preview_reduced_motion_immediate(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    note = tmp_path / "reduced.txt"
    note.write_text("Reduced motion body", encoding="utf-8")
    entry = _make_entry(note)

    set_reduced_motion(True)
    panel: DetailsPanel | None = None
    try:
        panel = DetailsPanel()
        panel.resize(320, 620)
        panel.show()
        qapp.processEvents()

        panel.show_selection([entry])
        assert active_animation_count() == 0
        assert panel._stack.currentIndex() == 1  # noqa: SLF001
        assert panel._metadata_container.graphicsEffect() is None  # noqa: SLF001

        assert _wait_until(
            lambda: panel.preview_state() == "text" and not panel.preview_widget.is_busy()
        )
        assert active_animation_count() == 0
        assert panel.preview_widget._text_page.graphicsEffect() is None  # noqa: SLF001

        panel.show_selection([])
        assert active_animation_count() == 0
        assert panel._stack.currentIndex() == 0  # noqa: SLF001
        assert panel._placeholder_page.graphicsEffect() is None  # noqa: SLF001
    finally:
        set_reduced_motion(None)
        if panel is not None:
            panel.close()
            panel.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0


def test_phase4_same_path_metadata_and_warning_signature_changes(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    note = tmp_path / "dynamic.txt"
    note.write_text("v1", encoding="utf-8")
    entry_v1 = _make_entry(note)

    set_reduced_motion(False)
    panel: DetailsPanel | None = None
    try:
        panel = DetailsPanel()
        panel.resize(320, 620)
        panel.show()
        qapp.processEvents()

        # Repeating placeholder while already on placeholder does not animate
        panel.show_selection([])
        assert active_animation_count() == 0

        # Initial selection -> settle
        panel.show_selection([entry_v1])
        assert has_active_animation(panel._metadata_container) is True  # noqa: SLF001
        assert _wait_until(
            lambda: not panel.preview_widget.is_busy() and active_animation_count() == 0
        )
        assert "v1" in panel.preview_widget._text_edit.toPlainText()  # noqa: SLF001

        # Exact same entry again does not animate
        panel.show_selection([entry_v1])
        assert active_animation_count() == 0

        # Modified size/mtime on the same path updates metadata, re-animates, and reloads preview
        note.write_text("version-two-updated-content", encoding="utf-8")
        entry_v2 = FileEntry(
            name=note.name,
            path=note,
            is_dir=False,
            size_bytes=note.stat().st_size,
            modified_at=datetime.fromtimestamp(entry_v1.modified_at.timestamp() + 5.0)
            if entry_v1.modified_at is not None
            else datetime.now(),
            extension=".txt",
            is_hidden=False,
        )
        panel.show_selection([entry_v2])
        assert has_active_animation(panel._metadata_container) is True  # noqa: SLF001
        assert _wait_until(
            lambda: not panel.preview_widget.is_busy() and active_animation_count() == 0
        )
        assert "version-two-updated-content" in panel.preview_widget._text_edit.toPlainText()  # noqa: SLF001

        # Warning state transition on same path updates immediately, clears preview, and animates
        note.unlink()
        panel.show_selection([entry_v2])
        assert panel.preview_state() == "empty"
        assert "no longer available" in panel.displayed_fields()["warning"]
        assert has_active_animation(panel._metadata_container) is True  # noqa: SLF001
        assert _wait_until(lambda: active_animation_count() == 0)

        # Unchanged unavailable entry repeat stays idle
        panel.show_selection([entry_v2])
        assert active_animation_count() == 0
    finally:
        set_reduced_motion(None)
        if panel is not None:
            panel.close()
            panel.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0


def test_phase4_mainwindow_selection_preview_close_stops_animations_and_repeated_stop_safe(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    folder = tmp_path / "Workspace"
    folder.mkdir()
    note = folder / "sample.txt"
    note.write_text("Window integration preview body", encoding="utf-8")

    set_reduced_motion(False)
    window: MainWindow | None = None
    try:
        window = MainWindow(
            initial_dir=folder,
            locations_provider=lambda: [],
            drives_provider=lambda: [],
            search_debounce_ms=0,
            confirm_shutdown_fn=lambda _parent: True,
        )
        window.resize(1024, 640)
        window.show()
        qapp.processEvents()
        assert _wait_until(lambda: active_animation_count() == 0)

        # Select sample.txt in MainWindow -> DetailsPanel metadata animates immediately
        idx = window._proxy_model.index(0, 0)  # noqa: SLF001
        sel_model = window.file_view.selectionModel()
        assert sel_model is not None
        sel_model.select(
            idx,
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
        )
        assert window.details_panel.displayed_fields()["name"] == "sample.txt"
        assert has_active_animation(window.details_panel._metadata_container) is True  # noqa: SLF001

        # Wait until worker finishes -> PreviewWidget text page starts fading in
        assert _wait_until(
            lambda: window.details_panel.preview_state() == "text"
            and not window.details_panel.preview_widget.is_busy()
        )
        assert has_active_animation(window.details_panel.preview_widget._text_page) is True  # noqa: SLF001

        # Repeated stop_animations() is idempotent and clears active details + preview effects cleanly
        window.details_panel.stop_animations()
        window.details_panel.stop_animations()
        assert has_active_animation(window.details_panel._metadata_container) is False  # noqa: SLF001
        assert has_active_animation(window.details_panel._placeholder_page) is False  # noqa: SLF001
        assert has_active_animation(window.details_panel.preview_widget._text_page) is False  # noqa: SLF001
        assert window.details_panel._metadata_container.graphicsEffect() is None  # noqa: SLF001
        assert window.details_panel.preview_widget._text_page.graphicsEffect() is None  # noqa: SLF001

        # Cross-thread stop_animations() call is safely ignored without raising
        errors: list[BaseException] = []

        def _off_thread_stop() -> None:
            try:
                assert window is not None
                window.details_panel.stop_animations()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        thread = threading.Thread(target=_off_thread_stop)
        thread.start()
        thread.join(timeout=2.0)
        assert errors == []

        # Trigger placeholder fade then re-select sample.txt and close MainWindow mid-animation
        sel_model.clearSelection()
        assert has_active_animation(window.details_panel._placeholder_page) is True  # noqa: SLF001
        sel_model.select(
            idx,
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
        )
        assert _wait_until(
            lambda: window.details_panel.preview_state() == "text"
            and not window.details_panel.preview_widget.is_busy()
        )
        assert has_active_animation(window.details_panel.preview_widget._text_page) is True  # noqa: SLF001

        # Closing MainWindow (before deleteLater) stops details and preview animations immediately
        assert window.close() is True
        assert active_animation_count() == 0
        assert window.details_panel._metadata_container.graphicsEffect() is None  # noqa: SLF001
        assert window.details_panel._placeholder_page.graphicsEffect() is None  # noqa: SLF001
        assert window.details_panel.preview_widget._text_page.graphicsEffect() is None  # noqa: SLF001
    finally:
        set_reduced_motion(None)
        if window is not None:
            window.close()
            window.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0


def test_phase5_combined_navigation_view_preview_and_virtual_stress_sequence(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    root = tmp_path / "StressRoot"
    alpha = root / "Alpha"
    deep = alpha / "Deep"
    beta = root / "Beta"
    for folder in (root, alpha, deep, beta):
        folder.mkdir(parents=True, exist_ok=True)
    (alpha / "one.txt").write_text("Alpha one", encoding="utf-8")
    (alpha / "two.txt").write_text("Alpha two", encoding="utf-8")
    _write_test_png(alpha / "pic.png", 160, 90)
    (beta / "beta.txt").write_text("Beta body", encoding="utf-8")
    (deep / "deep.txt").write_text("Deep body", encoding="utf-8")

    set_reduced_motion(False)
    window: MainWindow | None = None
    try:
        window = MainWindow(
            initial_dir=root,
            locations_provider=lambda: [],
            drives_provider=lambda: [],
            search_debounce_ms=0,
            confirm_shutdown_fn=lambda _parent: True,
        )
        window.resize(1080, 680)
        window.show()
        qapp.processEvents()
        assert _wait_until(lambda: active_animation_count() == 0)

        # 1. Rapid folder navigation + Back/Forward bursts
        assert window.navigate_to(alpha) is True
        assert window.navigate_to(deep) is True
        assert window.navigate_to(beta) is True
        assert window.go_back() is True
        assert window.current_path == deep
        assert window.go_back() is True
        assert window.current_path == alpha
        assert window.go_forward() is True
        assert window.current_path == deep
        assert window.go_back() is True
        assert window.current_path == alpha

        # 2. Rapid List/Grid view toggles
        window.set_view_mode("grid", persist=False)
        window.set_view_mode("list", persist=False)
        window.set_view_mode("grid", persist=False)
        window.set_view_mode("list", persist=False)
        assert window.view_mode == "list"
        assert window.view_stack.currentWidget() is window.file_view

        # 3. Rapid file selections -> clear mid-animation -> latest selection wins
        sel_model = window.file_view.selectionModel()
        assert sel_model is not None

        def _select_name_in_alpha(name: str) -> None:
            for row in range(window._proxy_model.rowCount()):  # noqa: SLF001
                idx = window._proxy_model.index(row, 0)  # noqa: SLF001
                entry = window._proxy_model.entry_at_proxy_index(idx)  # noqa: SLF001
                if entry is not None and entry.name == name:
                    sel_model.select(
                        idx,
                        QItemSelectionModel.SelectionFlag.ClearAndSelect
                        | QItemSelectionModel.SelectionFlag.Rows,
                    )
                    return
            raise AssertionError(f"Missing {name}")

        _select_name_in_alpha("one.txt")
        _select_name_in_alpha("pic.png")
        _select_name_in_alpha("two.txt")
        assert window.details_panel.displayed_fields()["name"] == "two.txt"
        assert has_active_animation(window.details_panel._metadata_container) is True  # noqa: SLF001

        # Clear mid-metadata-animation restores placeholder immediately
        sel_model.clearSelection()
        assert window.details_panel.is_showing_placeholder() is True
        assert window.details_panel.preview_state() == "empty"

        # 4. Select file -> wait for preview animation start -> navigate mid-preview animation
        _select_name_in_alpha("one.txt")
        assert _wait_until(
            lambda: window.details_panel.preview_state() == "text"
            and not window.details_panel.preview_widget.is_busy()
        )
        assert has_active_animation(window.details_panel.preview_widget._text_page) is True  # noqa: SLF001

        assert window.navigate_to(beta) is True
        assert window.current_path == beta
        assert window.details_panel.is_showing_placeholder() is True
        assert window.details_panel.preview_state() == "empty"
        assert has_active_animation(window.details_panel.preview_widget._text_page) is False  # noqa: SLF001

        # 5. Open Recent Files and Storage Analysis during transitions
        window.sidebar.recent_button.click()
        assert window.location_mode == "recent"
        window.sidebar.storage_button.click()
        assert window.location_mode == "storage"
        assert window._main_stack.currentWidget() is window.storage_view  # noqa: SLF001
        assert has_active_animation(window.storage_view) is True
        assert window.go_back() is True
        assert window.location_mode == "recent"
        assert window.go_back() is True
        assert window.location_mode == "directory"
        assert window.current_path == beta

        # 6. Close mid-animation stops everything safely with zero active workers or effects
        assert window.close() is True
        assert active_animation_count() == 0
        assert active_preview_run_count() == 0
    finally:
        set_reduced_motion(None)
        if window is not None:
            window.close()
            window.deleteLater()
            qapp.processEvents()
        assert active_animation_count() == 0
        assert active_preview_run_count() == 0


def test_phase5_dark_light_themes_reduced_motion_and_repeated_leak_diagnostics(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    folder_a = tmp_path / "ThemeA"
    folder_b = tmp_path / "ThemeB"
    folder_a.mkdir()
    folder_b.mkdir()
    (folder_a / "alpha.txt").write_text("Dark and Light preview", encoding="utf-8")
    _write_test_png(folder_a / "thumb.png", 140, 80)
    (folder_b / "beta.txt").write_text("Folder B item", encoding="utf-8")

    prev_manager = get_active_theme_manager()
    manager = ThemeManager(initial_theme="dark")
    manager.apply_to_application(qapp)

    set_reduced_motion(False)
    window: MainWindow | None = None
    try:
        window = MainWindow(
            initial_dir=folder_a,
            locations_provider=lambda: [],
            drives_provider=lambda: [],
            search_debounce_ms=0,
            theme_manager=manager,
            confirm_shutdown_fn=lambda _parent: True,
        )
        window.resize(1040, 660)
        window.show()
        qapp.processEvents()
        assert _wait_until(lambda: active_animation_count() == 0)

        # Verify full interaction pass in Dark, then toggle to Light and verify again
        for expected_theme in ("dark", "light"):
            if window._tokens.name != expected_theme:  # noqa: SLF001
                window.toggle_theme()
            assert window._tokens.name == expected_theme  # noqa: SLF001

            assert window.navigate_to(folder_b) is True
            assert window.go_back() is True
            window.set_view_mode("grid", persist=False)
            window.set_view_mode("list", persist=False)

            sel_model = window.file_view.selectionModel()
            assert sel_model is not None
            idx = window._proxy_model.index(0, 0)  # noqa: SLF001
            sel_model.select(
                idx,
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
            )
            assert _wait_until(
                lambda: not window.details_panel.preview_widget.is_busy()
                and active_animation_count() == 0
            )
            sel_model.clearSelection()
            assert _wait_until(lambda: active_animation_count() == 0)

        # Repeated 20-cycle resource-leak diagnostic: zero retained QAbstractAnimation objects or effects
        for step in range(20):
            target_dir = folder_b if (step % 2 == 0) else folder_a
            assert window.navigate_to(target_dir) is True
            window.set_view_mode("grid" if step % 2 == 0 else "list", persist=False)
            sel_model = window.file_view.selectionModel()
            assert sel_model is not None
            idx = window._proxy_model.index(0, 0)  # noqa: SLF001
            sel_model.select(
                idx,
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
            )

        assert _wait_until(
            lambda: not window.details_panel.preview_widget.is_busy()
            and active_animation_count() == 0,
            timeout_ms=2500,
        )
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qapp.processEvents()

        assert active_animation_count() == 0
        assert active_preview_run_count() == 0
        assert window.findChildren(QAbstractAnimation) == []
        for widget in (
            window.file_view,
            window.grid_view,
            window.empty_state,
            window.storage_view,
            window.breadcrumbs.trail_container(),
            window.details_panel._metadata_container,  # noqa: SLF001
            window.details_panel._placeholder_page,  # noqa: SLF001
            *window.details_panel.preview_widget._pages,  # noqa: SLF001
        ):
            assert widget.graphicsEffect() is None

        # Reduced-motion pass: immediate navigation, view switch, selection, preview, and theme switch
        set_reduced_motion(True)
        window.toggle_theme()
        assert window.navigate_to(folder_a) is True
        assert window.file_view.pos() == QPoint(0, 0)
        window.set_view_mode("grid", persist=False)
        assert active_animation_count() == 0
        sel_model = window.file_view.selectionModel()
        assert sel_model is not None
        sel_model.select(
            window._proxy_model.index(0, 0),  # noqa: SLF001
            QItemSelectionModel.SelectionFlag.ClearAndSelect,
        )
        assert window.details_panel._metadata_container.pos() == QPoint(16, 16)  # noqa: SLF001
        assert _wait_until(lambda: not window.details_panel.preview_widget.is_busy())
        assert active_animation_count() == 0
        assert window.findChildren(QAbstractAnimation) == []
    finally:
        set_reduced_motion(None)
        if window is not None:
            window.close()
            window.deleteLater()
            qapp.processEvents()
        if prev_manager is not None:
            prev_manager.apply_to_application(qapp)
        assert active_animation_count() == 0
        assert active_preview_run_count() == 0
