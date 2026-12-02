"""Unit tests for Windows locations and safe drive discovery."""

from pathlib import Path
from types import SimpleNamespace

from omnifile.core.locations import discover_drives, get_standard_locations


def test_standard_locations_with_onedrive_redirect(tmp_path: Path) -> None:
    home = tmp_path / "Users" / "tester"
    onedrive = home / "OneDrive"
    od_desktop = onedrive / "Desktop"
    od_docs = onedrive / "Documents"
    local_downloads = home / "Downloads"
    local_pictures = home / "Pictures"

    for folder in (home, od_desktop, od_docs, local_downloads, local_pictures):
        folder.mkdir(parents=True, exist_ok=True)

    locations = get_standard_locations(
        home_dir=home,
        env={"OneDrive": str(onedrive)},
        known_folder_resolver=lambda _guid: None,
    )
    by_kind = {loc.kind: loc for loc in locations}

    assert by_kind["home"].path == home
    assert by_kind["desktop"].path == od_desktop
    assert by_kind["desktop"].exists is True
    assert by_kind["documents"].path == od_docs
    assert by_kind["downloads"].path == local_downloads
    assert by_kind["pictures"].path == local_pictures


def test_standard_locations_prefers_windows_known_folder_resolver(tmp_path: Path) -> None:
    home = tmp_path / "home"
    custom_desktop = tmp_path / "CustomOneDrive" / "Desktop"
    home.mkdir()
    custom_desktop.mkdir(parents=True)

    def fake_resolver(guid: str) -> Path | None:
        if guid == "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}":
            return custom_desktop
        return None

    locations = get_standard_locations(
        home_dir=home,
        env={},
        known_folder_resolver=fake_resolver,
    )
    by_kind = {loc.kind: loc for loc in locations}

    assert by_kind["desktop"].path == custom_desktop
    assert by_kind["desktop"].exists is True
    assert by_kind["downloads"].path == home / "Downloads"
    assert by_kind["downloads"].exists is False


def test_discover_drives_handles_accessible_and_inaccessible_drives() -> None:
    def fake_roots() -> list[str]:
        return ["C:\\", "D:\\", "Z:\\"]

    def fake_types(root: str) -> str:
        return {"C:\\": "fixed", "D:\\": "cdrom", "Z:\\": "network"}[root]

    def fake_labels(root: str) -> str:
        if root == "C:\\":
            return "Windows"
        if root == "Z:\\":
            raise PermissionError("Network share unreachable")
        return ""

    def fake_disk_usage(path: Path):
        root = str(path)
        if root == "C:\\":
            return SimpleNamespace(total=500_000_000, used=200_000_000, free=300_000_000)
        raise OSError("Device not ready")

    drives = discover_drives(
        drive_roots_fn=fake_roots,
        drive_type_fn=fake_types,
        volume_label_fn=fake_labels,
        disk_usage_fn=fake_disk_usage,
    )

    assert [d.letter for d in drives] == ["C:", "D:", "Z:"]
    assert drives[0].is_accessible is True
    assert drives[0].label == "Windows"
    assert drives[0].drive_type == "fixed"
    assert drives[0].free_bytes == 300_000_000

    assert drives[1].is_accessible is False
    assert drives[1].drive_type == "cdrom"
    assert drives[1].total_bytes is None

    assert drives[2].is_accessible is False
    assert drives[2].drive_type == "network"
    assert "unreachable" in (drives[2].error or "").lower()


def test_real_standard_locations_smoke() -> None:
    locations = get_standard_locations()
    assert [loc.kind for loc in locations] == [
        "home",
        "desktop",
        "documents",
        "downloads",
        "pictures",
    ]
    assert all(isinstance(loc.path, Path) for loc in locations)
