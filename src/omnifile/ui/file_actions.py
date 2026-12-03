"""UI action orchestration for file opening, folder creation, copy/cut/paste, rename, and deletion."""

from __future__ import annotations

import os
import stat
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QEventLoop, QObject, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import QProgressDialog, QWidget

from omnifile.core import file_ops
from omnifile.core.formatting import format_size
from omnifile.core.models import FileEntry, OperationResult
from omnifile.storage.database import DatabaseError, DatabaseManager
from omnifile.ui import dialogs

_LARGE_FILE_THRESHOLD_BYTES = 10 * 1024 * 1024


def _norm_path(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


@dataclass(slots=True)
class ClipboardState:
    """Application-internal clipboard state for copy and cut operations."""

    mode: Literal["copy", "cut"] | None = None
    paths: list[Path] = field(default_factory=list)
    source_dir: Path | None = None

    @property
    def has_items(self) -> bool:
        """Return True when at least one valid item is staged for paste."""
        return self.mode in {"copy", "cut"} and bool(self.paths)

    def clear(self) -> None:
        """Reset clipboard state."""
        self.mode = None
        self.paths.clear()
        self.source_dir = None


@dataclass(slots=True)
class _PlannedTransfer:
    """Validated transfer item ready for copy or move execution."""

    source: Path
    overwrite: bool = False


class _PasteWorker(QObject):
    """Worker object running multi-item or directory transfers in a background QThread."""

    progress = Signal(int, int, str)
    finished = Signal(list, bool)

    def __init__(
        self,
        mode: Literal["copy", "cut"],
        plan: list[_PlannedTransfer],
        destination_dir: Path,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self._mode = mode
        self._plan = plan
        self._destination_dir = destination_dir
        self._cancel_event = cancel_event

    def run(self) -> None:
        results: list[OperationResult] = []
        total = len(self._plan)
        cancelled = False

        try:
            for index, item in enumerate(self._plan, start=1):
                if self._cancel_event.is_set():
                    cancelled = True
                    break
                self.progress.emit(index - 1, total, item.source.name)
                try:
                    if self._mode == "copy":
                        res = file_ops.copy_item(
                            item.source,
                            self._destination_dir,
                            overwrite=item.overwrite,
                        )
                    else:
                        res = file_ops.move_item(
                            item.source,
                            self._destination_dir,
                            overwrite=item.overwrite,
                        )
                except Exception as exc:  # noqa: BLE001 - guarantee structured error & finished emit
                    res = OperationResult(
                        success=False,
                        message=f"Unexpected error processing '{item.source.name}': {exc}",
                        source=item.source,
                        destination=self._destination_dir / item.source.name,
                        error_code="unexpected_error",
                    )
                results.append(res)
                self.progress.emit(index, total, item.source.name)
        except Exception as exc:  # noqa: BLE001 - protect completion signal invariant
            results.append(
                OperationResult(
                    success=False,
                    message=f"Unexpected worker failure: {exc}",
                    error_code="unexpected_error",
                )
            )
        finally:
            self.finished.emit(results, cancelled)


class FileActionController(QObject):
    """Coordinates user-triggered file operations with confirmation dialogs and backend safety."""

    refresh_requested = Signal(object, list)
    cut_paths_changed = Signal(list)
    clipboard_changed = Signal()
    recent_files_changed = Signal()
    status_message = Signal(str, int)
    notice_message = Signal(str)

    def __init__(
        self,
        parent_widget: QWidget,
        *,
        db: DatabaseManager | None = None,
        open_file_fn: Callable[[str], None] | None = None,
        prompt_new_folder_fn: Callable[[QWidget | None, Path], str | None] = dialogs.prompt_new_folder,
        prompt_rename_fn: Callable[[QWidget | None, FileEntry], str | None] = dialogs.prompt_rename,
        confirm_delete_fn: Callable[[QWidget | None, list[FileEntry]], bool] = dialogs.confirm_delete,
        confirm_overwrite_fn: Callable[..., str] = dialogs.confirm_overwrite,
        show_error_fn: Callable[[QWidget | None, str, str], None] = dialogs.show_operation_error,
        show_summary_fn: Callable[[QWidget | None, str, str, list[str]], None] = dialogs.show_batch_summary,
        use_worker_for_large_ops: bool = True,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._db = db
        self._open_file_fn = open_file_fn or getattr(os, "startfile", None)
        self._prompt_new_folder = prompt_new_folder_fn
        self._prompt_rename = prompt_rename_fn
        self._confirm_delete = confirm_delete_fn
        self._confirm_overwrite = confirm_overwrite_fn
        self._show_error = show_error_fn
        self._show_summary = show_summary_fn
        self._use_worker_for_large_ops = use_worker_for_large_ops

        self._clipboard = ClipboardState()
        self._active_thread: QThread | None = None
        self._active_worker: _PasteWorker | None = None
        self._active_progress: QProgressDialog | None = None
        self._active_cancel_event: threading.Event | None = None
        self._active_verb: str = "Copying"
        self._pending_mode: Literal["copy", "cut"] | None = None
        self._pending_destination: Path | None = None
        self._pending_precheck_errors: list[str] = []
        self._progress_cancel_connected: bool = False
        self._shutting_down = False

    @property
    def clipboard(self) -> ClipboardState:
        """Return the current internal clipboard state."""
        return self._clipboard

    def is_paste_busy(self) -> bool:
        """Return True while a background transfer is running."""
        return self._active_thread is not None

    def mark_shutting_down(self) -> None:
        """Prevent new background transfers from starting during application shutdown."""
        self._shutting_down = True

    def _disconnect_progress_cancel(self, progress: QProgressDialog | None = None) -> None:
        target = progress if progress is not None else self._active_progress
        if target is None or not self._progress_cancel_connected:
            self._progress_cancel_connected = False
            return
        self._progress_cancel_connected = False
        try:
            target.canceled.disconnect(self._on_progress_canceled)
        except (RuntimeError, TypeError):
            pass

    def cancel_and_wait(self, *, timeout_ms: int = 5000) -> bool:
        """Request cancellation of any active worker and wait without calling QThread.terminate().

        Returns True if no transfer remains active; False if the thread is still running.
        """
        self._shutting_down = True
        if not self.is_paste_busy():
            return True

        if self._active_cancel_event is not None:
            self._active_cancel_event.set()

        if self._active_progress is not None:
            self._disconnect_progress_cancel(self._active_progress)
            self._active_progress.setLabelText("Cancelling transfer before closing...")

        if self._active_thread is None:
            return True

        loop = QEventLoop(self)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)

        worker = self._active_worker
        if worker is not None:
            worker.finished.connect(loop.quit, Qt.ConnectionType.QueuedConnection)

        timer.start(max(10, timeout_ms))
        while self.is_paste_busy() and timer.isActive():
            loop.exec()
            if not self.is_paste_busy():
                break

        if self.is_paste_busy():
            # Keep UI responsive for future close attempts once the current item finishes
            self._shutting_down = False
            return False
        return True

    def open_entry(self, entry: FileEntry, *, navigate_cb: Callable[[Path], bool]) -> bool:
        """Navigate into folders or open files with their default Windows application."""
        if entry.is_dir:
            return navigate_cb(entry.path)

        try:
            lst = os.lstat(entry.path)
            if stat.S_ISLNK(lst.st_mode):
                os.stat(entry.path)
        except FileNotFoundError:
            msg = f"Cannot open '{entry.name}': File no longer exists."
            self.status_message.emit(msg, 5000)
            self.notice_message.emit(msg)
            self._show_error(self._parent, "Open File", msg)
            return False
        except PermissionError:
            msg = f"Cannot open '{entry.name}': Permission denied."
            self.status_message.emit(msg, 5000)
            self._show_error(self._parent, "Open File", msg)
            return False
        except OSError as exc:
            msg = f"Cannot open '{entry.name}': {exc}"
            self.status_message.emit(msg, 5000)
            self._show_error(self._parent, "Open File", msg)
            return False

        if self._open_file_fn is None:
            msg = "Opening files with default applications is not supported on this platform."
            self.status_message.emit(msg, 5000)
            self._show_error(self._parent, "Open File", msg)
            return False

        try:
            self._open_file_fn(str(entry.path))
        except FileNotFoundError:
            msg = f"Cannot open '{entry.name}': File no longer exists."
            self.status_message.emit(msg, 5000)
            self._show_error(self._parent, "Open File", msg)
            return False
        except PermissionError:
            msg = f"Cannot open '{entry.name}': Permission denied."
            self.status_message.emit(msg, 5000)
            self._show_error(self._parent, "Open File", msg)
            return False
        except OSError as exc:
            msg = f"Cannot open '{entry.name}': {exc}"
            self.status_message.emit(msg, 5000)
            self._show_error(self._parent, "Open File", msg)
            return False

        if self._db is not None:
            try:
                self._db.add_recent_file(entry.path, is_dir=False)
                self.recent_files_changed.emit()
            except DatabaseError:
                pass

        size_text = format_size(entry.size_bytes, is_dir=False)
        self.status_message.emit(f"Opened '{entry.name}' ({size_text})", 4000)
        return True

    def create_new_folder(self, current_dir: Path | None) -> OperationResult | None:
        """Prompt for a folder name and create it inside `current_dir`."""
        if current_dir is None:
            return None

        name = self._prompt_new_folder(self._parent, current_dir)
        if name is None:
            return None

        result = file_ops.create_folder(current_dir, name)
        if result.success and result.destination is not None:
            self.status_message.emit(result.message, 4000)
            self.refresh_requested.emit(current_dir, [result.destination])
        else:
            self.status_message.emit(result.message, 5000)
            self._show_error(self._parent, "New Folder", result.message)
        return result

    def copy_items(self, entries: list[FileEntry], current_dir: Path | None) -> None:
        """Stage selected entries for copying and clear any active cut state."""
        if not entries:
            return
        self._clipboard.mode = "copy"
        self._clipboard.paths = [entry.path for entry in entries]
        self._clipboard.source_dir = current_dir
        self.cut_paths_changed.emit([])
        self.clipboard_changed.emit()

        label = entries[0].name if len(entries) == 1 else f"{len(entries)} items"
        self.status_message.emit(f"Copied {label} to clipboard", 3000)

    def cut_items(self, entries: list[FileEntry], current_dir: Path | None) -> None:
        """Stage selected entries for moving and mark them visually as cut."""
        if not entries:
            return
        protected = [entry.name for entry in entries if file_ops.is_protected_path(entry.path)]
        if protected:
            msg = f"Cannot cut protected path(s): {', '.join(protected)}"
            self.status_message.emit(msg, 5000)
            self._show_error(self._parent, "Cut Item", msg)
            return

        self._clipboard.mode = "cut"
        self._clipboard.paths = [entry.path for entry in entries]
        self._clipboard.source_dir = current_dir
        self.cut_paths_changed.emit(list(self._clipboard.paths))
        self.clipboard_changed.emit()

        label = entries[0].name if len(entries) == 1 else f"{len(entries)} items"
        self.status_message.emit(f"Cut {label} — navigate to destination and Paste", 4000)

    def paste_into(self, destination_dir: Path | None) -> bool:
        """Paste copied or cut items into `destination_dir` with conflict checks."""
        if (
            destination_dir is None
            or not self._clipboard.has_items
            or self.is_paste_busy()
            or self._shutting_down
        ):
            return False

        mode = self._clipboard.mode
        assert mode in {"copy", "cut"}

        plan, precheck_errors, aborted = self._build_paste_plan(mode, destination_dir)
        if aborted:
            self.status_message.emit("Paste cancelled.", 3000)
            return False

        if not plan:
            if precheck_errors:
                self._show_summary(
                    self._parent,
                    "Paste Failed",
                    "No items could be pasted.",
                    precheck_errors,
                )
                self.status_message.emit(precheck_errors[0], 5000)
            return False

        if self._should_use_worker(plan):
            self._run_paste_in_worker(mode, plan, destination_dir, precheck_errors)
            return True

        results: list[OperationResult] = []
        for item in plan:
            if mode == "copy":
                results.append(
                    file_ops.copy_item(item.source, destination_dir, overwrite=item.overwrite)
                )
            else:
                results.append(
                    file_ops.move_item(item.source, destination_dir, overwrite=item.overwrite)
                )

        self._finalize_paste_results(
            mode,
            destination_dir,
            results,
            precheck_errors,
            cancelled=False,
        )
        return any(res.success for res in results)

    def _build_paste_plan(
        self,
        mode: Literal["copy", "cut"],
        destination_dir: Path,
    ) -> tuple[list[_PlannedTransfer], list[str], bool]:
        plan: list[_PlannedTransfer] = []
        errors: list[str] = []
        overwrite_all = False
        multi = len(self._clipboard.paths) > 1
        dst_drive = os.path.splitdrive(str(destination_dir))[0].casefold()

        for src_path in self._clipboard.paths:
            if not src_path.exists() and not src_path.is_symlink():
                errors.append(f"'{src_path.name}': Source item no longer exists.")
                continue

            if mode == "cut" and file_ops.is_protected_path(src_path):
                errors.append(f"'{src_path.name}': Protected folders cannot be moved.")
                continue

            if src_path.is_dir() and file_ops._is_same_or_descendant(src_path, destination_dir):  # noqa: SLF001
                errors.append(
                    f"'{src_path.name}': Cannot {mode} a folder into itself or a subfolder."
                )
                continue

            target = destination_dir / src_path.name
            target_exists = target.exists() or target.is_symlink()

            if target_exists:
                if file_ops._is_same_target(src_path, target):  # noqa: SLF001
                    errors.append(
                        f"'{src_path.name}': Source and destination are in the same folder."
                    )
                    continue

                if src_path.is_dir() or target.is_dir():
                    if src_path.is_dir() and target.is_dir():
                        errors.append(
                            f"'{src_path.name}': Destination folder '{target.name}' already exists; "
                            "merging or overwriting existing folders is not permitted."
                        )
                    else:
                        errors.append(
                            f"'{src_path.name}': Cannot overwrite between a file and a folder."
                        )
                    continue

                if mode == "cut":
                    src_drive = os.path.splitdrive(str(src_path))[0].casefold()
                    if src_drive and dst_drive and src_drive != dst_drive:
                        errors.append(
                            f"'{src_path.name}': Cross-drive overwrite is refused to protect existing data."
                        )
                        continue

                if overwrite_all:
                    plan.append(_PlannedTransfer(source=src_path, overwrite=True))
                    continue

                choice = self._confirm_overwrite(
                    self._parent,
                    src_path,
                    target,
                    allow_apply_all=multi,
                )
                if choice == "overwrite":
                    plan.append(_PlannedTransfer(source=src_path, overwrite=True))
                elif choice == "overwrite_all":
                    overwrite_all = True
                    plan.append(_PlannedTransfer(source=src_path, overwrite=True))
                elif choice == "skip":
                    continue
                else:
                    return [], errors, True
            else:
                plan.append(_PlannedTransfer(source=src_path, overwrite=False))

        return plan, errors, False

    def _should_use_worker(self, plan: list[_PlannedTransfer]) -> bool:
        if not self._use_worker_for_large_ops:
            return False
        if len(plan) > 1:
            return True
        only = plan[0].source
        try:
            if only.is_dir():
                return True
            return only.stat().st_size >= _LARGE_FILE_THRESHOLD_BYTES
        except OSError:
            return False

    def _run_paste_in_worker(
        self,
        mode: Literal["copy", "cut"],
        plan: list[_PlannedTransfer],
        destination_dir: Path,
        precheck_errors: list[str],
    ) -> None:
        cancel_event = threading.Event()
        verb = "Copying" if mode == "copy" else "Moving"
        progress = QProgressDialog(f"{verb} items...", "Cancel", 0, len(plan), self._parent)
        progress.setWindowTitle(f"{verb} Files")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(200)
        progress.canceled.connect(self._on_progress_canceled)
        self._progress_cancel_connected = True

        thread = QThread(self)
        worker = _PasteWorker(mode, plan, destination_dir, cancel_event)
        worker.moveToThread(thread)

        self._active_thread = thread
        self._active_worker = worker
        self._active_progress = progress
        self._active_cancel_event = cancel_event
        self._active_verb = verb
        self._pending_mode = mode
        self._pending_destination = destination_dir
        self._pending_precheck_errors = precheck_errors

        worker.progress.connect(self._on_worker_progress, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._on_worker_finished, Qt.ConnectionType.QueuedConnection)
        thread.started.connect(worker.run)
        thread.start()

    @Slot()
    def _on_progress_canceled(self) -> None:
        if self._active_cancel_event is not None:
            self._active_cancel_event.set()

    @Slot(int, int, str)
    def _on_worker_progress(self, done: int, total: int, name: str) -> None:
        progress = self._active_progress
        if progress is None:
            return
        progress.setMaximum(total)
        progress.setValue(done)
        progress.setLabelText(f"{self._active_verb} '{name}' ({done}/{total})...")

    @Slot(list, bool)
    def _on_worker_finished(self, results: list[OperationResult], cancelled: bool) -> None:
        progress = self._active_progress
        thread = self._active_thread
        worker = self._active_worker
        mode = self._pending_mode or "copy"
        destination_dir = self._pending_destination
        precheck_errors = list(self._pending_precheck_errors)

        try:
            if progress is not None:
                self._disconnect_progress_cancel(progress)
                progress.setValue(progress.maximum())
                progress.close()
                progress.deleteLater()
            if thread is not None:
                thread.quit()
                thread.wait(3000)
                if not thread.isRunning():
                    thread.deleteLater()
            if worker is not None:
                worker.deleteLater()
        finally:
            self._active_progress = None
            self._active_thread = None
            self._active_worker = None
            self._active_cancel_event = None
            self._pending_mode = None
            self._pending_destination = None
            self._pending_precheck_errors = []

        if destination_dir is not None and not self._shutting_down:
            self._finalize_paste_results(
                mode,
                destination_dir,
                results,
                precheck_errors,
                cancelled=cancelled,
            )
        elif mode == "cut":
            # Keep clipboard accurate even if shutting down
            moved_sources = {
                _norm_path(res.source)
                for res in results
                if res.success and res.source is not None
            }
            if moved_sources:
                remaining = [
                    p for p in self._clipboard.paths if _norm_path(p) not in moved_sources
                ]
                if remaining:
                    self._clipboard.paths = remaining
                else:
                    self._clipboard.clear()

    def _finalize_paste_results(
        self,
        mode: Literal["copy", "cut"],
        destination_dir: Path,
        results: list[OperationResult],
        precheck_errors: list[str],
        *,
        cancelled: bool,
    ) -> None:
        succeeded_dests = [
            res.destination for res in results if res.success and res.destination is not None
        ]
        moved_sources = {
            _norm_path(res.source)
            for res in results
            if mode == "cut" and res.success and res.source is not None
        }
        failures = list(precheck_errors)
        failures.extend(res.message for res in results if not res.success)

        if mode == "cut" and moved_sources:
            remaining = [
                p for p in self._clipboard.paths if _norm_path(p) not in moved_sources
            ]
            if remaining:
                self._clipboard.paths = remaining
                self.cut_paths_changed.emit(list(remaining))
            else:
                self._clipboard.clear()
                self.cut_paths_changed.emit([])
            self.clipboard_changed.emit()

        if succeeded_dests:
            self.refresh_requested.emit(destination_dir, succeeded_dests)

        verb = "Copied" if mode == "copy" else "Moved"
        if failures:
            summary = (
                f"{verb} {len(succeeded_dests)} item(s), "
                f"with {len(failures)} issue(s)."
            )
            if cancelled:
                summary = f"Operation cancelled. {summary}"
            self.status_message.emit(summary, 6000)
            self._show_summary(
                self._parent,
                "Paste Completed with Issues" if succeeded_dests else "Paste Failed",
                summary,
                failures,
            )
            return

        if cancelled:
            msg = f"Cancelled after {verb.lower()} {len(succeeded_dests)} item(s)."
            self.status_message.emit(msg, 4000)
            return

        if succeeded_dests:
            msg = (
                f"{verb} '{succeeded_dests[0].name}'."
                if len(succeeded_dests) == 1
                else f"{verb} {len(succeeded_dests)} items."
            )
            self.status_message.emit(msg, 4000)

    def rename_entry(self, entry: FileEntry) -> OperationResult | None:
        """Prompt for a new name and rename `entry` safely."""
        if file_ops.is_protected_path(entry.path):
            msg = "Cannot rename a protected system or root folder."
            self.status_message.emit(msg, 5000)
            self._show_error(self._parent, "Rename", msg)
            return None

        new_name = self._prompt_rename(self._parent, entry)
        if new_name is None or new_name == entry.name:
            return None

        result = file_ops.rename_item(entry.path, new_name, overwrite=False)
        if result.success and result.destination is not None:
            if self._clipboard.mode == "cut":
                old_norm = _norm_path(entry.path)
                self._clipboard.paths = [
                    result.destination if _norm_path(p) == old_norm else p
                    for p in self._clipboard.paths
                ]
                self.cut_paths_changed.emit(list(self._clipboard.paths))
            self.status_message.emit(result.message, 4000)
            self.refresh_requested.emit(entry.path.parent, [result.destination])
        else:
            self.status_message.emit(result.message, 5000)
            self._show_error(self._parent, "Rename", result.message)
        return result

    def delete_entries(self, entries: list[FileEntry]) -> OperationResult | None:
        """Confirm with the user and move selected entries to the Windows Recycle Bin."""
        if not entries:
            return None

        protected = [entry.name for entry in entries if file_ops.is_protected_path(entry.path)]
        if protected:
            msg = f"Cannot delete protected path(s): {', '.join(protected)}"
            self.status_message.emit(msg, 5000)
            self._show_error(self._parent, "Delete", msg)
            return None

        if not self._confirm_delete(self._parent, entries):
            self.status_message.emit("Deletion cancelled.", 3000)
            return None

        result = file_ops.delete_to_recycle_bin(
            [entry.path for entry in entries],
            confirmed=True,
        )

        if self._clipboard.has_items:
            deleted_norms = {_norm_path(p) for p in result.succeeded_items}
            if result.success and not deleted_norms:
                deleted_norms = {_norm_path(entry.path) for entry in entries}
            if deleted_norms:
                self._clipboard.paths = [
                    p for p in self._clipboard.paths if _norm_path(p) not in deleted_norms
                ]
                if not self._clipboard.paths:
                    self._clipboard.clear()
                self.cut_paths_changed.emit(
                    list(self._clipboard.paths) if self._clipboard.mode == "cut" else []
                )
                self.clipboard_changed.emit()

        if result.success:
            self.status_message.emit(result.message, 4000)
            self.refresh_requested.emit(entries[0].path.parent, [])
            return result

        if result.error_code == "partial_failure":
            self.refresh_requested.emit(entries[0].path.parent, [])
            failures = [f"{path.name}: {reason}" for path, reason in result.failed_items]
            self.status_message.emit(result.message, 6000)
            self._show_summary(
                self._parent,
                "Partial Recycle Bin Failure",
                result.message,
                failures,
            )
            return result

        self.status_message.emit(result.message, 5000)
        self._show_error(self._parent, "Delete Failed", result.message)
        return result
