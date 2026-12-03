"""Unit tests for core file preview classification, safety checks, and bounded text reading."""

from __future__ import annotations

import builtins
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from omnifile.core.preview import (
    MAX_IMAGE_DIMENSION,
    MAX_IMAGE_FILE_BYTES,
    MAX_IMAGE_PIXELS,
    MAX_PDF_FILE_BYTES,
    MAX_TEXT_BYTES,
    MAX_TEXT_CHARS,
    MAX_TEXT_LINES,
    PreviewKind,
    classify_preview_extension,
    classify_preview_path,
    inspect_preview_target,
    read_text_preview,
    validate_image_limits,
)


def test_supported_and_unsupported_extension_classification() -> None:
    for ext in ("png", ".JPG", ".jpeg", ".bmp", ".gif", ".WebP"):
        assert classify_preview_extension(ext) == PreviewKind.IMAGE

    for ext in (
        ".txt",
        ".LOG",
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
    ):
        assert classify_preview_extension(ext) == PreviewKind.TEXT

    assert classify_preview_extension(".pdf") == PreviewKind.PDF
    assert classify_preview_path("report.PDF") == PreviewKind.PDF

    for ext in ("", ".exe", ".dll", ".zip", ".7z", ".mp4", ".docx"):
        assert classify_preview_extension(ext) == PreviewKind.UNSUPPORTED


def test_independent_image_size_and_dimension_limits() -> None:
    assert validate_image_limits(file_size_bytes=1024, width=800, height=600) == (True, None)

    ok_size, msg_size = validate_image_limits(
        file_size_bytes=MAX_IMAGE_FILE_BYTES + 1,
        width=100,
        height=100,
    )
    assert ok_size is False
    assert msg_size is not None and "limit" in msg_size.lower()

    ok_dim, msg_dim = validate_image_limits(
        file_size_bytes=1024,
        width=MAX_IMAGE_DIMENSION + 1,
        height=10,
    )
    assert ok_dim is False
    assert msg_dim is not None and "dimensions" in msg_dim.lower()

    # Within single-axis limit (16,384) yet exceeds total pixel limit (40,000,000)
    ok_pixels, msg_pixels = validate_image_limits(
        file_size_bytes=1024,
        width=10_000,
        height=5_000,
    )
    assert ok_pixels is False
    assert msg_pixels is not None and "pixel" in msg_pixels.lower()

    ok_zero, _ = validate_image_limits(width=0, height=100)
    assert ok_zero is False


def test_read_text_preview_utf8_bom_cp1252_and_replacement_fallback(tmp_path: Path) -> None:
    utf8_file = tmp_path / "notes.txt"
    utf8_file.write_text("Hello, OmniFile \u2014 UTF-8!", encoding="utf-8")
    res_utf8 = read_text_preview(utf8_file)
    assert res_utf8.is_success is True
    assert res_utf8.encoding == "utf-8"
    assert res_utf8.truncated is False
    assert "\u2014" in res_utf8.text

    bom_file = tmp_path / "bom.json"
    bom_file.write_bytes(b"\xef\xbb\xbf{\"ok\": true}")
    res_bom = read_text_preview(bom_file)
    assert res_bom.is_success is True
    assert res_bom.encoding == "utf-8-sig"
    assert res_bom.text == '{"ok": true}'

    cp1252_file = tmp_path / "legacy.log"
    cp1252_file.write_bytes("Price: \x80 100 \x96 caf\xe9".encode("latin-1"))
    res_cp = read_text_preview(cp1252_file)
    assert res_cp.is_success is True
    assert res_cp.encoding == "cp1252"
    assert "€" in res_cp.text and "café" in res_cp.text

    # 0x81 is invalid in both UTF-8 and CP1252, exercising replacement fallback
    bad_file = tmp_path / "mixed.txt"
    bad_file.write_bytes(b"head-\x81-tail")
    res_bad = read_text_preview(bad_file)
    assert res_bad.is_success is True
    assert res_bad.encoding == "utf-8-replace"
    assert "\ufffd" in res_bad.text


def test_binary_content_disguised_as_text_is_rejected(tmp_path: Path) -> None:
    fake_txt = tmp_path / "binary.txt"
    fake_txt.write_bytes(b"MZ\x90\x00\x03\x00\x00\x00binary-header")

    res = read_text_preview(fake_txt)
    assert res.is_success is False
    assert res.kind == PreviewKind.UNSUPPORTED
    assert res.error_code == "binary_content"
    assert res.text == ""


def test_bounded_reads_for_large_bytes_many_lines_and_huge_single_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. File larger than 128 KB + verify bounded read(max_bytes + 1)
    large_file = tmp_path / "huge.log"
    large_file.write_bytes(b"A" * (MAX_TEXT_BYTES + 50_000))

    read_sizes: list[int | None] = []
    real_open = builtins.open

    def tracking_open(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        if Path(file) == large_file and "b" in mode:
            orig_read = handle.read

            def bounded_spy(size=-1):
                read_sizes.append(size)
                assert size is not None and 0 < size <= MAX_TEXT_BYTES + 1
                return orig_read(size)

            monkeypatch.setattr(handle, "read", bounded_spy)
        return handle

    monkeypatch.setattr(builtins, "open", tracking_open)
    res_large = read_text_preview(large_file)
    assert read_sizes == [MAX_TEXT_BYTES + 1]
    assert res_large.is_success is True
    assert res_large.truncated is True
    assert res_large.bytes_read == MAX_TEXT_BYTES
    assert res_large.char_count == MAX_TEXT_CHARS
    assert res_large.total_size_bytes == MAX_TEXT_BYTES + 50_000

    # 2. Huge single-line content (> 32,000 chars, <= 128 KB)
    single_line = tmp_path / "minified.json"
    single_line.write_text('"' + ("x" * (MAX_TEXT_CHARS + 5_000)) + '"', encoding="utf-8")
    res_line = read_text_preview(single_line)
    assert res_line.is_success is True
    assert res_line.truncated is True
    assert res_line.char_count == MAX_TEXT_CHARS
    assert res_line.truncation_reason is not None and "32,000" in res_line.truncation_reason

    # 3. More than 200 lines (short lines, well under 128 KB and 32,000 chars)
    many_lines = tmp_path / "many.csv"
    many_lines.write_text(
        "\n".join(f"row,{idx}" for idx in range(MAX_TEXT_LINES + 40)),
        encoding="utf-8",
    )
    res_lines = read_text_preview(many_lines)
    assert res_lines.is_success is True
    assert res_lines.truncated is True
    assert res_lines.line_count == MAX_TEXT_LINES
    assert res_lines.truncation_reason is not None and f"{MAX_TEXT_LINES} lines" in res_lines.truncation_reason


def test_missing_directory_oversized_and_special_file_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "missing.txt"
    insp_missing = inspect_preview_target(missing)
    assert insp_missing.kind == PreviewKind.MISSING
    assert insp_missing.error_code == "not_found"
    assert read_text_preview(missing).kind == PreviewKind.MISSING

    folder = tmp_path / "SubFolder.txt"
    folder.mkdir()
    insp_dir = inspect_preview_target(folder)
    assert insp_dir.kind == PreviewKind.DIRECTORY
    assert insp_dir.error_code == "is_directory"
    assert read_text_preview(folder).kind == PreviewKind.DIRECTORY

    exe_file = tmp_path / "tool.exe"
    exe_file.write_bytes(b"MZ")
    insp_exe = inspect_preview_target(exe_file)
    assert insp_exe.kind == PreviewKind.UNSUPPORTED
    assert read_text_preview(exe_file).kind == PreviewKind.UNSUPPORTED

    # Oversized image & PDF rejected by preflight inspection without reading
    big_png = tmp_path / "huge.png"
    big_png.write_bytes(b"stub")
    big_pdf = tmp_path / "huge.pdf"
    big_pdf.write_bytes(b"%PDF-1.4")

    real_lstat = os.lstat

    def fake_lstat(path, *args, **kwargs):
        p = Path(path)
        if p == big_png:
            st = real_lstat(path, *args, **kwargs)
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_size=MAX_IMAGE_FILE_BYTES + 1,
                st_dev=st.st_dev,
                st_ino=st.st_ino,
            )
        if p == big_pdf:
            st = real_lstat(path, *args, **kwargs)
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_size=MAX_PDF_FILE_BYTES + 1,
                st_dev=st.st_dev,
                st_ino=st.st_ino,
            )
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    assert inspect_preview_target(big_png).error_code == "file_too_large"
    assert inspect_preview_target(big_pdf).error_code == "file_too_large"


def test_broken_symlink_permission_io_and_fstat_toctou_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "secret.txt"
    target.write_text("top-secret", encoding="utf-8")

    # 1. Broken symlink (real OS symlink if enabled, otherwise simulated lstat/stat)
    broken_link = tmp_path / "broken_note.txt"
    missing_target = tmp_path / "deleted_target.txt"
    created_real_symlink = False
    try:
        os.symlink(missing_target, broken_link)
        created_real_symlink = True
    except (OSError, NotImplementedError):
        broken_link.write_text("placeholder", encoding="utf-8")

    if not created_real_symlink:
        real_lstat = os.lstat
        real_stat = os.stat

        def fake_broken_lstat(path, *args, **kwargs):
            if Path(path) == broken_link:
                return SimpleNamespace(
                    st_mode=stat.S_IFLNK | 0o777,
                    st_size=0,
                    st_dev=0,
                    st_ino=0,
                )
            return real_lstat(path, *args, **kwargs)

        def fake_broken_stat(path, *args, **kwargs):
            if Path(path) == broken_link:
                raise FileNotFoundError("Missing symlink target")
            return real_stat(path, *args, **kwargs)

        monkeypatch.setattr(os, "lstat", fake_broken_lstat)
        monkeypatch.setattr(os, "stat", fake_broken_stat)

    broken_res = read_text_preview(broken_link)
    assert broken_res.is_success is False
    assert broken_res.kind == PreviewKind.MISSING
    assert broken_res.error_code == "broken_symlink"

    # Undo symlink patch if applied before next subchecks
    monkeypatch.undo()

    # 2. PermissionError during open
    real_open = builtins.open

    def deny_open(file, mode="r", *args, **kwargs):
        if Path(file) == target:
            raise PermissionError("Access denied")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", deny_open)
    perm_res = read_text_preview(target)
    assert perm_res.kind == PreviewKind.UNAVAILABLE
    assert perm_res.error_code == "permission_denied"
    monkeypatch.undo()

    # 3. Unexpected OSError during read
    def io_err_open(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        if Path(file) == target and "b" in mode:
            monkeypatch.setattr(handle, "read", lambda _n=-1: (_ for _ in ()).throw(OSError("Disk error")))
        return handle

    monkeypatch.setattr(builtins, "open", io_err_open)
    io_res = read_text_preview(target)
    assert io_res.kind == PreviewKind.UNAVAILABLE
    assert io_res.error_code == "io_error"
    monkeypatch.undo()

    # 4. fstat post-open non-regular handle guard (TOCTOU protection) with zero reads
    real_fstat = os.fstat
    pipe_read_calls: list[int] = []

    def spy_open_before_fstat(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        if Path(file) == target and "b" in mode:
            orig_read = handle.read

            def fail_if_read(size=-1):
                pipe_read_calls.append(size)
                return orig_read(size)

            monkeypatch.setattr(handle, "read", fail_if_read)
        return handle

    def pipe_fstat(fd):
        st = real_fstat(fd)
        return SimpleNamespace(
            st_mode=stat.S_IFIFO | 0o600,
            st_size=st.st_size,
            st_dev=st.st_dev,
            st_ino=st.st_ino,
        )

    monkeypatch.setattr(builtins, "open", spy_open_before_fstat)
    monkeypatch.setattr(os, "fstat", pipe_fstat)
    pipe_res = read_text_preview(target)
    assert pipe_res.is_success is False
    assert pipe_res.kind == PreviewKind.UNAVAILABLE
    assert pipe_res.error_code == "not_regular_file"
    assert pipe_read_calls == []


def test_utf8_bom_invalid_inner_bytes_split_multibyte_and_empty_file(tmp_path: Path) -> None:
    # 1. UTF-8 BOM with invalid inner UTF-8 byte must strip BOM and use replacement, never CP1252
    bom_corrupt = tmp_path / "bom_corrupt.txt"
    bom_corrupt.write_bytes(b"\xef\xbb\xbfhello-\x80-world")
    res_bom = read_text_preview(bom_corrupt)
    assert res_bom.is_success is True
    assert res_bom.encoding == "utf-8-replace"
    assert not res_bom.text.startswith("ï»¿")
    assert res_bom.text == "hello-\ufffd-world"

    # 2. Multi-byte UTF-8 character split across max_bytes boundary
    split_utf8 = tmp_path / "emoji_split.txt"
    # 4 ASCII bytes + 4-byte emoji (😀) + trailing text -> max_bytes=6 splits emoji in half
    split_utf8.write_bytes(b"abcd" + "😀".encode("utf-8") + b"tail")
    res_split = read_text_preview(split_utf8, max_bytes=6)
    assert res_split.is_success is True
    assert res_split.encoding == "utf-8"
    assert res_split.text == "abcd"
    assert res_split.truncated is True
    assert res_split.truncation_reason == "Preview truncated at 6 bytes."

    # 3. Empty 0-byte text file
    empty_file = tmp_path / "empty.txt"
    empty_file.write_bytes(b"")
    res_empty = read_text_preview(empty_file)
    assert res_empty.is_success is True
    assert res_empty.text == ""
    assert res_empty.truncated is False
    assert res_empty.truncation_reason is None
    assert res_empty.bytes_read == 0
    assert res_empty.line_count == 0
    assert res_empty.char_count == 0


def test_read_limit_validation_width_height_limits_and_truncation_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sample = tmp_path / "sample.txt"
    sample.write_text("hello", encoding="utf-8")

    # Zero / negative read limits raise ValueError before opening file
    def fail_if_opened(*_args, **_kwargs):
        raise AssertionError("File must not be opened when read limits are invalid")

    monkeypatch.setattr(builtins, "open", fail_if_opened)
    for bad_val in (0, -1, -100):
        with pytest.raises(ValueError, match="max_bytes"):
            read_text_preview(sample, max_bytes=bad_val)
        with pytest.raises(ValueError, match="max_lines"):
            read_text_preview(sample, max_lines=bad_val)
        with pytest.raises(ValueError, match="max_chars"):
            read_text_preview(sample, max_chars=bad_val)
    monkeypatch.undo()

    # Width-only and height-only image dimension checks
    assert validate_image_limits(width=800) == (True, None)
    assert validate_image_limits(height=600) == (True, None)
    assert validate_image_limits(width=0)[0] is False
    assert validate_image_limits(height=-5)[0] is False
    assert validate_image_limits(width=MAX_IMAGE_DIMENSION + 1)[0] is False
    assert validate_image_limits(height=MAX_IMAGE_DIMENSION + 1)[0] is False

    # Character limit triggers before line limit is reached -> must not falsely blame lines
    multi_limit = tmp_path / "multi_limit.log"
    content = ("A" * 60 + "\n") * 20
    multi_limit.write_text(content, encoding="utf-8")
    res_char_first = read_text_preview(
        multi_limit,
        max_bytes=MAX_TEXT_BYTES,
        max_lines=10,
        max_chars=100,
    )
    assert res_char_first.truncated is True
    assert res_char_first.char_count == 100
    assert res_char_first.truncation_reason == "Preview truncated at 100 characters."
    assert "lines" not in res_char_first.truncation_reason


def test_toctou_path_change_preopen_special_modes_and_valid_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target.txt"
    target.write_text("verified-content", encoding="utf-8")

    # 1. TOCTOU mismatch between preflight stat and fstat -> path_changed and zero reads
    real_lstat = os.lstat
    real_fstat = os.fstat
    real_open = builtins.open
    toctou_reads: list[int] = []

    def spy_open(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        if Path(file) == target and "b" in mode:
            monkeypatch.setattr(
                handle,
                "read",
                lambda size=-1: (toctou_reads.append(size), b"")[1],
            )
        return handle

    def swapped_fstat(fd):
        st = real_fstat(fd)
        return SimpleNamespace(
            st_mode=st.st_mode,
            st_size=st.st_size,
            st_dev=st.st_dev or 1,
            st_ino=(st.st_ino or 100) + 999,
        )

    def lstat_with_inode(path, *args, **kwargs):
        st = real_lstat(path, *args, **kwargs)
        if Path(path) == target:
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_size=st.st_size,
                st_dev=st.st_dev or 1,
                st_ino=st.st_ino or 100,
            )
        return st

    monkeypatch.setattr(os, "lstat", lstat_with_inode)
    monkeypatch.setattr(os, "fstat", swapped_fstat)
    monkeypatch.setattr(builtins, "open", spy_open)
    res_changed = read_text_preview(target)
    assert res_changed.is_success is False
    assert res_changed.kind == PreviewKind.UNAVAILABLE
    assert res_changed.error_code == "path_changed"
    assert toctou_reads == []
    monkeypatch.undo()

    # 2. Pre-open rejection of FIFO, socket, and character-device modes via lstat without opening
    def fail_open(*_args, **_kwargs):
        raise AssertionError("open() must not be called for non-regular files")

    monkeypatch.setattr(builtins, "open", fail_open)
    for special_mode in (stat.S_IFIFO, stat.S_IFSOCK, stat.S_IFCHR):
        monkeypatch.setattr(
            os,
            "lstat",
            lambda _p, m=special_mode: SimpleNamespace(
                st_mode=m | 0o600,
                st_size=0,
                st_dev=0,
                st_ino=0,
            ),
        )
        insp = inspect_preview_target(target)
        assert insp.kind == PreviewKind.UNAVAILABLE
        assert insp.error_code == "not_regular_file"
        res_special = read_text_preview(target)
        assert res_special.kind == PreviewKind.UNAVAILABLE
        assert res_special.error_code == "not_regular_file"
    monkeypatch.undo()

    # 3. Valid symlink pointing to a regular text file
    valid_link = tmp_path / "valid_link.txt"
    created_symlink = False
    try:
        os.symlink(target, valid_link)
        created_symlink = True
    except (OSError, NotImplementedError):
        valid_link.write_text("verified-content", encoding="utf-8")

    if not created_symlink:
        link_backing_stat = real_lstat(valid_link)
        real_stat = os.stat

        def fake_valid_lstat(path, *args, **kwargs):
            if Path(path) == valid_link:
                return SimpleNamespace(
                    st_mode=stat.S_IFLNK | 0o777,
                    st_size=0,
                    st_dev=0,
                    st_ino=0,
                )
            return real_lstat(path, *args, **kwargs)

        def fake_valid_stat(path, *args, **kwargs):
            if Path(path) == valid_link:
                return link_backing_stat
            return real_stat(path, *args, **kwargs)

        monkeypatch.setattr(os, "lstat", fake_valid_lstat)
        monkeypatch.setattr(os, "stat", fake_valid_stat)

    res_link = read_text_preview(valid_link)
    assert res_link.is_success is True
    assert res_link.text == "verified-content"
