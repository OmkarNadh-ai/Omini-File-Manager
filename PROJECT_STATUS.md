# OmniFile Manager — Project Status

**Application:** OmniFile Manager  
**Version:** `0.1.0`  
**Publisher:** Omkar Nath  
**Target Platform:** Windows 10 / 11 (64-bit)  
**Last Updated:** 2026-12-04  

---

## 1. Current Project Status

OmniFile Manager has completed **Stages 1–9** of application development and now has both:
- A built **64-bit Windows `onedir` portable bundle** at `dist\OmniFileManager\OmniFileManager.exe` (`174` files, `121,820,112` bytes / ~116.18 MiB)
- A compiled **64-bit Windows setup installer** at `installer_output\OmniFileManager-Setup-0.1.0.exe` (`35,596,163` bytes / ~33.95 MiB)

Stage 1–9 code is committed and pushed to `origin/master`. The portable build, manual application smoke test, and Windows installer compilation/install/launch test are complete; `.gitignore`, the packaging scripts, and this status document remain uncommitted in the working tree awaiting review.

---

## 2. Completed Development Stages (1–9)

Based on repository commit history (`master`):

| Stage | Commit | Scope |
| :--- | :--- | :--- |
| **Stage 1** | `6fb81ea` | Initial environment, `src/` package layout, `pyproject.toml`, config & `_MEIPASS` resource path support, `.gitignore`, initial tests |
| **Stage 2** | `d2fda30` | Core filesystem models, safe path/file operations, drive & Windows known-location discovery, formatting helpers, external SQLite persistence (`%LOCALAPPDATA%\OmniFileManager\omnifile.db`) |
| **Stage 3** | `8b96dc1` | Base PySide6 GUI: 3-pane `MainWindow`, `Sidebar`, clickable `Breadcrumbs`, Back/Forward/Up navigation, table file model & `List` view |
| **Stage 4** | `8a253e8` | `Grid` view, live `Search` (`search.py`), `DetailsPanel` metadata inspector |
| **Stage 5** | `89bbfea` | File actions & safety UI: confirmation dialogs, rename/new-folder/copy/move flows, Windows Recycle Bin deletion via `Send2Trash`, progress cancellation |
| **Stage 6** | `2b7ee7f` | File preview system (`core/preview.py`, `preview_widget.py`, `preview_worker.py`) for text, images (`QImageReader`), and PDF (`PySide6.QtPdf.QPdfDocument`), size/dimension safety limits, and SQLite recent files |
| **Stage 7** | `32e4d1c` | On-demand storage analysis (`core/storage_analysis.py`), interactive charts (`storage_charts.py`), `StorageView`, and cancellable `StorageScanLoader` (`storage_worker.py`) |
| **Stage 8** | `d4680fd` | **Dark Liquid Glass UI** (`theme.py`, Dark/Light theme persistence, programmatic vector/painted UI icons in `icons.py`, Windows DWM/backdrop fallback in `win_backdrop.py`) |
| **Stage 9** | `d4680fd` | **Smooth Motion System** (`animations.py` transitions & reduced-motion support) and **Critical Worker Lifecycle Correction** (`preview_worker.py` & `storage_worker.py`: keeping worker `QObject` affinity on the GUI thread and executing jobs on dedicated `QThread` subclasses to eliminate the PySide6 GIL / `QBasicMutex` ABBA deadlock) |

---

## 3. Technology Stack

- **Language / Runtime:** Python `3.14.10` (`requires-python = ">=3.14"`, 64-bit Windows)
- **GUI Framework:** PySide6 `6.12.1` (`QtCore`, `QtGui`, `QtWidgets`, `QtPdf`, plus `QtNetwork` linked by `Qt6Pdf.dll`)
- **Trash / Recycle Bin Integration:** `Send2Trash 2.2.0` (Windows `SHFileOperationW` legacy ctypes path when `pywin32` is absent)
- **Persistence:** Standard-library `sqlite3` stored externally at `%LOCALAPPDATA%\OmniFileManager\omnifile.db`
- **Packaging:** PyInstaller `6.22.3` (`onedir` build)
- **Installer:** Inno Setup `6.7.3` (`ISCC.exe`)
- **Testing:** `pytest 9.2.0` (`21` test modules under `tests/`)

---

## 4. Project Architecture

```text
Omini File Manager/
├── assets/
│   ├── icons/                 # Placeholder (.gitkeep; UI icons rendered programmatically)
│   └── themes/                # Placeholder (.gitkeep; theme tokens defined in theme.py)
├── packaging/
│   ├── OmniFileManager.spec   # 64-bit Windows PyInstaller onedir spec
│   └── OmniFileManager.iss    # Inno Setup 6 installer script
├── src/omnifile/
│   ├── __init__.py
│   ├── config.py              # App name/org/version + sys._MEIPASS resource resolution
│   ├── main.py                # GUI entry point (QApplication, DatabaseManager, ThemeManager, MainWindow)
│   ├── core/
│   │   ├── file_ops.py        # Safe directory listing, copy/move/rename/mkdir, Recycle Bin delete
│   │   ├── formatting.py      # Human-readable sizes & timestamps
│   │   ├── locations.py       # Standard Windows folders & drive discovery
│   │   ├── models.py          # Dataclasses for entries, preferences, search & storage results
│   │   ├── preview.py         # Text/image/PDF validation & size limits
│   │   ├── search.py          # Cancellable directory search
│   │   └── storage_analysis.py# Drive overview & bounded folder size analysis
│   ├── storage/
│   │   └── database.py        # SQLite schema, preferences, recent files in %LOCALAPPDATA%
│   └── ui/
│       ├── animations.py      # Motion helpers & reduced-motion support
│       ├── breadcrumbs.py     # Clickable path breadcrumb bar
│       ├── details_panel.py   # Metadata + file preview container
│       ├── dialogs.py         # Safe confirmation & input dialogs
│       ├── file_actions.py    # Threaded UI file operation runner + cancellation
│       ├── file_model.py      # Qt table/proxy models for List & Grid views
│       ├── file_views.py      # List & Grid view widgets
│       ├── icons.py           # Programmatic QPainter icons (no external .ico/.svg required)
│       ├── main_window.py     # Top-level window, toolbar, shortcuts, navigation, theme toggle
│       ├── preview_widget.py  # Preview renderer widget (GUI-thread QPixmap display)
│       ├── preview_worker.py  # Dedicated QThread preview loader + stale-ID suppression + reaper
│       ├── sidebar.py         # Locations & Drives navigation pane
│       ├── storage_charts.py  # Custom storage breakdown charts
│       ├── storage_view.py    # Drive & folder storage analyzer view
│       ├── storage_worker.py  # Dedicated QThread storage scan worker + reaper
│       ├── theme.py           # Dark / Light theme tokens & QSS application
│       └── win_backdrop.py    # Windows DWM backdrop integration & safe fallback
├── tests/                     # 21 pytest unit, worker, animation, theme & integration suites
├── dist/OmniFileManager/      # PyInstaller portable build output (gitignored)
└── installer_output/          # Inno Setup compiled installer output (gitignored)
```

---

## 5. GitHub Repository Details

- **Remote (`origin`):** `https://github.com/OmkarNadh-ai/Omini-File-Manager.git`
- **Tracking Branch:** `master` → `origin/master`
- **Latest Remote/Local Commit:** `d4680fd` — *Stage 8-9 - Liquid Glass UI, animations, and worker lifecycle*

---

## 6. Packaging & Installer Details

### Portable Application (PyInstaller `6.22.3`)
- **Spec File:** `packaging\OmniFileManager.spec`
- **Entry Point:** `src\omnifile\main.py` (`pathex` includes `src`)
- **Bundle Type:** 64-bit Windows `onedir`, `console=False`, `upx=False`, `uac_admin=False`
- **Qt & Dependencies:**
  - Explicit `hiddenimports=["PySide6.QtPdf"]` ensures `hook-PySide6.QtPdf.py` runs alongside `QtCore`, `QtGui`, `QtWidgets`, and `QtNetwork` (`Qt6Pdf.dll` dependency).
  - Unused PySide6 Python extension modules (`QtWebEngine*`, `QtQml`, `QtQuick*`, `QtMultimedia*`, `Qt3D*`, `QtCharts`, `QtSql`, `QtSvg*`, etc.), plus `pytest`, `_pytest`, and `tkinter`, are listed in `excludes`.
  - Runtime SQLite data stays external in `%LOCALAPPDATA%\OmniFileManager\omnifile.db` and is not bundled.
- **Built Artifact Verified:** `dist\OmniFileManager\OmniFileManager.exe` (`2,562,318` bytes) with `_internal\` (`174` files total, `121,820,112` bytes).

### Windows Installer (Inno Setup `6.7.3`)
- **Script:** `packaging\OmniFileManager.iss`
- **Output Directory:** `installer_output\` (generated build output, Git-ignored)
- **Installer Filename:** `OmniFileManager-Setup-0.1.0.exe`
- **Built Artifact Verified:** `installer_output\OmniFileManager-Setup-0.1.0.exe` (`35,596,163` bytes, generated and Git-ignored)
- **Installer Configuration Highlights:**
  - Installs full `dist\OmniFileManager\*` tree (including `_internal\`) under `{autopf}\OmniFileManager`.
  - Uses `ArchitecturesAllowed=x64compatible` and `ArchitecturesInstallIn64BitMode=x64compatible`.
  - Uses `PrivilegesRequired=lowest` + `PrivilegesRequiredOverridesAllowed=dialog` (per-user `%LOCALAPPDATA%\Programs\OmniFileManager` by default with optional UAC "All users" Program Files install).
  - Creates a Start Menu shortcut (`{group}\OmniFile Manager`), an optional unchecked Desktop shortcut (`desktopicon` task), an Add/Remove Programs uninstall entry (`UninstallDisplayIcon={app}\OmniFileManager.exe`), and an optional Finish-page launch checkbox.
  - Adds **no** file associations, **no** Windows startup entries, and **never** overwrites or deletes `%LOCALAPPDATA%\OmniFileManager\omnifile.db` or user personal folders.
  - Omits `SetupIconFile` because no `.ico` asset currently exists in the repository.

---

## 7. Completed Work Summary

- Implemented all application functionality for **Stages 1–9** (`src/omnifile/**` and `tests/**`).
- Hardened `PreviewLoader` and `StorageScanLoader` worker lifecycles to eliminate the PySide6 GIL/`QBasicMutex` ABBA deadlock.
- Created `packaging\OmniFileManager.spec` and extended `.gitignore` for PyInstaller intermediates and `installer_output/`.
- Completed the portable PyInstaller build (`dist\OmniFileManager\OmniFileManager.exe`) and manual application smoke test.
- Created `packaging\OmniFileManager.iss` for 64-bit Windows installation.
- Completed Inno Setup compilation (`installer_output\OmniFileManager-Setup-0.1.0.exe`) and installation/launch test.

---

## 8. Uncommitted / Unpushed Git Changes

Current repository working tree (`git status --short`):

- Modified (unstaged):
  - `.gitignore` — added PyInstaller build patterns (`*.pkg`, `*.pyz`, `*.toc`, `warn-*.txt`, `xref-*.html`, `/*.spec`) and `installer_output/`
- Untracked:
  - `packaging/OmniFileManager.spec`
  - `packaging/OmniFileManager.iss`
  - `PROJECT_STATUS.md`

*(Note: `dist/`, `build/`, and `installer_output/` are ignored by `.gitignore`. Nothing has been staged, committed, or pushed yet.)*

---

## 9. Remaining Tasks

1. **Optional verification — Uninstall / upgrade database preservation (not yet tested):** Verify that running an upgrade or uninstall removes only `{app}` and shortcuts while preserving `%LOCALAPPDATA%\OmniFileManager\omnifile.db` and user preferences.
2. **Optional future visual polish:** Add a custom `OmniFileManager.ico` icon under `assets\icons\` and reference it in both `OmniFileManager.spec` (`EXE(icon=...)`) and `OmniFileManager.iss` (`SetupIconFile=...`), plus Windows `VSVersionInfo` metadata in the `.spec` file.
3. **Commit and push packaging configuration:** Stage, commit, and push `.gitignore`, `packaging/OmniFileManager.spec`, `packaging/OmniFileManager.iss`, and `PROJECT_STATUS.md` after review.

---

## 10. Exact Rebuild Commands

Run from the project root (`C:\Users\omkar\OneDrive\Desktop\Omini File Manager`):

### Rebuild Portable Application (`dist\OmniFileManager\OmniFileManager.exe`)
```powershell
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm packaging\OmniFileManager.spec
```

### Rebuild Windows Installer (`installer_output\OmniFileManager-Setup-0.1.0.exe`)
```powershell
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" packaging\OmniFileManager.iss
```

---

## 11. Next Recommended Development Step

**Review the four remaining Git changes (`.gitignore`, `packaging/OmniFileManager.spec`, `packaging/OmniFileManager.iss`, and `PROJECT_STATUS.md`), then commit and push the packaging configuration after approval.**
