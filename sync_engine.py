from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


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
    source_path = Path(source).expanduser().resolve()
    destination_path = Path(destination).expanduser().resolve()

    if not source_path.is_dir():
        raise SyncError(f"Folder źródłowy nie istnieje lub nie jest folderem:\n{source_path}")
    if source_path == destination_path or _is_within(source_path, destination_path) or _is_within(
        destination_path, source_path
    ):
        raise SyncError("Foldery źródłowy i docelowy nie mogą być takie same ani zawierać jeden drugiego.")

    if progress:
        progress("Skanowanie folderu źródłowego...")
    source_files, source_directories, source_inaccessible = _scan(source_path)
    if destination_path.exists():
        if not destination_path.is_dir():
            raise SyncError(f"Folder docelowy nie jest folderem:\n{destination_path}")
        if progress:
            progress("Skanowanie folderu docelowego...")
        destination_files, destination_directories, destination_inaccessible = _scan(destination_path)
    else:
        destination_files, destination_directories = {}, {}
        destination_inaccessible = {}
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
    destination_path.mkdir(parents=True, exist_ok=True)

    deleted_files = 0
    deleted_directories = 0

    # Resolve file/directory name conflicts before creating or copying source entries.
    for _key, path in conflicts:
        path.unlink()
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
        shutil.rmtree(path)

    for key in sorted(source_directories, key=lambda item: (item.count(os.sep), item)):
        if any(key == blocked or key.startswith(blocked + os.sep) for blocked in inaccessible):
            continue
        target_directory = destination_path / source_directories[key].relative_to(source_path)
        target_directory.mkdir(parents=True, exist_ok=True)

    copied = 0
    unchanged = 0
    for index, (key, source_file) in enumerate(sorted(eligible_source_files)):
        target_file = destination_path / source_file.relative_to(source_path)
        if progress:
            total = len(eligible_source_files)
            percent = index * 100 // total
            progress(
                f"Pliki: {index}/{total} ({percent}%) | "
                f"skopiowano: {copied}, bez zmian: {unchanged} | "
                f"teraz: {source_file.name}"
            )
        if target_file.is_file():
            source_stat = source_file.stat()
            target_stat = target_file.stat()
            if source_stat.st_size == target_stat.st_size and source_stat.st_mtime_ns == target_stat.st_mtime_ns:
                unchanged += 1
                continue
        target_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_file, target_file)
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
                    path.unlink()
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
                path.rmdir()
                deleted_directories += 1

    if progress:
        progress("Synchronizacja zakończona.")
    skipped = tuple(
        [f"A: {source_inaccessible[key]}" for key in sorted(source_inaccessible)]
        + [f"B: {destination_inaccessible[key]}" for key in sorted(destination_inaccessible)]
    )
    return SyncResult(copied, unchanged, deleted_files, deleted_directories, skipped)
