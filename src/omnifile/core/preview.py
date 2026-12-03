"""Safe, size-bounded file preview classification and text reading helpers."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import BinaryIO

IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
)

TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".txt",
        ".log",
        ".csv",
        ".json",
        ".xml",
        ".md",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".py",
        ".sql",
        ".html",
        ".htm",
        ".css",
        ".js",
        ".ts",
        ".ps1",
        ".bat",
        ".cmd",
    }
)

PDF_EXTENSIONS: frozenset[str] = frozenset({".pdf"})

MAX_TEXT_BYTES: int = 128 * 1024
MAX_TEXT_LINES: int = 200
MAX_TEXT_CHARS: int = 32_000

MAX_IMAGE_FILE_BYTES: int = 25 * 1024 * 1024
MAX_IMAGE_DIMENSION: int = 16_384
MAX_IMAGE_PIXELS: int = 40_000_000

MAX_PDF_FILE_BYTES: int = 25 * 1024 * 1024


class PreviewHandleError(OSError):
    """Raised when an opened file handle fails regular-file or identity verification."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class PreviewKind(str, Enum):
    """Supported preview categories and safe failure states."""

    IMAGE = "image"
    TEXT = "text"
    PDF = "pdf"
    UNSUPPORTED = "unsupported"
    DIRECTORY = "directory"
    MISSING = "missing"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class PreviewInspection:
    """Result of non-destructive preflight inspection for a preview target."""

    path: Path
    kind: PreviewKind
    extension: str
    size_bytes: int | None = None
    is_symlink: bool = False
    message: str | None = None
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class TextPreviewResult:
    """Structured result of bounded plain-text preview reading."""

    path: Path
    kind: PreviewKind
    text: str = ""
    encoding: str | None = None
    truncated: bool = False
    truncation_reason: str | None = None
    bytes_read: int = 0
    line_count: int = 0
    char_count: int = 0
    total_size_bytes: int | None = None
    message: str | None = None
    error_code: str | None = None

    @property
    def is_success(self) -> bool:
        """Return True when bounded text preview content is ready for display."""
        return self.kind == PreviewKind.TEXT and self.error_code is None


def normalize_preview_extension(extension: str) -> str:
    """Normalize an extension string into lowercase '.ext' form (or '' if empty)."""
    cleaned = extension.strip().lower()
    if not cleaned:
        return ""
    if not cleaned.startswith("."):
        return f".{cleaned}"
    return cleaned


def classify_preview_extension(extension: str) -> PreviewKind:
    """Classify a file extension into Image, Text, PDF, or Unsupported."""
    ext = normalize_preview_extension(extension)
    if not ext:
        return PreviewKind.UNSUPPORTED
    if ext in IMAGE_EXTENSIONS:
        return PreviewKind.IMAGE
    if ext in TEXT_EXTENSIONS:
        return PreviewKind.TEXT
    if ext in PDF_EXTENSIONS:
        return PreviewKind.PDF
    return PreviewKind.UNSUPPORTED


def classify_preview_path(path: Path | str) -> PreviewKind:
    """Classify a filesystem path strictly by its extension without disk I/O."""
    target = path if isinstance(path, Path) else Path(path)
    return classify_preview_extension(target.suffix)


def validate_image_limits(
    *,
    file_size_bytes: int | None = None,
    width: int | None = None,
    height: int | None = None,
) -> tuple[bool, str | None]:
    """Enforce independent file-size and pixel-dimension protections for images."""
    if file_size_bytes is not None and file_size_bytes > MAX_IMAGE_FILE_BYTES:
        limit_mb = MAX_IMAGE_FILE_BYTES // (1024 * 1024)
        return False, f"Image exceeds the {limit_mb} MB preview file-size limit."

    if width is not None:
        if width <= 0:
            return False, "Image has invalid or unreadable width dimensions."
        if width > MAX_IMAGE_DIMENSION:
            return (
                False,
                f"Image dimensions (width {width}px) exceed the {MAX_IMAGE_DIMENSION}px limit.",
            )

    if height is not None:
        if height <= 0:
            return False, "Image has invalid or unreadable height dimensions."
        if height > MAX_IMAGE_DIMENSION:
            return (
                False,
                f"Image dimensions (height {height}px) exceed the {MAX_IMAGE_DIMENSION}px limit.",
            )

    if width is not None and height is not None and width * height > MAX_IMAGE_PIXELS:
        return (
            False,
            f"Image resolution ({width}x{height}) exceeds the {MAX_IMAGE_PIXELS:,} pixel limit.",
        )

    return True, None


def _inspect_regular_target(path: Path) -> tuple[PreviewInspection | None, os.stat_result | None]:
    """Inspect `path` with lstat/stat, rejecting missing, broken symlinks, dirs, and special files."""
    ext = normalize_preview_extension(path.suffix)
    try:
        lst = os.lstat(path)
    except FileNotFoundError:
        return (
            PreviewInspection(
                path=path,
                kind=PreviewKind.MISSING,
                extension=ext,
                message="File no longer exists.",
                error_code="not_found",
            ),
            None,
        )
    except PermissionError:
        return (
            PreviewInspection(
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                extension=ext,
                message="Permission denied when inspecting file.",
                error_code="permission_denied",
            ),
            None,
        )
    except OSError as exc:
        return (
            PreviewInspection(
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                extension=ext,
                message=str(exc) or "File is currently inaccessible.",
                error_code="io_error",
            ),
            None,
        )

    is_symlink = stat.S_ISLNK(lst.st_mode)
    effective_stat = lst
    if is_symlink:
        try:
            effective_stat = os.stat(path)
        except FileNotFoundError:
            return (
                PreviewInspection(
                    path=path,
                    kind=PreviewKind.MISSING,
                    extension=ext,
                    is_symlink=True,
                    message="Symbolic link target does not exist.",
                    error_code="broken_symlink",
                ),
                None,
            )
        except PermissionError:
            return (
                PreviewInspection(
                    path=path,
                    kind=PreviewKind.UNAVAILABLE,
                    extension=ext,
                    is_symlink=True,
                    message="Permission denied when accessing symbolic link target.",
                    error_code="permission_denied",
                ),
                None,
            )
        except OSError as exc:
            return (
                PreviewInspection(
                    path=path,
                    kind=PreviewKind.UNAVAILABLE,
                    extension=ext,
                    is_symlink=True,
                    message=str(exc) or "Symbolic link target is inaccessible.",
                    error_code="io_error",
                ),
                None,
            )

    if stat.S_ISDIR(effective_stat.st_mode):
        return (
            PreviewInspection(
                path=path,
                kind=PreviewKind.DIRECTORY,
                extension="",
                is_symlink=is_symlink,
                message="Folders cannot be previewed.",
                error_code="is_directory",
            ),
            None,
        )

    if not stat.S_ISREG(effective_stat.st_mode):
        return (
            PreviewInspection(
                path=path,
                kind=PreviewKind.UNAVAILABLE,
                extension=ext,
                is_symlink=is_symlink,
                message="Only regular files can be previewed.",
                error_code="not_regular_file",
            ),
            None,
        )

    return None, effective_stat


def inspect_preview_target(path: Path | str) -> PreviewInspection:
    """Inspect a file path safely and determine its preview category and size eligibility."""
    target = path if isinstance(path, Path) else Path(path)
    ext = normalize_preview_extension(target.suffix)

    failure, st = _inspect_regular_target(target)
    if failure is not None or st is None:
        assert failure is not None
        return failure

    kind = classify_preview_extension(ext)
    if kind == PreviewKind.UNSUPPORTED:
        label = ext or "this"
        return PreviewInspection(
            path=target,
            kind=PreviewKind.UNSUPPORTED,
            extension=ext,
            size_bytes=st.st_size,
            message=f"Preview is not available for '{label}' files.",
            error_code="unsupported_format",
        )

    if kind == PreviewKind.IMAGE:
        ok, limit_msg = validate_image_limits(file_size_bytes=st.st_size)
        if not ok:
            return PreviewInspection(
                path=target,
                kind=PreviewKind.UNAVAILABLE,
                extension=ext,
                size_bytes=st.st_size,
                message=limit_msg,
                error_code="file_too_large",
            )

    if kind == PreviewKind.PDF and st.st_size > MAX_PDF_FILE_BYTES:
        limit_mb = MAX_PDF_FILE_BYTES // (1024 * 1024)
        return PreviewInspection(
            path=target,
            kind=PreviewKind.UNAVAILABLE,
            extension=ext,
            size_bytes=st.st_size,
            message=f"PDF exceeds the {limit_mb} MB preview file-size limit.",
            error_code="file_too_large",
        )

    return PreviewInspection(
        path=target,
        kind=kind,
        extension=ext,
        size_bytes=st.st_size,
    )


@contextmanager
def open_verified_regular_file(
    path: Path,
    expected_stat: os.stat_result,
) -> Iterator[BinaryIO]:
    """Open `path` read-only in binary mode and verify the handle via fstat."""
    with open(path, "rb") as handle:
        fst = os.fstat(handle.fileno())
        if not stat.S_ISREG(fst.st_mode):
            raise PreviewHandleError(
                "not_regular_file",
                "Opened handle is not a regular file.",
            )
        if (
            expected_stat.st_ino
            and fst.st_ino
            and (expected_stat.st_dev, expected_stat.st_ino) != (fst.st_dev, fst.st_ino)
        ):
            raise PreviewHandleError(
                "path_changed",
                "File changed while opening for preview.",
            )
        yield handle


def _decode_bounded_text(raw: bytes, *, cut_mid_stream: bool) -> tuple[str, str]:
    """Decode bounded text bytes using UTF-8 BOM, UTF-8, CP1252, or replacement fallback."""
    if not raw:
        return "", "utf-8"

    has_utf8_bom = raw.startswith(b"\xef\xbb\xbf")
    payload = raw[3:] if has_utf8_bom else raw
    candidates: list[bytes] = [payload]
    if cut_mid_stream:
        # Trim up to 3 trailing bytes in case the fixed byte cap split a multi-byte UTF-8 char.
        for trim in range(1, min(4, len(payload) + 1)):
            candidates.append(payload[:-trim])

    for candidate in candidates:
        try:
            decoded = candidate.decode("utf-8")
            return decoded, ("utf-8-sig" if has_utf8_bom else "utf-8")
        except UnicodeDecodeError:
            continue

    if has_utf8_bom:
        return payload.decode("utf-8", errors="replace"), "utf-8-replace"

    try:
        return raw.decode("cp1252"), "cp1252"
    except UnicodeDecodeError:
        pass

    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def read_text_preview(
    path: Path | str,
    *,
    max_bytes: int = MAX_TEXT_BYTES,
    max_lines: int = MAX_TEXT_LINES,
    max_chars: int = MAX_TEXT_CHARS,
) -> TextPreviewResult:
    """Safely read a bounded plain-text preview without executing or loading the whole file."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer.")
    if max_lines <= 0:
        raise ValueError("max_lines must be a positive integer.")
    if max_chars <= 0:
        raise ValueError("max_chars must be a positive integer.")

    target = path if isinstance(path, Path) else Path(path)

    failure, st = _inspect_regular_target(target)
    if failure is not None or st is None:
        assert failure is not None
        return TextPreviewResult(
            path=target,
            kind=failure.kind,
            total_size_bytes=failure.size_bytes,
            message=failure.message,
            error_code=failure.error_code,
        )

    ext = normalize_preview_extension(target.suffix)
    if classify_preview_extension(ext) != PreviewKind.TEXT:
        label = ext or "this"
        return TextPreviewResult(
            path=target,
            kind=PreviewKind.UNSUPPORTED,
            total_size_bytes=st.st_size,
            message=f"Text preview is not supported for '{label}' files.",
            error_code="unsupported_format",
        )

    try:
        with open_verified_regular_file(target, st) as handle:
            chunk = handle.read(max_bytes + 1)
    except PreviewHandleError as exc:
        return TextPreviewResult(
            path=target,
            kind=PreviewKind.UNAVAILABLE,
            total_size_bytes=st.st_size,
            message=str(exc),
            error_code=exc.error_code,
        )
    except FileNotFoundError:
        return TextPreviewResult(
            path=target,
            kind=PreviewKind.MISSING,
            total_size_bytes=st.st_size,
            message="File no longer exists.",
            error_code="not_found",
        )
    except PermissionError:
        return TextPreviewResult(
            path=target,
            kind=PreviewKind.UNAVAILABLE,
            total_size_bytes=st.st_size,
            message="Permission denied when reading file.",
            error_code="permission_denied",
        )
    except OSError as exc:
        return TextPreviewResult(
            path=target,
            kind=PreviewKind.UNAVAILABLE,
            total_size_bytes=st.st_size,
            message=str(exc) or "Could not read file for preview.",
            error_code="io_error",
        )

    bytes_exceeded = len(chunk) > max_bytes
    raw = chunk[:max_bytes]

    if b"\x00" in raw:
        return TextPreviewResult(
            path=target,
            kind=PreviewKind.UNSUPPORTED,
            bytes_read=len(raw),
            total_size_bytes=st.st_size,
            message="Binary content cannot be previewed as text.",
            error_code="binary_content",
        )

    decoded, encoding = _decode_bounded_text(raw, cut_mid_stream=bytes_exceeded)

    lines = decoded.splitlines(keepends=True)
    lines_exceeded = len(lines) > max_lines
    line_capped = "".join(lines[:max_lines]) if lines_exceeded else decoded

    chars_exceeded = len(line_capped) > max_chars
    displayed = line_capped[:max_chars] if chars_exceeded else line_capped

    truncated = bytes_exceeded or lines_exceeded or chars_exceeded
    reasons: list[str] = []
    if chars_exceeded:
        reasons.append(f"{max_chars:,} characters")
    elif lines_exceeded:
        reasons.append(f"{max_lines} lines")
    elif bytes_exceeded:
        byte_label = f"{max_bytes // 1024} KB" if max_bytes >= 1024 else f"{max_bytes} bytes"
        reasons.append(byte_label)

    truncation_reason = (
        f"Preview truncated at {', '.join(reasons)}." if truncated else None
    )

    return TextPreviewResult(
        path=target,
        kind=PreviewKind.TEXT,
        text=displayed,
        encoding=encoding,
        truncated=truncated,
        truncation_reason=truncation_reason,
        bytes_read=len(raw),
        line_count=len(displayed.splitlines()),
        char_count=len(displayed),
        total_size_bytes=st.st_size,
    )
