from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, NoReturn


ProgressCallback = Callable[[str], None]


class SyncError(Exception):
    """Raised when the requested folders cannot be synchronized safely."""


@dataclass(frozen=True)
class SyncResult:
    copied: int
    unchanged: int
    deleted_files: int
    deleted_directories: int
    skipped_access_denied: tuple[str, ...] = ()


def _raise_io_error(action: str, path: Path, exc: OSError) -> NoReturn:
    raise SyncError(f"Nie można {action}:\n{path}\n\n{exc}") from exc


def _scan(root: Path) -> tuple[dict[str, Path], dict[str, Path], dict[str, str]]:
    files: dict[str, Path] = {}
    directories: dict[str, Path] = {}
    inaccessible: dict[str, str] = {}
    pending = [root]

    while pending:
        directory = pending.pop()
        try:
            entries = list(os.scandir(directory))
        except PermissionError as exc:
            if directory == root:
                raise SyncError(f"Nie można odczytać folderu:\n{directory}\n\n{exc}") from exc
            relative = str(directory.relative_to(root))
            inaccessible[os.path.normcase(relative)] = relative
            continue
        except OSError as exc:
            raise SyncError(f"Nie można odczytać folderu:\n{directory}\n\n{exc}") from exc

        for entry in entries:
            path = Path(entry.path)
            relative = path.relative_to(root)
            relative_text = str(relative)
            key = os.path.normcase(relative_text)
            try:
                if entry.is_symlink():
                    raise SyncError(f"Dowiązania symboliczne nie są obsługiwane:\n{path}")
                if entry.is_dir(follow_symlinks=False):
                    directories[key] = path
                    pending.append(path)
                elif entry.is_file(follow_symlinks=False):
                    files[key] = path
                else:
                    raise SyncError(f"Nieobsługiwany typ elementu:\n{path}")
            except PermissionError:
                inaccessible[key] = relative_text
            except OSError as exc:
                raise SyncError(f"Nie można sprawdzić elementu:\n{path}\n\n{exc}") from exc

    return files, directories, inaccessible


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _intersects_inaccessible(key: str, inaccessible: set[str]) -> bool:
    return any(
        key == blocked
        or key.startswith(blocked + os.sep)
        or blocked.startswith(key + os.sep)
        for blocked in inaccessible
    )


def sync_folders(
    source: str | Path,
    destination: str | Path,
    *,
    delete_extras: bool = True,
    progress: ProgressCallback | None = None,
) -> SyncResult:
    try:
        source_path = Path(source).expanduser().resolve()
    except OSError as exc:
        _raise_io_error("ustalić ścieżki źródłowej", Path(source), exc)
    try:
        destination_path = Path(destination).expanduser().resolve()
    except OSError as exc:
        _raise_io_error("ustalić ścieżki docelowej", Path(destination), exc)

    if not source_path.is_dir():
        raise SyncError(f"Folder źródłowy nie istnieje lub nie jest folderem:\n{source_path}")
    if source_path == destination_path or _is_within(source_path, destination_path) or _is_within(
        destination_path, source_path
    ):
        raise SyncError("Foldery źródłowy i docelowy nie mogą być takie same ani zawierać jeden drugiego.")

    destination_needs_scan = destination_path.exists()
    if progress:
        progress(
            "Skanowanie folderów źródłowego i docelowego..."
            if destination_needs_scan
            else "Skanowanie folderu źródłowego..."
        )

    if destination_needs_scan:
        if not destination_path.is_dir():
            raise SyncError(f"Folder docelowy nie jest folderem:\n{destination_path}")
        with ThreadPoolExecutor(max_workers=2) as executor:
            source_future = executor.submit(_scan, source_path)
            destination_future = executor.submit(_scan, destination_path)
            source_files, source_directories, source_inaccessible = source_future.result()
            destination_files, destination_directories, destination_inaccessible = destination_future.result()
    else:
        source_files, source_directories, source_inaccessible = _scan(source_path)
        destination_files, destination_directories = {}, {}
        destination_inaccessible = {}

    if destination_path.exists():
        if not destination_path.is_dir():
            raise SyncError(f"Folder docelowy nie jest folderem:\n{destination_path}")
    inaccessible = set(source_inaccessible) | set(destination_inaccessible)

    conflicts = [
        (key, destination_files[key])
        for key in source_directories.keys() & destination_files.keys()
        if not _intersects_inaccessible(key, inaccessible)
    ]
    conflicting_directories = [
        (key, destination_directories[key])
        for key in source_files.keys() & destination_directories.keys()
        if not _intersects_inaccessible(key, inaccessible)
    ]
    if (conflicts or conflicting_directories) and not delete_extras:
        conflict_path = (conflicts + conflicting_directories)[0][1]
        raise SyncError(
            "Nie można zsynchronizować elementów o różnych typach, gdy usuwanie jest wyłączone:\n"
            f"{conflict_path}"
        )
    inaccessible_conflicts = [
        (key, destination_files[key])
        for key in source_directories.keys() & destination_files.keys()
        if _intersects_inaccessible(key, inaccessible)
    ] + [
        (key, destination_directories[key])
        for key in source_files.keys() & destination_directories.keys()
        if _intersects_inaccessible(key, inaccessible)
    ]
    if inaccessible_conflicts:
        raise SyncError(
            "Nie można bezpiecznie zsynchronizować elementu sąsiadującego z pominiętą ścieżką:\n"
            f"{inaccessible_conflicts[0][1]}"
        )

    eligible_source_files = [
        (key, path) for key, path in source_files.items()
        if not _intersects_inaccessible(key, inaccessible)
    ]
    if progress:
        progress(
            f"Przygotowywanie folderu docelowego... "
            f"Plików do sprawdzenia: {len(eligible_source_files)}."
        )
    try:
        destination_path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        _raise_io_error("przygotować folder docelowy", destination_path, exc)

    deleted_files = 0
    deleted_directories = 0

    # Resolve file/directory name conflicts before creating or copying source entries.
    for _key, path in conflicts:
        try:
            path.unlink()
        except OSError as exc:
            _raise_io_error("usunąć plik powodujący konflikt", path, exc)
        deleted_files += 1
    for key, path in sorted(conflicting_directories, key=lambda item: len(item[1].parts), reverse=True):
        prefix = key + os.sep
        deleted_files += sum(
            1 for item_key in destination_files
            if item_key == key or item_key.startswith(prefix)
        )
        deleted_directories += sum(
            1 for item_key in destination_directories
            if item_key == key or item_key.startswith(prefix)
        )
        try:
            shutil.rmtree(path)
        except OSError as exc:
            _raise_io_error("usunąć folder powodujący konflikt", path, exc)

    for key in sorted(source_directories, key=lambda item: (item.count(os.sep), item)):
        if any(key == blocked or key.startswith(blocked + os.sep) for blocked in inaccessible):
            continue
        target_directory = destination_path / source_directories[key].relative_to(source_path)
        try:
            target_directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            _raise_io_error("utworzyć folder docelowy", target_directory, exc)

    copied = 0
    unchanged = 0
    for index, (key, source_file) in enumerate(sorted(eligible_source_files)):
        target_file = destination_path / source_file.relative_to(source_path)
        total = len(eligible_source_files)
        update_progress = total <= 100 or index == 0 or (index + 1) % 100 == 0 or index + 1 == total
        if progress and update_progress:
            processed = index if total <= 100 else index + 1
            percent = processed * 100 // total
            progress(
                f"Pliki: {processed}/{total} ({percent}%) | "
                f"skopiowano: {copied}, bez zmian: {unchanged} | "
                f"teraz: {source_file.name}"
            )
        try:
            target_exists = key in destination_files
            source_stat = source_file.stat()
            target_stat = target_file.stat() if target_exists else None
        except OSError as exc:
            raise SyncError(
                f"Nie można sprawdzić pliku podczas synchronizacji:\n"
                f"A: {source_file}\nB: {target_file}\n\n{exc}"
            ) from exc
        if target_stat is not None:
            if source_stat.st_size == target_stat.st_size and source_stat.st_mtime_ns == target_stat.st_mtime_ns:
                unchanged += 1
                continue
        try:
            target_file.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            _raise_io_error("utworzyć folder dla pliku docelowego", target_file.parent, exc)
        try:
            shutil.copy2(source_file, target_file)
        except OSError as exc:
            raise SyncError(
                f"Nie można skopiować pliku:\n"
                f"A: {source_file}\nB: {target_file}\n\n{exc}"
            ) from exc
        copied += 1

    if progress:
        if eligible_source_files:
            total = len(eligible_source_files)
            progress(
                f"Pliki: {total}/{total} (100%) | "
                f"skopiowano: {copied}, bez zmian: {unchanged}."
            )
        else:
            progress("Brak dostępnych plików do synchronizacji.")

    if delete_extras:
        if progress:
            progress("Usuwanie elementów, których nie ma w folderze źródłowym...")
        for key, path in destination_files.items():
            if (
                key not in source_files
                and key not in source_directories
                and not _intersects_inaccessible(key, inaccessible)
            ):
                if path.exists():
                    try:
                        path.unlink()
                    except OSError as exc:
                        _raise_io_error("usunąć nadmiarowy plik", path, exc)
                    deleted_files += 1

        extra_directories = [
            path for key, path in destination_directories.items()
            if (
                key not in source_directories
                and key not in source_files
                and not _intersects_inaccessible(key, inaccessible)
            )
        ]
        for path in sorted(extra_directories, key=lambda item: len(item.parts), reverse=True):
            if path.exists():
                try:
                    path.rmdir()
                except OSError as exc:
                    _raise_io_error("usunąć pusty folder docelowy", path, exc)
                deleted_directories += 1

    if progress:
        progress("Synchronizacja zakończona.")
    skipped = tuple(
        [f"A: {source_inaccessible[key]}" for key in sorted(source_inaccessible)]
        + [f"B: {destination_inaccessible[key]}" for key in sorted(destination_inaccessible)]
    )
    return SyncResult(copied, unchanged, deleted_files, deleted_directories, skipped)
