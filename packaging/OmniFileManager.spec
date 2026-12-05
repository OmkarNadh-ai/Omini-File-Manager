# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 64-bit Windows onedir spec for OmniFile Manager (v0.1.0)."""

from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VSVersionInfo,
    VarFileInfo,
    VarStruct,
)

PROJECT_ROOT = Path(SPECPATH).resolve().parent
SRC_ROOT = PROJECT_ROOT / "src"
ENTRY_POINT = SRC_ROOT / "omnifile" / "main.py"
ICON_DIR = PROJECT_ROOT / "assets" / "icons"
ICON_FILE = ICON_DIR / "OmniFileManager.ico"
PNG_ICON_FILE = ICON_DIR / "OmniFileManager.png"

VERSION_INFO = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=(0, 1, 0, 0),
        prodvers=(0, 1, 0, 0),
        mask=0x3F,
        flags=0x0,
        OS=0x40004,
        fileType=0x1,
        subtype=0x0,
        date=(0, 0),
    ),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040904B0",
                    [
                        StringStruct("CompanyName", "Omkar Nath"),
                        StringStruct("FileDescription", "OmniFile Manager"),
                        StringStruct("FileVersion", "0.1.0.0"),
                        StringStruct("InternalName", "OmniFileManager"),
                        StringStruct("LegalCopyright", "Copyright (C) 2026 Omkar Nath"),
                        StringStruct("OriginalFilename", "OmniFileManager.exe"),
                        StringStruct("ProductName", "OmniFile Manager"),
                        StringStruct("ProductVersion", "0.1.0"),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

# Keep QtCore, QtGui, QtWidgets, QtPdf, and QtNetwork (Qt6Pdf.dll links Qt6Network.dll
# and PyInstaller's hook-PySide6.QtPdf adds PySide6.QtNetwork as a hidden import).
EXCLUDED_PYSIDE6_MODULES = [
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtAxContainer",
    "PySide6.QtBluetooth",
    "PySide6.QtCanvasPainter",
    "PySide6.QtCharts",
    "PySide6.QtConcurrent",
    "PySide6.QtDBus",
    "PySide6.QtDataVisualization",
    "PySide6.QtDesigner",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtHelp",
    "PySide6.QtHttpServer",
    "PySide6.QtLabsStyleKit",
    "PySide6.QtLocation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtNetworkAuth",
    "PySide6.QtNfc",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning",
    "PySide6.QtPrintSupport",
    "PySide6.QtQml",
    "PySide6.QtQmlFeatures",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickTest",
    "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialBus",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtSql",
    "PySide6.QtStateMachine",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebChannel",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebSockets",
    "PySide6.QtWebView",
    "PySide6.QtXml",
]

a = Analysis(
    [str(ENTRY_POINT)],
    pathex=[str(SRC_ROOT)],
    binaries=[],
    # Runtime SQLite storage (%LOCALAPPDATA%\OmniFileManager\omnifile.db) remains
    # external and is never bundled; bundle only branding icon assets under assets/icons.
    datas=[
        (str(ICON_FILE), "assets/icons"),
        (str(PNG_ICON_FILE), "assets/icons"),
    ],
    # PySide6.QtPdf is imported inside a try/except fallback in preview_worker.py;
    # declaring it explicitly guarantees hook-PySide6.QtPdf.py runs alongside QtGui hooks.
    hiddenimports=[
        "PySide6.QtPdf",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        *EXCLUDED_PYSIDE6_MODULES,
        "pytest",
        "_pytest",
        "tkinter",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OmniFileManager",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=False,
    uac_uiaccess=False,
    icon=str(ICON_FILE),
    version=VERSION_INFO,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="OmniFileManager",
)
