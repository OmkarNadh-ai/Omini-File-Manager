# OmniFile Manager

A modern, safety-first Windows desktop file manager built with Python, PySide6 (Qt), `pathlib`/`shutil`, `Send2Trash`, SQLite, and PyInstaller.

> **Project Status:** Stage 1 (Environment & Project Scaffold complete).

## Features (Planned)

- Modern 3-pane interface with **Home, Desktop, Documents, Downloads, Pictures**, and available **Drives**
- Folder navigation with **Back / Forward / Up** and clickable **Breadcrumbs**
- **List** and **Grid** views displaying Name, Type, Size, and Modified Date
- Live **Search** bar and **Details** inspector panel
- **Light** and **Dark** themes persisted in SQLite along with preferences and recent files
- Safety-first file operations: confirmation dialogs for destructive actions, Windows **Recycle Bin** deletion via `Send2Trash`, no full-computer startup scans, and graceful permission-error handling

## Requirements

- Windows 10 / 11 (64-bit)
- Python 3.14+

## Setup (Development)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
```

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```
