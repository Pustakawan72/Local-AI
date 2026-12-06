from functools import lru_cache
import json
from pathlib import Path
import string
import threading
from tkinter import filedialog
import customtkinter as ctk
import os
from pathlib import Path

APP_DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "LocalAIAssistant"
APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_FILE = APP_DATA_DIR / "allowed_targets.json"

ALLOWED_FILE = Path(__file__).with_name("allowed_targets.json")

SKIP_DIRS: frozenset[str] = frozenset({
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "$recycle.bin",
    "$sysreset",
    "$windows.~ws",
    "$winreagent",
    "recovery",
    "system volume information",
    ".venv",
    "venv",
    "__pycache__",
    ".git",
    "node_modules",
    "appdata",
})

PAGE_SIZE = 70
DEFAULT_MAX_DEPTH = 2
DEFAULT_MAX_FOLDERS = 250
RESOLVE_CACHE_SIZE = 2048


@lru_cache(maxsize=RESOLVE_CACHE_SIZE)
def _resolve_cached(path_str: str) -> str:
  """Menyelesaikan path absolut dengan cache agar pemanggilan berulang cepat."""
  return str(Path(path_str).resolve())


def load_allowed_paths() -> set[str]:
  """Memuat daftar path folder/target yang diizinkan dari file JSON."""
  if not ALLOWED_FILE.exists():
    return set()
  try:
    data = json.loads(ALLOWED_FILE.read_text(encoding="utf-8"))
    if isinstance(data, list):
      return {_resolve_cached(str(p)) for p in data if str(p).strip()}
  except (OSError, json.JSONDecodeError, TypeError, ValueError):
    pass
  return set()


def save_allowed_paths(paths: set[str]) -> None:
  """Menyimpan daftar path terurut ke file konfigurasi JSON."""
  sorted_list = sorted({_resolve_cached(p) for p in paths if str(p).strip()})
  ALLOWED_FILE.write_text(
      json.dumps(sorted_list, indent=2, ensure_ascii=False), encoding="utf-8"
  )


def get_available_drives() -> list[Path]:
  """Mengembalikan daftar drive huruf (A:..Z:) yang tersedia dan dapat diakses."""
  drives: list[Path] = []
  for letter in string.ascii_uppercase:
    drive_path = Path(f"{letter}:/")
    try:
      if drive_path.exists() and drive_path.is_dir():
        drives.append(drive_path)
    except OSError:
      continue
  return drives


def _collect_subfolders_from_root(
    root: Path,
    max_depth: int,
    max_folders: int,
    seen: set[str],
    found: list[str],
) -> None:
  """Melakukan traversal BFS terbatas kedalaman untuk mengambil subfolder unik."""
  try:
    if not root.exists() or not root.is_dir():
      return
  except OSError:
    return

  queue: list[tuple[Path, int]] = [(root, 0)]
  while queue and len(found) < max_folders:
    current_dir, depth = queue.pop(0)
    if depth >= max_depth:
      continue

    try:
      children = list(current_dir.iterdir())
    except (PermissionError, OSError):
      continue

    for child in children:
      try:
        if not child.is_dir():
          continue
        if child.name.lower() in SKIP_DIRS:
          continue
        resolved = _resolve_cached(str(child))
      except OSError:
        continue

      if resolved not in seen:
        seen.add(resolved)
        found.append(resolved)
        if len(found) >= max_folders:
          return

      queue.append((child, depth + 1))


def scan_folders_only(
    roots: list[Path] | None = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_folders: int = DEFAULT_MAX_FOLDERS,
) -> list[str]:
  """Memindai daftar FOLDER saja (bukan file) agar ringkas; file di dalamnya otomatis ter-cover."""
  target_roots = roots if roots is not None else get_available_drives()
  found: list[str] = []
  seen: set[str] = set()

  for root in target_roots:
    if len(found) >= max_folders:
      break
    _collect_subfolders_from_root(
        root=root,
        max_depth=max_depth,
        max_folders=max_folders,
        seen=seen,
        found=found,
    )

  return found


def is_path_allowed(target_path: str | Path, allowed_paths: set[str]) -> bool:
  """True jika target_path adalah folder yang diizinkan atau berada di dalam folder yang diizinkan."""
  if not allowed_paths:
    return False
  try:
    target = Path(_resolve_cached(str(target_path)))
  except (OSError, TypeError, ValueError):
    return False

  allowed_roots = tuple(
      Path(_resolve_cached(p)) for p in allowed_paths if str(p).strip()
  )
  return any(
      target == root or root in target.parents for root in allowed_roots
  )


class PermissionPickerWindow(ctk.CTkToplevel):
  """Jendela pemilih FOLDER yang diizinkan (otomatis mencakup semua file & sub-folder di dalamnya)."""

  def __init__(self, master, current_allowed: set[str], on_save_callback):
    super().__init__(master)
    self.title("Pilih Folder Izin Eksekusi AI")
    self.geometry("680x450")
    self.grab_set()

    self.on_save_callback = on_save_callback
    self.vars: dict[str, ctk.BooleanVar] = {}
    self.checkboxes: list[tuple[str, ctk.CTkCheckBox]] = []
    self._all_folders: list[str] = []
    self._visible_limit: int = PAGE_SIZE
    self.load_more_btn: ctk.CTkButton | None = None

    self._selected_set: set[str] = {
        _resolve_cached(p) for p in current_allowed if p.strip()
    }

    self._build_ui()
    self._start_scan()

  def _build_ui(self) -> None:
    self.grid_columnconfigure(0, weight=1)
    self.grid_rowconfigure(1, weight=1)

    top_bar = ctk.CTkFrame(self, fg_color="transparent")
    top_bar.grid(row=0, column=0, padx=14, pady=(14, 8), sticky="ew")
    top_bar.grid_columnconfigure(0, weight=1)

    self.search_entry = ctk.CTkEntry(
        top_bar, placeholder_text="Cari nama folder..."
    )
    self.search_entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")
    self.search_entry.bind("<KeyRelease>", lambda _e: self._on_filter_change())

    self.add_folder_btn = ctk.CTkButton(
        top_bar,
        text="+ Pilih Folder",
        width=115,
        command=self._pick_custom_folder,
    )
    self.add_folder_btn.grid(row=0, column=1, padx=(0, 8))

    self.rescan_btn = ctk.CTkButton(
        top_bar, text="Scan Ulang", width=100, command=self._start_scan
    )
    self.rescan_btn.grid(row=0, column=2)

    self.scroll_frame = ctk.CTkScrollableFrame(self)
    self.scroll_frame.grid(row=1, column=0, padx=14, pady=6, sticky="nsew")
    self.scroll_frame.grid_columnconfigure(0, weight=1)

    self.status_label = ctk.CTkLabel(
        self.scroll_frame, text="Memindai daftar folder..."
    )
    self.status_label.grid(row=0, column=0, pady=12)

    bottom_bar = ctk.CTkFrame(self, fg_color="transparent")
    bottom_bar.grid(row=2, column=0, padx=14, pady=(6, 14), sticky="ew")

    info_lbl = ctk.CTkLabel(
        bottom_bar,
        text=(
            "Mencentang folder otomatis mengizinkan seluruh file & sub-folder di"
            " dalamnya."
        ),
        text_color="gray70",
        font=ctk.CTkFont(size=12),
    )
    info_lbl.pack(side="left")

    self.save_btn = ctk.CTkButton(
        bottom_bar,
        text="Simpan Izin",
        width=120,
        command=self._save_selection,
    )
    self.save_btn.pack(side="right")

  def _clear_scroll_items(self) -> None:
    """Membersihkan seluruh widget dan state checkbox di area scroll (DRY)."""
    for widget in self.scroll_frame.winfo_children():
      widget.destroy()
    self.vars.clear()
    self.checkboxes.clear()
    self.load_more_btn = None

  def _show_scroll_message(self, message: str) -> None:
    self._clear_scroll_items()
    self.status_label = ctk.CTkLabel(self.scroll_frame, text=message)
    self.status_label.grid(row=0, column=0, pady=12)
    self.scroll_frame.update_idletasks()

  def _sync_current_checks(self) -> None:
    """Menyimpan status centang checkbox yang sedang tampil ke _selected_set."""
    for folder_str, var in self.vars.items():
      if var.get():
        self._selected_set.add(folder_str)
      else:
        self._selected_set.discard(folder_str)

  def _rerender_from_limit(self, new_limit: int) -> None:
    """Menyinkronkan centang lalu merender ulang daftar dengan batas tampil baru (DRY)."""
    self._sync_current_checks()
    self._visible_limit = new_limit
    self._render_visible_folders()

  def _pick_custom_folder(self) -> None:
    self._sync_current_checks()
    chosen = filedialog.askdirectory(
        parent=self, title="Pilih Folder yang Diizinkan"
    )
    if not chosen:
      return
    resolved = _resolve_cached(chosen)
    self._selected_set.add(resolved)
    if resolved not in self._all_folders:
      self._all_folders.insert(0, resolved)
    self._render_visible_folders()

  def _start_scan(self) -> None:
    self._sync_current_checks()
    self.rescan_btn.configure(state="disabled")
    self._show_scroll_message("Memindai daftar folder...")

    def _worker() -> None:
      folders = scan_folders_only()
      self.after(0, lambda: self._populate_folders(folders))

    threading.Thread(target=_worker, daemon=True).start()

  def _populate_folders(self, folders: list[str]) -> None:
    self._visible_limit = PAGE_SIZE
    self._all_folders = list(dict.fromkeys(list(self._selected_set) + folders))
    self._render_visible_folders()
    self.rescan_btn.configure(state="normal")

  def _render_folder_checkboxes(self, shown: list[str]) -> None:
    for idx, folder_str in enumerate(shown):
      var = ctk.BooleanVar(value=(folder_str in self._selected_set))
      cb = ctk.CTkCheckBox(
          self.scroll_frame,
          text=folder_str,
          variable=var,
          font=ctk.CTkFont(size=13),
      )
      cb.grid(row=idx, column=0, padx=6, pady=4, sticky="w")
      self.vars[folder_str] = var
      self.checkboxes.append((folder_str, cb))

  def _render_load_more_button(self, remaining: int, row_index: int) -> None:
    if remaining <= 0:
      return
    self.load_more_btn = ctk.CTkButton(
        self.scroll_frame,
        text=f"Tampilkan Lebih Banyak (+{remaining} folder)",
        height=32,
        command=self._show_more,
    )
    self.load_more_btn.grid(
        row=row_index, column=0, padx=6, pady=(10, 6), sticky="w"
    )

  def _render_visible_folders(self) -> None:
    self._clear_scroll_items()

    query = self.search_entry.get().strip().lower()
    filtered = [
        f for f in self._all_folders if not query or query in f.lower()
    ]
    if not filtered:
      self._show_scroll_message("Tidak ada folder yang cocok.")
      return

    shown = filtered[: self._visible_limit]
    self._render_folder_checkboxes(shown)
    self._render_load_more_button(
        remaining=len(filtered) - self._visible_limit,
        row_index=len(shown),
    )
    self.scroll_frame.update_idletasks()

  def _show_more(self) -> None:
    self._rerender_from_limit(self._visible_limit + PAGE_SIZE)

  def _on_filter_change(self) -> None:
    self._rerender_from_limit(PAGE_SIZE)

  def _save_selection(self) -> None:
    self._sync_current_checks()
    save_allowed_paths(self._selected_set)
    self.on_save_callback(set(self._selected_set))
    self.destroy()