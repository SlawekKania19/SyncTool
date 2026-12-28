from __future__ import annotations

import json
import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from sync_engine import SyncError, SyncResult, sync_folders


def _profiles_path() -> Path:
    app_data = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return app_data / "SyncTool" / "profiles.json"


class SyncToolApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("SyncTool - synchronizacja folderów")
        self.root.geometry("760x420")
        self.root.minsize(650, 380)

        self.source_var = tk.StringVar()
        self.destination_var = tk.StringVar()
        self.profile_name_var = tk.StringVar()
        self.profile_var = tk.StringVar()
        self.delete_extras_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Wybierz foldery do synchronizacji.")
        self.profiles_file = _profiles_path()
        self.profiles: list[dict[str, str]] = []
        self.profiles_writable = True

        self._build_ui()
        self._load_profiles()

    def _build_ui(self) -> None:
        frame = ttk.Frame(self.root, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="Zapisane pary folderów:").grid(row=0, column=0, sticky="w", pady=(0, 5))
        self.profile_combo = ttk.Combobox(frame, textvariable=self.profile_var, state="readonly")
        self.profile_combo.grid(row=0, column=1, sticky="ew", padx=(8, 8), pady=(0, 5))
        self.profile_combo.bind("<<ComboboxSelected>>", self._select_profile)
        self.delete_profile_button = ttk.Button(frame, text="Usuń zestaw", command=self._delete_profile)
        self.delete_profile_button.grid(row=0, column=2, sticky="ew", pady=(0, 5))

        ttk.Label(frame, text="Folder A (źródło / master):").grid(row=1, column=0, sticky="w", pady=7)
        ttk.Entry(frame, textvariable=self.source_var).grid(row=1, column=1, sticky="ew", padx=8, pady=7)
        ttk.Button(frame, text="Przeglądaj...", command=self._browse_source).grid(row=1, column=2, sticky="ew", pady=7)

        ttk.Label(frame, text="Folder B (kopia / slave):").grid(row=2, column=0, sticky="w", pady=7)
        ttk.Entry(frame, textvariable=self.destination_var).grid(row=2, column=1, sticky="ew", padx=8, pady=7)
        ttk.Button(frame, text="Przeglądaj...", command=self._browse_destination).grid(row=2, column=2, sticky="ew", pady=7)

        ttk.Label(frame, text="Nazwa zestawu:").grid(row=3, column=0, sticky="w", pady=7)
        ttk.Entry(frame, textvariable=self.profile_name_var).grid(row=3, column=1, sticky="ew", padx=8, pady=7)
        self.save_profile_button = ttk.Button(frame, text="Zapisz parę", command=self._save_profile)
        self.save_profile_button.grid(row=3, column=2, sticky="ew", pady=7)

        ttk.Checkbutton(
            frame,
            text="Usuwaj z B pliki i foldery, których nie ma w A (zalecane)",
            variable=self.delete_extras_var,
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(12, 8))

        ttk.Label(
            frame,
            text="Synchronizacja kopiuje tylko nowe lub zmienione pliki i zachowuje ich daty modyfikacji.",
            wraplength=700,
        ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(0, 14))

        self.sync_button = ttk.Button(frame, text="Synchronizuj teraz", command=self._start_sync)
        self.sync_button.grid(row=6, column=0, columnspan=3, sticky="ew", ipady=5)

        ttk.Separator(frame).grid(row=7, column=0, columnspan=3, sticky="ew", pady=12)
        self.progress_bar = ttk.Progressbar(frame, mode="indeterminate")
        self.progress_bar.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        ttk.Label(frame, textvariable=self.status_var, wraplength=700).grid(
            row=9, column=0, columnspan=3, sticky="w"
        )

    def _load_profiles(self) -> None:
        if not self.profiles_file.exists():
            return
        try:
            data = json.loads(self.profiles_file.read_text(encoding="utf-8"))
            if not isinstance(data, list) or any(
                not isinstance(item, dict)
                or not isinstance(item.get("name"), str)
                or not isinstance(item.get("source"), str)
                or not isinstance(item.get("destination"), str)
                for item in data
            ):
                raise ValueError("Nieprawidłowy format listy zapisanych zestawów.")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            self.profiles_writable = False
            self.save_profile_button.configure(state="disabled")
            self.delete_profile_button.configure(state="disabled")
            messagebox.showerror(
                "Błąd zapisanych zestawów",
                f"Nie udało się odczytać listy zapisanych par folderów:\n{exc}\n\n"
                "Synchronizacja pozostaje dostępna, ale zapisywanie zestawów jest wyłączone.",
                parent=self.root,
            )
            return
        self.profiles = data
        self.profile_combo.configure(values=[item["name"] for item in self.profiles])

    def _persist_profiles(self) -> None:
        self.profiles_file.parent.mkdir(parents=True, exist_ok=True)
        temporary_file = self.profiles_file.with_suffix(".tmp")
        temporary_file.write_text(
            json.dumps(self.profiles, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary_file.replace(self.profiles_file)

    def _browse_source(self) -> None:
        selected = filedialog.askdirectory(parent=self.root, title="Wybierz folder źródłowy A")
        if selected:
            self.source_var.set(selected)

    def _browse_destination(self) -> None:
        selected = filedialog.askdirectory(parent=self.root, title="Wybierz folder docelowy B")
        if selected:
            self.destination_var.set(selected)

    def _select_profile(self, _event: tk.Event[tk.Misc] | None = None) -> None:
        selected = self.profile_var.get()
        profile = next((item for item in self.profiles if item["name"] == selected), None)
        if profile:
            self.profile_name_var.set(profile["name"])
            self.source_var.set(profile["source"])
            self.destination_var.set(profile["destination"])

    def _save_profile(self) -> None:
        if not self.profiles_writable:
            return
        name = self.profile_name_var.get().strip()
        source = self.source_var.get().strip()
        destination = self.destination_var.get().strip()
        if not name or not source or not destination:
            messagebox.showwarning(
                "Brak danych",
                "Podaj nazwę zestawu oraz wybierz foldery A i B.",
                parent=self.root,
            )
            return

        profile = {"name": name, "source": source, "destination": destination}
        existing_index = next(
            (index for index, item in enumerate(self.profiles) if item["name"].casefold() == name.casefold()),
            None,
        )
        previous_profiles = self.profiles
        updated_profiles = list(self.profiles)
        if existing_index is None:
            updated_profiles.append(profile)
        else:
            updated_profiles[existing_index] = profile
        self.profiles = updated_profiles
        try:
            self._persist_profiles()
        except OSError as exc:
            self.profiles = previous_profiles
            messagebox.showerror("Błąd zapisu", f"Nie udało się zapisać zestawu:\n{exc}", parent=self.root)
            return
        self.profile_combo.configure(values=[item["name"] for item in self.profiles])
        self.profile_var.set(name)
        self.status_var.set(f"Zapisano zestaw „{name}”.")

    def _delete_profile(self) -> None:
        if not self.profiles_writable:
            return
        selected = self.profile_var.get()
        if not selected:
            return
        previous_profiles = self.profiles
        self.profiles = [item for item in self.profiles if item["name"] != selected]
        try:
            self._persist_profiles()
        except OSError as exc:
            self.profiles = previous_profiles
            messagebox.showerror("Błąd zapisu", f"Nie udało się zaktualizować listy zestawów:\n{exc}", parent=self.root)
            return
        self.profile_combo.configure(values=[item["name"] for item in self.profiles])
        self.profile_var.set("")
        self.profile_name_var.set("")
        self.status_var.set(f"Usunięto zestaw „{selected}”.")

    def _start_sync(self) -> None:
        source = self.source_var.get().strip()
        destination = self.destination_var.get().strip()
        if not source or not destination:
            messagebox.showwarning("Brak folderów", "Wybierz folder źródłowy A i docelowy B.", parent=self.root)
            return

        delete_extras = self.delete_extras_var.get()
        detail = (
            "Pliki i foldery znajdujące się tylko w B zostaną usunięte."
            if delete_extras
            else "Elementy znajdujące się tylko w B pozostaną bez zmian."
        )
        if not messagebox.askyesno(
            "Potwierdź synchronizację",
            f"Czy zsynchronizować folder B z folderem A?\n\nA: {source}\nB: {destination}\n\n{detail}",
            parent=self.root,
        ):
            return

        self.sync_button.configure(state="disabled")
        self.status_var.set("Rozpoczynanie synchronizacji...")
        self.progress_bar.start(10)
        worker = threading.Thread(
            target=self._sync_worker,
            args=(source, destination, delete_extras),
            daemon=True,
        )
        worker.start()

    def _sync_worker(self, source: str, destination: str, delete_extras: bool) -> None:
        try:
            result = sync_folders(
                source,
                destination,
                delete_extras=delete_extras,
                progress=lambda text: self.root.after(0, self.status_var.set, text),
            )
        except (SyncError, OSError, RuntimeError) as exc:
            self.root.after(0, self._sync_failed, str(exc))
            return
        self.root.after(0, self._sync_finished, result)

    def _sync_failed(self, error: str) -> None:
        self.sync_button.configure(state="normal")
        self.progress_bar.stop()
        last_progress = self.status_var.get()
        if last_progress and last_progress != "Rozpoczynanie synchronizacji...":
            error += f"\n\nOstatni etap: {last_progress}"
        self.status_var.set("Synchronizacja nie została zakończona.")
        messagebox.showerror("Błąd synchronizacji", error, parent=self.root)

    def _sync_finished(self, result: SyncResult) -> None:
        self.sync_button.configure(state="normal")
        self.progress_bar.stop()
        summary = (
            f"Skopiowane/zmienione pliki: {result.copied}\n"
            f"Bez zmian: {result.unchanged}\n"
            f"Usunięte pliki: {result.deleted_files}\n"
            f"Usunięte foldery: {result.deleted_directories}"
        )
        if result.skipped_access_denied:
            summary += (
                "\n\nPominięte ścieżki bez dostępu "
                "(ich zawartość w B nie została usunięta):\n"
                + "\n".join(result.skipped_access_denied)
            )
        self.status_var.set("Synchronizacja zakończona. " + summary.replace("\n", " | "))
        messagebox.showinfo("Synchronizacja zakończona", summary, parent=self.root)


def main() -> None:
    root = tk.Tk()
    SyncToolApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
