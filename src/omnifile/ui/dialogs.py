"""Confirmation, input, and error dialogs for OmniFile Manager file operations."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from omnifile.core.file_ops import validate_entry_name
from omnifile.core.models import FileEntry


class _NameInputDialog(QDialog):
    """Modal name-entry dialog with live Windows filename and collision validation."""

    def __init__(
        self,
        parent: QWidget | None,
        *,
        title: str,
        prompt: str,
        initial_text: str = "",
        existing_names: set[str] | None = None,
        current_name: str | None = None,
        select_stem_only: bool = False,
        extension: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(380)

        self._existing_names = {os.path.normcase(n) for n in (existing_names or set())}
        self._current_name = current_name

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        prompt_label = QLabel(prompt, self)
        prompt_label.setWordWrap(True)

        self._input = QLineEdit(initial_text, self)
        self._input.setObjectName("DialogNameInput")

        self._error_label = QLabel("", self)
        self._error_label.setObjectName("DialogValidationError")
        self._error_label.setStyleSheet("color: #dc2626;")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self._buttons.accepted.connect(self._on_accept)
        self._buttons.rejected.connect(self.reject)

        layout.addWidget(prompt_label)
        layout.addWidget(self._input)
        layout.addWidget(self._error_label)
        layout.addWidget(self._buttons)

        self._input.textChanged.connect(self._validate_live)
        self._validate_live(initial_text)

        if select_stem_only and extension and initial_text.endswith(extension):
            stem_len = len(initial_text) - len(extension)
            if stem_len > 0:
                self._input.setSelection(0, stem_len)
            else:
                self._input.selectAll()
        else:
            self._input.selectAll()
        self._input.setFocus()

    def entered_name(self) -> str:
        """Return the validated name entered by the user."""
        return self._input.text()

    def _validate_live(self, text: str) -> bool:
        validation = validate_entry_name(text)
        ok_button = self._buttons.button(QDialogButtonBox.StandardButton.Ok)

        if validation is not None:
            self._error_label.setText(validation.message)
            self._error_label.setVisible(True)
            if ok_button is not None:
                ok_button.setEnabled(False)
            return False

        is_same_case_only = (
            self._current_name is not None
            and os.path.normcase(text) == os.path.normcase(self._current_name)
        )
        if not is_same_case_only and os.path.normcase(text) in self._existing_names:
            self._error_label.setText(f"An item named '{text}' already exists here.")
            self._error_label.setVisible(True)
            if ok_button is not None:
                ok_button.setEnabled(False)
            return False

        self._error_label.clear()
        self._error_label.setVisible(False)
        if ok_button is not None:
            ok_button.setEnabled(True)
        return True

    def _on_accept(self) -> None:
        if self._validate_live(self._input.text()):
            self.accept()


def _existing_child_names(directory: Path) -> set[str]:
    """Safely read existing immediate child names for dialog collision checks."""
    try:
        with os.scandir(directory) as scanner:
            return {item.name for item in scanner}
    except OSError:
        return set()


def prompt_new_folder(parent: QWidget | None, current_dir: Path) -> str | None:
    """Prompt the user for a new folder name inside `current_dir`."""
    dialog = _NameInputDialog(
        parent,
        title="New Folder",
        prompt=f"Create a new folder inside '{current_dir.name or current_dir}':",
        initial_text="New Folder",
        existing_names=_existing_child_names(current_dir),
    )
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.entered_name()
    return None


def prompt_rename(parent: QWidget | None, entry: FileEntry) -> str | None:
    """Prompt the user to rename `entry`, preserving the file extension selection by default."""
    dialog = _NameInputDialog(
        parent,
        title="Rename",
        prompt=f"Enter a new name for '{entry.name}':",
        initial_text=entry.name,
        existing_names=_existing_child_names(entry.path.parent),
        current_name=entry.name,
        select_stem_only=not entry.is_dir and bool(entry.extension),
        extension=entry.extension,
    )
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.entered_name()
    return None


def confirm_delete(parent: QWidget | None, entries: list[FileEntry]) -> bool:
    """Ask explicit confirmation before moving items to the Windows Recycle Bin."""
    if not entries:
        return False

    box = QMessageBox(parent)
    box.setWindowTitle("Move to Recycle Bin")
    box.setIcon(QMessageBox.Icon.Warning)

    if len(entries) == 1:
        box.setText(f"Move '{entries[0].name}' to the Windows Recycle Bin?")
    else:
        preview_lines = [f"• {entry.name}" for entry in entries[:8]]
        if len(entries) > 8:
            preview_lines.append(f"... and {len(entries) - 8} more")
        box.setText(
            f"Move {len(entries)} selected items to the Windows Recycle Bin?\n\n"
            + "\n".join(preview_lines)
        )

    box.setInformativeText(
        "Items will be moved to the Windows Recycle Bin, not permanently deleted."
    )
    move_btn = box.addButton("Move to Recycle Bin", QMessageBox.ButtonRole.AcceptRole)
    cancel_btn = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel_btn)
    box.exec()
    return box.clickedButton() is move_btn


def confirm_overwrite(
    parent: QWidget | None,
    source: Path,
    target: Path,
    *,
    allow_apply_all: bool = False,
) -> str:
    """Ask how to resolve a destination name collision ('overwrite', 'overwrite_all', 'skip', 'cancel')."""
    box = QMessageBox(parent)
    box.setWindowTitle("Destination Conflict")
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(f"'{target.name}' already exists in '{target.parent}'.")
    box.setInformativeText(
        f"Source: {source}\nDestination: {target}\n\n"
        "Do you want to overwrite the existing destination item?"
    )

    overwrite_btn = box.addButton("Overwrite", QMessageBox.ButtonRole.AcceptRole)
    overwrite_all_btn = None
    if allow_apply_all:
        overwrite_all_btn = box.addButton(
            "Overwrite All", QMessageBox.ButtonRole.AcceptRole
        )
    skip_btn = box.addButton("Skip", QMessageBox.ButtonRole.RejectRole)
    cancel_btn = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(skip_btn)
    box.exec()

    clicked = box.clickedButton()
    if clicked is overwrite_btn:
        return "overwrite"
    if overwrite_all_btn is not None and clicked is overwrite_all_btn:
        return "overwrite_all"
    if clicked is skip_btn:
        return "skip"
    if clicked is cancel_btn:
        return "cancel"
    return "cancel"


def show_operation_error(parent: QWidget | None, title: str, message: str) -> None:
    """Display an informative error dialog for failed file operations."""
    QMessageBox.warning(parent, title, message)


def show_batch_summary(
    parent: QWidget | None,
    title: str,
    summary: str,
    failures: list[str],
) -> None:
    """Display partial-failure or batch-error details clearly."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText(summary)
    if failures:
        detail_lines = failures[:10]
        if len(failures) > 10:
            detail_lines.append(f"... and {len(failures) - 10} more error(s)")
        box.setInformativeText("\n".join(detail_lines))
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()


def confirm_cancel_transfer_on_close(parent: QWidget | None) -> bool:
    """Ask the user whether to cancel an active background transfer before closing."""
    box = QMessageBox(parent)
    box.setWindowTitle("File Transfer in Progress")
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText("A file copy or move operation is currently running.")
    box.setInformativeText(
        "Do you want to cancel remaining items and wait for the current item to finish before closing?"
    )
    cancel_close_btn = box.addButton(
        "Cancel Transfer and Close", QMessageBox.ButtonRole.AcceptRole
    )
    keep_btn = box.addButton("Keep Running", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(keep_btn)
    box.exec()
    return box.clickedButton() is cancel_close_btn
