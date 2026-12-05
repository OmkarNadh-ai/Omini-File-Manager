"""Application metadata and resource path helpers for OmniFile Manager."""

from __future__ import annotations

import sys
from pathlib import Path

from omnifile import __version__

APP_NAME = "OmniFile Manager"
APP_ORG = "OmniFileManager"
APP_USER_MODEL_ID = "OmniFileManager.Desktop"
APP_VERSION = __version__


def get_project_root() -> Path:
    """Return the runtime base directory (supports source runs and PyInstaller bundles)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[2]


def get_resource_path(relative_path: str) -> Path:
    """Resolve an asset path relative to the project or frozen bundle root."""
    return get_project_root() / relative_path
