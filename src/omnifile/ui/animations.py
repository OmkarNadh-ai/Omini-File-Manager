"""Lightweight, GUI-thread-safe Qt animation helpers for OmniFile Manager."""

from __future__ import annotations

import ctypes
import os
import sys
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import (
    QAbstractAnimation,
    QCoreApplication,
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QSequentialAnimationGroup,
    QThread,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

SPI_GETCLIENTAREAANIMATION = 0x1042
OMNIFILE_REDUCED_MOTION_ENV = "OMNIFILE_REDUCED_MOTION"

DURATION_FOLDER_NAV_MS = 200
DURATION_PREVIEW_MS = 180
DURATION_DETAILS_MS = 160
DURATION_VIEW_SWITCH_MS = 200
DURATION_SELECTION_MS = 120

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSY_VALUES = frozenset({"0", "false", "no", "off"})

_REDUCED_MOTION_OVERRIDE: bool | None = None


@dataclass(slots=True)
class _ActiveMotion:
    """Tracks the single active animation owning a widget's temporary motion state."""

    widget_id: int
    widget_ref: weakref.ref[QWidget]
    group: QAbstractAnimation
    effect: QGraphicsOpacityEffect | None
    rest_pos: QPoint | None
    end_opacity: float
    remove_effect_on_finish: bool
    on_finished: Callable[[], None] | None
    destroyed_slot: Callable[..., None] | None = None
    finished_slot: Callable[[], None] | None = None


_ACTIVE_MOTIONS: dict[int, _ActiveMotion] = {}


def set_reduced_motion(enabled: bool | None) -> None:
    """Set a programmatic reduced-motion override (`None` restores auto-detection)."""
    global _REDUCED_MOTION_OVERRIDE
    if enabled is None:
        _REDUCED_MOTION_OVERRIDE = None
    else:
        _REDUCED_MOTION_OVERRIDE = bool(enabled)


def get_reduced_motion_override() -> bool | None:
    """Return the current programmatic reduced-motion override, or `None`."""
    return _REDUCED_MOTION_OVERRIDE


def _parse_bool_env(raw: str | None) -> bool | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    if cleaned in _TRUTHY_VALUES:
        return True
    if cleaned in _FALSY_VALUES:
        return False
    return None


def _query_windows_client_area_animation(user32_override: Any = None) -> bool | None:
    """Return True if Windows animations are enabled, False if disabled, or None on error."""
    user32 = user32_override
    if user32 is None:
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return None
        try:
            user32 = getattr(windll, "user32", None)
        except OSError:
            return None
    if user32 is None or not hasattr(user32, "SystemParametersInfoW"):
        return None

    enabled = ctypes.c_int(1)
    try:
        ok = int(
            user32.SystemParametersInfoW(
                ctypes.c_uint(SPI_GETCLIENTAREAANIMATION),
                ctypes.c_uint(0),
                ctypes.byref(enabled),
                ctypes.c_uint(0),
            )
        )
    except (OSError, AttributeError, ctypes.ArgumentError, TypeError, ValueError):
        return None

    if ok == 0:
        return None
    return bool(enabled.value)


def is_reduced_motion_enabled(
    *,
    platform_override: str | None = None,
    env_override: str | None = None,
    user32_override: Any = None,
) -> bool:
    """Return True when reduced motion is enabled via override, env var, or Windows SPI."""
    if _REDUCED_MOTION_OVERRIDE is not None:
        return _REDUCED_MOTION_OVERRIDE

    env_val = env_override if env_override is not None else os.environ.get(OMNIFILE_REDUCED_MOTION_ENV)
    parsed_env = _parse_bool_env(env_val)
    if parsed_env is not None:
        return parsed_env

    os_platform = platform_override if platform_override is not None else sys.platform
    if os_platform != "win32":
        return False

    win_enabled = _query_windows_client_area_animation(user32_override)
    if win_enabled is None:
        return False
    return not win_enabled


def effective_duration(duration_ms: int, *, reduced_motion: bool | None = None) -> int:
    """Resolve effective duration in ms (`0` when reduced motion is active)."""
    reduced = is_reduced_motion_enabled() if reduced_motion is None else bool(reduced_motion)
    if reduced:
        return 0
    return max(0, int(duration_ms))


def _is_gui_thread_for(widget: QWidget) -> bool:
    """Return True only when executing on `widget`'s owning GUI thread."""
    try:
        widget_thread = widget.thread()
    except RuntimeError:
        return False
    current_thread = QThread.currentThread()
    if current_thread != widget_thread:
        return False
    app = QCoreApplication.instance()
    if app is not None and app.thread() != current_thread:
        return False
    return True


def _coerce_offset(offset: QPoint | tuple[int, int]) -> QPoint:
    if isinstance(offset, QPoint):
        return QPoint(offset)
    dx, dy = offset
    return QPoint(int(dx), int(dy))


def _clamp_opacity(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _safe_detach_effect(widget: QWidget, effect: QGraphicsOpacityEffect | None) -> None:
    if effect is None:
        return
    try:
        if widget.graphicsEffect() is effect:
            widget.setGraphicsEffect(None)
    except RuntimeError:
        pass


def _disconnect_record_signals(record: _ActiveMotion) -> None:
    widget = record.widget_ref()
    if widget is not None and record.destroyed_slot is not None:
        try:
            widget.destroyed.disconnect(record.destroyed_slot)
        except (RuntimeError, TypeError):
            pass
    if record.finished_slot is not None:
        try:
            record.group.finished.disconnect(record.finished_slot)
        except (RuntimeError, TypeError):
            pass


def _finalize_record(record: _ActiveMotion, *, invoke_callback: bool) -> None:
    _disconnect_record_signals(record)
    widget = record.widget_ref()
    if widget is not None:
        try:
            if record.rest_pos is not None:
                widget.move(record.rest_pos)
            if record.effect is not None:
                if record.remove_effect_on_finish and record.end_opacity >= 0.999:
                    _safe_detach_effect(widget, record.effect)
                else:
                    record.effect.setOpacity(record.end_opacity)
        except RuntimeError:
            pass

    try:
        record.group.deleteLater()
    except RuntimeError:
        pass

    if invoke_callback and record.on_finished is not None:
        record.on_finished()


def _on_widget_destroyed(widget_id: int) -> None:
    record = _ACTIVE_MOTIONS.pop(widget_id, None)
    if record is None:
        return
    try:
        if record.group.state() != QAbstractAnimation.State.Stopped:
            record.group.stop()
    except RuntimeError:
        pass
    # Parent-owned QObject teardown cleans up `group` safely; avoid calling methods on dying widget.


def _on_group_finished(widget_id: int, group: QAbstractAnimation) -> None:
    record = _ACTIVE_MOTIONS.get(widget_id)
    if record is None or record.group is not group:
        return
    _ACTIVE_MOTIONS.pop(widget_id, None)
    _finalize_record(record, invoke_callback=True)


def has_active_animation(widget: QWidget | None) -> bool:
    """Return True if `widget` currently has a running managed animation."""
    if widget is None:
        return False
    record = _ACTIVE_MOTIONS.get(id(widget))
    if record is None:
        return False
    try:
        return record.group.state() == QAbstractAnimation.State.Running
    except RuntimeError:
        _ACTIVE_MOTIONS.pop(id(widget), None)
        return False


def active_animation_count() -> int:
    """Return the count of currently tracked active widget animations."""
    return len(_ACTIVE_MOTIONS)


def stop_widget_animations(widget: QWidget | None, *, restore: bool = True) -> None:
    """Stop any managed animation running on `widget` and optionally restore rest state."""
    if widget is None or not _is_gui_thread_for(widget):
        return
    widget_id = id(widget)
    record = _ACTIVE_MOTIONS.pop(widget_id, None)
    if record is None:
        return

    try:
        if record.group.state() != QAbstractAnimation.State.Stopped:
            record.group.stop()
    except RuntimeError:
        pass

    if restore:
        _finalize_record(record, invoke_callback=False)
    else:
        _disconnect_record_signals(record)
        try:
            record.group.deleteLater()
        except RuntimeError:
            pass


def _attach_or_reuse_opacity_effect(
    widget: QWidget,
    initial_opacity: float,
) -> QGraphicsOpacityEffect | None:
    existing = widget.graphicsEffect()
    if isinstance(existing, QGraphicsOpacityEffect):
        existing.setOpacity(initial_opacity)
        return existing
    if existing is not None:
        # Preserve caller-owned non-opacity QGraphicsEffect rather than overwriting it.
        return None
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(initial_opacity)
    widget.setGraphicsEffect(effect)
    return effect


def _prepare_immediate_completion(
    widget: QWidget,
    *,
    end_opacity: float | None,
    remove_effect_on_finish: bool,
    on_finished: Callable[[], None] | None,
) -> None:
    stop_widget_animations(widget, restore=True)
    if end_opacity is not None:
        clamped = _clamp_opacity(end_opacity)
        existing = widget.graphicsEffect()
        if existing is None or isinstance(existing, QGraphicsOpacityEffect):
            if clamped >= 0.999 and remove_effect_on_finish:
                if isinstance(existing, QGraphicsOpacityEffect):
                    widget.setGraphicsEffect(None)
            else:
                _attach_or_reuse_opacity_effect(widget, clamped)
    if on_finished is not None:
        on_finished()


def _register_and_start(
    widget: QWidget,
    group: QAbstractAnimation,
    *,
    effect: QGraphicsOpacityEffect | None,
    rest_pos: QPoint | None,
    end_opacity: float,
    remove_effect_on_finish: bool,
    on_finished: Callable[[], None] | None,
) -> QAbstractAnimation:
    widget_id = id(widget)

    def _on_destroyed(*_args: object) -> None:
        _on_widget_destroyed(widget_id)

    def _on_finished() -> None:
        _on_group_finished(widget_id, group)

    record = _ActiveMotion(
        widget_id=widget_id,
        widget_ref=weakref.ref(widget),
        group=group,
        effect=effect,
        rest_pos=rest_pos,
        end_opacity=end_opacity,
        remove_effect_on_finish=remove_effect_on_finish,
        on_finished=on_finished,
        destroyed_slot=_on_destroyed,
        finished_slot=_on_finished,
    )
    _ACTIVE_MOTIONS[widget_id] = record
    group.finished.connect(_on_finished)
    widget.destroyed.connect(_on_destroyed)
    group.start()
    return group


def _start_widget_motion(
    widget: QWidget | None,
    *,
    use_opacity: bool,
    start_opacity: float = 0.0,
    end_opacity: float = 1.0,
    start_offset: QPoint | tuple[int, int] = (0, 0),
    duration_ms: int = DURATION_FOLDER_NAV_MS,
    easing: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
    remove_effect_on_finish: bool = True,
    reduced_motion: bool | None = None,
    on_finished: Callable[[], None] | None = None,
) -> QParallelAnimationGroup | None:
    if widget is None or not _is_gui_thread_for(widget):
        return None

    clamped_start = _clamp_opacity(start_opacity)
    clamped_end = _clamp_opacity(end_opacity)
    resolved_duration = effective_duration(duration_ms, reduced_motion=reduced_motion)
    offset_pt = _coerce_offset(start_offset)
    use_slide = offset_pt != QPoint(0, 0)

    if resolved_duration <= 0 or (not use_opacity and not use_slide):
        _prepare_immediate_completion(
            widget,
            end_opacity=clamped_end if use_opacity else None,
            remove_effect_on_finish=remove_effect_on_finish,
            on_finished=on_finished,
        )
        return None

    stop_widget_animations(widget, restore=True)

    group = QParallelAnimationGroup(widget)
    effect: QGraphicsOpacityEffect | None = None
    rest_pos: QPoint | None = None

    if use_opacity:
        effect = _attach_or_reuse_opacity_effect(widget, clamped_start)
        if effect is not None:
            opacity_anim = QPropertyAnimation(effect, b"opacity", group)
            opacity_anim.setDuration(resolved_duration)
            opacity_anim.setStartValue(clamped_start)
            opacity_anim.setEndValue(clamped_end)
            opacity_anim.setEasingCurve(easing)
            group.addAnimation(opacity_anim)

    if use_slide:
        rest_pos = QPoint(widget.pos())
        start_pos = rest_pos + offset_pt
        widget.move(start_pos)
        pos_anim = QPropertyAnimation(widget, b"pos", group)
        pos_anim.setDuration(resolved_duration)
        pos_anim.setStartValue(start_pos)
        pos_anim.setEndValue(rest_pos)
        pos_anim.setEasingCurve(easing)
        group.addAnimation(pos_anim)

    if group.animationCount() == 0:
        group.deleteLater()
        if on_finished is not None:
            on_finished()
        return None

    _register_and_start(
        widget,
        group,
        effect=effect,
        rest_pos=rest_pos,
        end_opacity=clamped_end,
        remove_effect_on_finish=remove_effect_on_finish,
        on_finished=on_finished,
    )
    return group


def animate_opacity(
    widget: QWidget | None,
    *,
    start_opacity: float = 0.0,
    end_opacity: float = 1.0,
    duration_ms: int = DURATION_DETAILS_MS,
    easing: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
    remove_effect_on_finish: bool = True,
    reduced_motion: bool | None = None,
    on_finished: Callable[[], None] | None = None,
) -> QParallelAnimationGroup | None:
    """Animate `widget` opacity safely, replacing any prior active animation."""
    return _start_widget_motion(
        widget,
        use_opacity=True,
        start_opacity=start_opacity,
        end_opacity=end_opacity,
        start_offset=(0, 0),
        duration_ms=duration_ms,
        easing=easing,
        remove_effect_on_finish=remove_effect_on_finish,
        reduced_motion=reduced_motion,
        on_finished=on_finished,
    )


def animate_slide(
    widget: QWidget | None,
    *,
    start_offset: QPoint | tuple[int, int] = (12, 0),
    duration_ms: int = DURATION_FOLDER_NAV_MS,
    easing: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
    reduced_motion: bool | None = None,
    on_finished: Callable[[], None] | None = None,
) -> QParallelAnimationGroup | None:
    """Animate `widget` from `rest_pos + start_offset` cleanly back to `rest_pos`."""
    return _start_widget_motion(
        widget,
        use_opacity=False,
        start_offset=start_offset,
        duration_ms=duration_ms,
        easing=easing,
        remove_effect_on_finish=True,
        reduced_motion=reduced_motion,
        on_finished=on_finished,
    )


def animate_fade_slide(
    widget: QWidget | None,
    *,
    start_opacity: float = 0.0,
    end_opacity: float = 1.0,
    start_offset: QPoint | tuple[int, int] = (12, 0),
    duration_ms: int = DURATION_FOLDER_NAV_MS,
    easing: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
    remove_effect_on_finish: bool = True,
    reduced_motion: bool | None = None,
    on_finished: Callable[[], None] | None = None,
) -> QParallelAnimationGroup | None:
    """Run a parallel opacity + small positional slide animation on `widget`."""
    return _start_widget_motion(
        widget,
        use_opacity=True,
        start_opacity=start_opacity,
        end_opacity=end_opacity,
        start_offset=start_offset,
        duration_ms=duration_ms,
        easing=easing,
        remove_effect_on_finish=remove_effect_on_finish,
        reduced_motion=reduced_motion,
        on_finished=on_finished,
    )


def animate_selection_pulse(
    widget: QWidget | None,
    *,
    dip_opacity: float = 0.84,
    duration_ms: int = DURATION_SELECTION_MS,
    easing: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
    remove_effect_on_finish: bool = True,
    reduced_motion: bool | None = None,
    on_finished: Callable[[], None] | None = None,
) -> QSequentialAnimationGroup | None:
    """Run a subtle sequential opacity pulse (`1.0 -> dip -> 1.0`) for selection feedback."""
    if widget is None or not _is_gui_thread_for(widget):
        return None

    resolved_duration = effective_duration(duration_ms, reduced_motion=reduced_motion)
    clamped_dip = _clamp_opacity(dip_opacity)
    if resolved_duration <= 0 or clamped_dip >= 0.999:
        _prepare_immediate_completion(
            widget,
            end_opacity=1.0,
            remove_effect_on_finish=remove_effect_on_finish,
            on_finished=on_finished,
        )
        return None

    stop_widget_animations(widget, restore=True)
    effect = _attach_or_reuse_opacity_effect(widget, 1.0)
    if effect is None:
        if on_finished is not None:
            on_finished()
        return None

    half_ms = max(16, resolved_duration // 2)
    second_ms = max(16, resolved_duration - half_ms)

    group = QSequentialAnimationGroup(widget)

    fade_down = QPropertyAnimation(effect, b"opacity", group)
    fade_down.setDuration(half_ms)
    fade_down.setStartValue(1.0)
    fade_down.setEndValue(clamped_dip)
    fade_down.setEasingCurve(easing)

    fade_up = QPropertyAnimation(effect, b"opacity", group)
    fade_up.setDuration(second_ms)
    fade_up.setStartValue(clamped_dip)
    fade_up.setEndValue(1.0)
    fade_up.setEasingCurve(easing)

    group.addAnimation(fade_down)
    group.addAnimation(fade_up)

    _register_and_start(
        widget,
        group,
        effect=effect,
        rest_pos=None,
        end_opacity=1.0,
        remove_effect_on_finish=remove_effect_on_finish,
        on_finished=on_finished,
    )
    return group
