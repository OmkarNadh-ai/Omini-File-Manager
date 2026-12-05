"""Stage 10 branding, multi-resolution icon, and AppUserModelID tests."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtWidgets import QApplication

from omnifile.config import APP_USER_MODEL_ID, get_resource_path
from omnifile.main import _configure_windows_app_id
from omnifile.ui import icons as icons_mod
from omnifile.ui.icons import clear_icon_cache, get_app_icon
from omnifile.ui.main_window import MainWindow

EXPECTED_ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_png_master_icon_exists_and_loads(qapp: QApplication) -> None:  # noqa: ARG001
    png_path = get_resource_path("assets/icons/OmniFileManager.png")
    assert png_path.is_file()
    raw = png_path.read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"

    image = QImage(str(png_path))
    assert not image.isNull()
    assert image.width() == 512
    assert image.height() == 512


def test_ico_is_valid_multi_resolution_windows_icon(qapp: QApplication) -> None:  # noqa: ARG001
    ico_path = get_resource_path("assets/icons/OmniFileManager.ico")
    assert ico_path.is_file()
    raw = ico_path.read_bytes()
    # Must be a genuine ICO container (type=1), never a renamed PNG.
    assert not raw.startswith(b"\x89PNG")
    reserved, img_type, count = struct.unpack("<HHH", raw[:6])
    assert reserved == 0
    assert img_type == 1
    assert count == len(EXPECTED_ICO_SIZES)

    parsed_sizes: list[tuple[int, int]] = []
    for idx in range(count):
        offset = 6 + idx * 16
        bw, bh, _, _, planes, bpp, size, img_offset = struct.unpack("<BBBBHHII", raw[offset : offset + 16])
        width = 256 if bw == 0 else bw
        height = 256 if bh == 0 else bh
        assert planes == 1
        assert bpp == 32
        assert size > 0
        assert img_offset + size <= len(raw)
        parsed_sizes.append((width, height))

    assert parsed_sizes == [(s, s) for s in EXPECTED_ICO_SIZES]

    reader = QImageReader(str(ico_path))
    assert reader.imageCount() == len(EXPECTED_ICO_SIZES)


def test_centralized_get_app_icon_and_fallback(
    qapp: QApplication,  # noqa: ARG001
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    clear_icon_cache()
    icon = get_app_icon()
    assert not icon.isNull()
    available = {(s.width(), s.height()) for s in icon.availableSizes()}
    for size in EXPECTED_ICO_SIZES:
        assert (size, size) in available

    # Missing asset root falls back cleanly to an empty QIcon without raising.
    monkeypatch.setattr(icons_mod, "get_resource_path", lambda rel: tmp_path / rel)
    clear_icon_cache()
    fallback = get_app_icon()
    assert fallback.isNull()
    clear_icon_cache()


def test_stable_app_user_model_id_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    assert APP_USER_MODEL_ID == "OmniFileManager.Desktop"
    calls: list[str] = []

    class _FakeShell32:
        def SetCurrentProcessExplicitAppUserModelID(self, app_id: str) -> int:
            calls.append(app_id)
            return 0

    monkeypatch.setattr("omnifile.main.sys.platform", "win32")
    monkeypatch.setattr("omnifile.main.ctypes.windll", type("_W", (), {"shell32": _FakeShell32()})(), raising=False)
    _configure_windows_app_id()
    assert calls == ["OmniFileManager.Desktop"]


def test_main_window_receives_brand_icon(qapp: QApplication, tmp_path: Path) -> None:  # noqa: ARG001
    target = tmp_path / "home"
    target.mkdir()
    window = MainWindow(
        initial_dir=target,
        locations_provider=list,
        drives_provider=list,
    )
    try:
        assert not window.windowIcon().isNull()
    finally:
        window.close()
