"""Unit tests for file size, timestamp, and type formatting."""

from datetime import UTC, datetime

from omnifile.core.formatting import classify_file_type, format_size, format_timestamp


def test_format_size_units() -> None:
    assert format_size(0) == "0 B"
    assert format_size(512) == "512 B"
    assert format_size(1024) == "1.0 KB"
    assert format_size(1536) == "1.5 KB"
    assert format_size(1024 * 1024) == "1.0 MB"
    assert format_size(2 * 1024 * 1024 * 1024) == "2.0 GB"
    assert format_size(1024**4) == "1.0 TB"


def test_format_size_edge_cases() -> None:
    assert format_size(None) == "--"
    assert format_size(-10) == "--"
    assert format_size(2048, is_dir=True) == ""
    assert format_size(None, is_dir=True) == ""


def test_format_timestamp() -> None:
    naive = datetime(2026, 3, 15, 14, 30)
    assert format_timestamp(naive) == "2026-03-15 14:30"

    aware = datetime(2026, 3, 15, 14, 30, tzinfo=UTC)
    formatted_aware = format_timestamp(aware)
    assert formatted_aware != "--"
    assert len(formatted_aware) == 16

    assert format_timestamp(None) == "--"
    assert format_timestamp(-999999999999999) == "--"


def test_classify_file_type() -> None:
    assert classify_file_type("", is_dir=True) == "Folder"
    assert classify_file_type(".txt", is_dir=True) == "Folder"
    assert classify_file_type("") == "File"
    assert classify_file_type(".py") == "Python Source"
    assert classify_file_type("PDF") == "PDF Document"
    assert classify_file_type(".xyz123") == "XYZ123 File"
