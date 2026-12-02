"""Scoped file and folder search service with optional cancellable recursion."""

from __future__ import annotations

import os
import threading
from collections import deque
from pathlib import Path

from omnifile.core.file_ops import build_file_entry
from omnifile.core.models import FileEntry, SearchResult


def search_folder(
    folder: Path | str,
    query: str,
    *,
    recursive: bool = False,
    include_hidden: bool = False,
    case_sensitive: bool = False,
    cancel_event: threading.Event | None = None,
    max_results: int | None = None,
) -> SearchResult:
    """Search filenames inside a specified folder.

    By default, searches only the immediate contents of `folder`.
    Recursive search runs only when `recursive=True` is explicitly passed,
    and respects `cancel_event` and inaccessible directory boundaries.
    """
    root = folder if isinstance(folder, Path) else Path(folder)
    result = SearchResult(root=root, query=query, recursive=recursive)

    try:
        if not root.exists():
            result.errors.append("Search folder does not exist.")
            return result
        if not root.is_dir():
            result.errors.append("Search target is not a folder.")
            return result
    except (PermissionError, OSError) as exc:
        result.errors.append(str(exc) or "Cannot access search folder.")
        return result

    needle = query if case_sensitive else query.casefold()
    if recursive and not needle.strip():
        return result

    queue: deque[Path] = deque([root])
    matches: list[FileEntry] = []

    while queue:
        if cancel_event is not None and cancel_event.is_set():
            result.cancelled = True
            break

        current_dir = queue.popleft()
        try:
            with os.scandir(current_dir) as scanner:
                for item in scanner:
                    if cancel_event is not None and cancel_event.is_set():
                        result.cancelled = True
                        break

                    try:
                        entry = build_file_entry(item)
                    except (PermissionError, OSError):
                        continue

                    if not include_hidden and entry.is_hidden:
                        continue

                    haystack = entry.name if case_sensitive else entry.name.casefold()
                    if needle in haystack:
                        matches.append(entry)
                        if max_results is not None and len(matches) >= max_results:
                            result.matches = matches
                            return result

                    if (
                        recursive
                        and entry.is_dir
                        and not entry.is_symlink
                        and not entry.is_junction
                        and not entry.is_reparse_point
                    ):
                        queue.append(entry.path)
        except PermissionError:
            result.skipped_dirs += 1
            result.errors.append(f"Permission denied: {current_dir}")
        except OSError as exc:
            result.skipped_dirs += 1
            result.errors.append(f"Cannot read {current_dir}: {exc}")

        if result.cancelled:
            break

    result.matches = matches
    return result
