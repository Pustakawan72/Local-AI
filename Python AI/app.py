import importlib
import json
import os
import re
import socket
import sys
import threading
from pathlib import Path
import customtkinter as ctk
import ollama
from ollama_manager import ensure_model_ready
from tkinter import messagebox
from ollama_manager import (
    SetupCancelledError,
    cleanup_incomplete_downloads,
    ensure_model_ready,
)

CURRENT_DIR = Path(__file__).resolve().parent
if str(CURRENT_DIR) not in sys.path:
  sys.path.insert(0, str(CURRENT_DIR))


def _import_local_module(module_name: str):
  """Mengimpor modul lokal baik dari root maupun dari package Setting (DRY)."""
  for candidate in (module_name, f"Setting.{module_name}"):
    try:
      return importlib.import_module(candidate)
    except ImportError:
      continue
  raise ImportError(f"Modul '{module_name}' tidak ditemukan.")


def get_resource_path(relative_path: str) -> str:
  base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
  return os.path.join(base_path, relative_path)


try:
  _petunjuk_mod = _import_local_module("petunjuk")
  PETUNJUK_TOPIK = _petunjuk_mod.PETUNJUK_TOPIK
  cari_petunjuk = _petunjuk_mod.cari_petunjuk
except ImportError:
  PETUNJUK_TOPIK = {
      "umum": (
          "Panduan Singkat:\n"
          "- Aplikasi: 'buka <nama>', 'tutup <nama>', 'uninstall <nama>'\n"
          "- File: 'buat folder/file', 'buka/baca/hapus/pindah file', 'cari'\n"
          "- Klik 'Izin File' untuk memilih folder yang diizinkan."
      )
  }

  def cari_petunjuk(_teks: str) -> str | None:
    return None


_app_launcher = _import_local_module("app_launcher")
_file_manager = _import_local_module("file_manager")
_permission_manager = _import_local_module("permission_manager")
_voice_engine = _import_local_module("voice_engine")

close_app_by_name = _app_launcher.close_app_by_name
execute_uninstall_target = _app_launcher.execute_uninstall_target
extract_app_query = _app_launcher.extract_app_query
extract_close_app_query = _app_launcher.extract_close_app_query
extract_uninstall_query = _app_launcher.extract_uninstall_query
normalize_ai_app_target = _app_launcher.normalize_ai_app_target
open_app_by_name = _app_launcher.open_app_by_name
prepare_uninstall_request = _app_launcher.prepare_uninstall_request
scan_installed_apps = _app_launcher.scan_installed_apps
scan_installed_software = _app_launcher.scan_installed_software

execute_file_command = _file_manager.execute_file_command
extract_file_command = _file_manager.extract_file_command

PermissionPickerWindow = _permission_manager.PermissionPickerWindow
is_path_allowed = _permission_manager.is_path_allowed
load_allowed_paths = _permission_manager.load_allowed_paths

listen_loop = _voice_engine.listen_loop

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

OLLAMA_HOST = "127.0.0.1"
OLLAMA_PORT = 11434
CHAT_SEPARATOR = "\n\n" + "-" * 40 + "\n\n"

CONFIRM_WORDS = frozenset(
    {"ya", "iya", "y", "yes", "ok", "oke", "konfirmasi", "lanjut"}
)
CANCEL_WORDS = frozenset({"tidak", "nggak", "gak", "batal", "cancel", "no"})

CHAT_PREFIXES = (
    "siapa",
    "apa ",
    "apa?",
    "bagaimana",
    "gimana",
    "kenapa",
    "mengapa",
    "kapan",
    "dimana",
    "di mana",
    "halo",
    "hai",
    "hi",
    "bisa apa",
    "bisa ngapain",
)
ACTION_HINTS = (
    "buka",
    "bukain",
    "nyalain",
    "jalankan",
    "tutup",
    "tutupin",
    "matikan",
    "close",
    "kill",
    "uninstall",
    "hapus software",
)

SYSTEM_PROMPT = (
    "Kamu adalah asisten AI desktop lokal (Llama 3.2) yang ringkas, jujur,"
    " dan akurat. Kemampuan utama yang tersedia di aplikasi ini:\n"
    "1. Membuka, menutup, dan meng-uninstall aplikasi di Windows (misalnya:"
    " 'buka kalkulator', 'tutup chrome', 'uninstall vlc').\n"
    "2. Mengelola file dan folder yang sudah diizinkan lewat tombol 'Izin"
    " File' (buat folder/file, baca isi file, buka file, cari file, hapus"
    " file, dan pindahkan file ke folder tujuan).\n"
    "3. Mode 'Always Voice' untuk menjalankan perintah lewat suara.\n"
    "4. Menjawab pertanyaan, berdiskusi, dan membahas isi file yang sudah"
    " dibaca.\n"
    "Jangan mengklaim fitur yang tidak ada di aplikasi ini, dan jelaskan"
    " dengan singkat jika ada batas izin atau hak akses."
)


def _is_ollama_running(
    host: str = OLLAMA_HOST, port: int = OLLAMA_PORT
) -> bool:
  """Pengecekan cepat apakah port Ollama aktif tanpa memblokir perintah lokal."""
  try:
    with socket.create_connection((host, port), timeout=1.0):
      return True
  except OSError:
    return False


def _extract_json_object(raw_text: str) -> dict | None:
  """Mengambil objek JSON pertama dari teks respons LLM secara aman."""
  text = re.sub(
      r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE
  ).strip()
  for candidate in (text, (re.search(r"\{[\s\S]*\}", text) or [None])[0]):
    if not candidate:
      continue
    try:
      parsed = json.loads(candidate)
      if isinstance(parsed, dict):
        return parsed
    except Exception:
      continue
  return None


class AssistantService:
  """Mengelola state aplikasi, izin akses, dan komunikasi dengan Ollama."""

  def __init__(self, model_name: str = "llama3.2:1b"):
    self.model_name = model_name
    self._messages_lock = threading.Lock()
    self._apps_lock = threading.Lock()
    self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    self.allowed_paths: set[str] = load_allowed_paths()
    self.pending_uninstall: dict | None = None
    self.software_catalog: dict[str, dict[str, str]] = {}
    self.installed_apps: dict[str, str] = {}

  def reset_messages(self):
    self.pending_uninstall = None
    with self._messages_lock:
      self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

  def append_file_context(self, content: str):
    with self._messages_lock:
      self.messages.extend([
          {
              "role": "user",
              "content": (
                  "Berikut isi file yang baru saja saya baca:\n"
                  f"{content}\n\nSimpan konteks file ini jika saya"
                  " bertanya tentang isinya."
              ),
          },
          {
              "role": "assistant",
              "content": "Baik, isi file sudah saya terima dan siap dibahas.",
          },
      ])

  def refresh_apps(self) -> int:
    catalog = scan_installed_software()
    apps = scan_installed_apps()
    with self._apps_lock:
      self.software_catalog = catalog
      self.installed_apps = apps
    return len(catalog)

  def get_apps_snapshot(
      self,
  ) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    with self._apps_lock:
      if not self.software_catalog:
        self.software_catalog = scan_installed_software()
      if not self.installed_apps:
        self.installed_apps = scan_installed_apps()
      return dict(self.software_catalog), dict(self.installed_apps)

  def check_file_permission(
      self, action: str, params: dict
  ) -> tuple[bool, str]:
    if not self.allowed_paths:
      return (
          False,
          "Belum ada file/folder yang diizinkan. Klik tombol 'Izin File' di"
          " atas terlebih dahulu.",
      )

    if action in ("open_file", "delete_file"):
      return True, ""

    for key in ("path", "src", "root"):
      raw_val = params.get(key)
      if not raw_val:
        continue
      val = str(raw_val).strip().strip("\"'")
      is_relative_src = (
          action == "move_item"
          and key == "src"
          and "/" not in val
          and "\\" not in val
          and not Path(val).is_absolute()
      )
      if not is_relative_src and not is_path_allowed(val, self.allowed_paths):
        return (
            False,
            f"Akses ditolak: '{raw_val}' belum diizinkan di menu 'Izin File'.",
        )

    if action == "move_item" and params.get("dst"):
      if not is_path_allowed(params["dst"], self.allowed_paths):
        return (
            False,
            f"Akses tujuan ditolak: '{params['dst']}' belum diizinkan di menu"
            " 'Izin File'.",
        )

    return True, ""

  def format_status_reply(self, ok: bool, raw_status: str) -> str:
    clean_status = raw_status.strip()
    if not _is_ollama_running():
      return clean_status

    status_label = "Berhasil" if ok else "Gagal / Peringatan"
    prompt = (
        "Ubah pesan status berikut menjadi 1 kalimat bahasa Indonesia yang"
        " sopan dan singkat.\n"
        "ATURAN KETAT:\n"
        "- WAJIB mempertahankan seluruh angka, jumlah, dan nama aplikasi/path"
        " persis seperti aslinya.\n"
        "- DILARANG mengubah angka menjadi kata umum atau mengarang"
        " informasi tambahan.\n"
        "- Balas HANYA dengan 1 kalimat hasil akhir.\n\n"
        f"Status ({status_label}): {clean_status}"
    )
    try:
      resp = ollama.chat(
          model=self.model_name,
          messages=[{"role": "user", "content": prompt}],
          options={
              "num_predict": 60,
              "temperature": 0.0,
              "repeat_penalty": 1.2,
              "stop": ["\n", "---"],
          },
          stream=False,
      )
      reply = resp.get("message", {}).get("content", "").strip()
      if not reply:
        return clean_status

      orig_numbers = re.findall(r"\d+", clean_status)
      if orig_numbers and not all(num in reply for num in orig_numbers):
        return clean_status
      return reply
    except Exception:
      return clean_status

  def classify_intent(self, user_text: str) -> tuple[str, str]:
    lower = user_text.strip().lower()
    if lower.startswith(CHAT_PREFIXES) and not any(
        h in lower for h in ACTION_HINTS
    ):
      return "chat", ""

    if not _is_ollama_running():
      return "chat", ""

    prompt = (
        "Klasifikasikan pesan pengguna ke salah satu intent berikut:\n"
        "- open_app: perintah membuka/menjalankan aplikasi\n"
        "- close_app: perintah menutup/menghentikan aplikasi yang berjalan\n"
        "- uninstall_app: perintah meng-uninstall/menghapus software\n"
        "- chat: obrolan, pertanyaan, atau bukan perintah kontrol aplikasi\n\n"
        "Balas HANYA dengan JSON valid tanpa teks lain:\n"
        '{"intent": "chat", "target": ""}\n'
        "Isi 'target' dengan nama singkat aplikasi (kosong jika intent='chat').\n\n"
        f"Pesan: {user_text!r}"
    )
    try:
      resp = ollama.chat(
          model=self.model_name,
          messages=[{"role": "user", "content": prompt}],
          options={"num_predict": 80, "temperature": 0},
          stream=False,
      )
      data = _extract_json_object(resp.get("message", {}).get("content", ""))
      if not data:
        return "chat", ""

      intent = str(data.get("intent", "chat")).strip().lower()
      target = normalize_ai_app_target(data.get("target")) or ""
      if intent in ("open_app", "close_app", "uninstall_app") and target:
        return intent, target
      return "chat", ""
    except Exception:
      return "chat", ""

  def stream_chat(self, user_text: str):
    """Generator token untuk chat streaming agar logika LLM terpisah dari UI."""
    with self._messages_lock:
      self.messages.append({"role": "user", "content": user_text})
      payload_messages = list(self.messages)

    full_reply = []
    stream = ollama.chat(
        model=self.model_name,
        messages=payload_messages,
        options={
            "num_predict": 256,
            "temperature": 0.4,
            "repeat_penalty": 1.2,
        },
        stream=True,
    )
    for chunk in stream:
      token = chunk["message"]["content"]
      full_reply.append(token)
      yield token

    with self._messages_lock:
      self.messages.append({"role": "assistant", "content": "".join(full_reply)})

class LlamaDesktopApp(ctk.CTk):
  """Antarmuka pengguna desktop untuk Local AI Assistant."""

  def __init__(self):
    super().__init__()
    self.service = AssistantService()
    self._is_ready = False
    self._setup_cancel_event: threading.Event | None = None
    self._setup_thread: threading.Thread | None = None

    self.title("Local AI Assistant")
    self.geometry("800x580")
    self.minsize(580, 440)

    self.always_voice_active = False
    self._always_voice_stop: threading.Event | None = None

    self._build_ui()
    self._build_setup_gate()
    self._start_ai_setup()
    self.protocol("WM_DELETE_WINDOW", self._on_close)

  def _build_ui(self):
    self.grid_columnconfigure(0, weight=1)
    self.grid_rowconfigure(1, weight=1)

    # Header Bar
    self.header = ctk.CTkFrame(self, height=48, corner_radius=0)
    self.header.grid(row=0, column=0, sticky="ew")

    self.title_label = ctk.CTkLabel(
        self.header,
        text="Local AI Assistant (Llama 3.2)",
        font=ctk.CTkFont(size=15, weight="bold"),
    )
    self.title_label.pack(side="left", padx=16, pady=10)

    header_buttons = [
        ("Reset Chat", 90, (6, 16), self.reset_chat),
        ("Refresh Apps", 105, 6, lambda: self.refresh_apps(silent=False)),
        ("Izin File", 90, 6, self.open_permission_picker),
        ("Petunjuk", 90, 6, self.show_guide),
    ]
    for text, width, padx, cmd in header_buttons:
      btn = ctk.CTkButton(
          self.header,
          text=text,
          width=width,
          height=28,
          fg_color="transparent",
          border_width=1,
          command=cmd,
      )
      btn.pack(side="right", padx=padx, pady=10)

    # Area Riwayat Chat
    self.chat_box = ctk.CTkTextbox(
        self, wrap="word", font=ctk.CTkFont(size=14), state="disabled"
    )
    self.chat_box.grid(row=1, column=0, padx=16, pady=(12, 8), sticky="nsew")

    # Area Input Bawah
    self.input_frame = ctk.CTkFrame(self, fg_color="transparent")
    self.input_frame.grid(row=2, column=0, padx=16, pady=(0, 16), sticky="ew")
    self.input_frame.grid_columnconfigure(0, weight=1)

    self.entry = ctk.CTkEntry(
        self.input_frame,
        placeholder_text=(
            "Ketik perintah/pesan atau aktifkan Always Voice (buka kalkulator,"
            " tutup chrome, uninstall vlc)..."
        ),
        height=40,
        font=ctk.CTkFont(size=14),
    )
    self.entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")
    self.entry.bind("<Return>", lambda _event: self.send_message())

    self.always_voice_btn = ctk.CTkButton(
        self.input_frame,
        text="Always Voice: OFF",
        width=136,
        height=40,
        fg_color="#2b2b2b",
        hover_color="#3a3a3a",
        command=self.toggle_always_voice,
    )
    self.always_voice_btn.grid(row=0, column=1, padx=(0, 8))

    self.send_btn = ctk.CTkButton(
        self.input_frame,
        text="Kirim",
        width=90,
        height=40,
        command=self.send_message,
    )
    self.send_btn.grid(row=0, column=2)

  # --- Layar Penghalang Sebelum Ollama & Model Terpasang ---
  def _build_setup_gate(self):
    self.setup_overlay = ctk.CTkFrame(self, corner_radius=0)
    self.setup_overlay.place(relx=0, rely=0, relwidth=1, relheight=1)

    card = ctk.CTkFrame(self.setup_overlay, corner_radius=12, border_width=1)
    card.place(relx=0.5, rely=0.5, anchor="center")

    ctk.CTkLabel(
        card,
        text="Menyiapkan Local AI Assistant",
        font=ctk.CTkFont(size=18, weight="bold"),
    ).pack(padx=36, pady=(28, 6))

    ctk.CTkLabel(
        card,
        text=(
            "Aplikasi akan otomatis terbuka setelah Ollama Runtime\n"
            f"terpasang dan model {self.service.model_name} selesai diunduh."
        ),
        font=ctk.CTkFont(size=13),
        text_color="#b0b0b0",
    ).pack(padx=36, pady=(0, 20))

    self.setup_stage_lbl = ctk.CTkLabel(
        card,
        text="Memeriksa komponen sistem...",
        font=ctk.CTkFont(size=14, weight="bold"),
    )
    self.setup_stage_lbl.pack(padx=36, pady=(0, 10))

    self.setup_progress = ctk.CTkProgressBar(card, width=420, height=16)
    self.setup_progress.pack(padx=36, pady=(0, 10))
    self.setup_progress.configure(mode="indeterminate")
    self.setup_progress.start()

    self.setup_detail_lbl = ctk.CTkLabel(
        card,
        text="Mohon tunggu...",
        font=ctk.CTkFont(size=12),
        text_color="#cccccc",
    )
    self.setup_detail_lbl.pack(padx=36, pady=(0, 18))

    # Frame Tombol Aksi (Batalkan / Coba Lagi / Tutup)
    self.setup_btn_frame = ctk.CTkFrame(card, fg_color="transparent")
    self.setup_btn_frame.pack(pady=(0, 24))

    self.setup_cancel_btn = ctk.CTkButton(
        self.setup_btn_frame,
        text="Batalkan",
        width=130,
        height=34,
        fg_color="#8b2626",
        hover_color="#a83232",
        command=self._cancel_ai_setup,
    )

    self.setup_retry_btn = ctk.CTkButton(
        self.setup_btn_frame,
        text="Coba Lagi",
        width=130,
        height=34,
        command=self._start_ai_setup,
    )

    self.setup_close_btn = ctk.CTkButton(
        self.setup_btn_frame,
        text="Tutup",
        width=110,
        height=34,
        fg_color="#3a3a3a",
        hover_color="#4d4d4d",
        command=self._on_close,
    )

  def _update_setup_ui(self, stage: str, detail: str, pct: float | None):
    if self._setup_cancel_event is not None and self._setup_cancel_event.is_set():
      return
    self.setup_stage_lbl.configure(text=stage)
    self.setup_detail_lbl.configure(text=detail)

    if pct is None:
      if self.setup_progress.cget("mode") != "indeterminate":
        self.setup_progress.configure(mode="indeterminate")
        self.setup_progress.start()
    else:
      if self.setup_progress.cget("mode") != "determinate":
        self.setup_progress.stop()
        self.setup_progress.configure(mode="determinate")
      self.setup_progress.set(max(0.0, min(1.0, pct / 100.0)))

  def _unlock_main_app(self):
    self._is_ready = True
    self.setup_progress.stop()
    self.setup_overlay.place_forget()
    self.refresh_apps(silent=True)
    self.entry.focus()

  def _show_setup_cancelled(self):
    self.setup_progress.stop()
    self.setup_progress.configure(mode="determinate")
    self.setup_progress.set(0)
    self.setup_stage_lbl.configure(text="Unduhan Dibatalkan")
    self.setup_detail_lbl.configure(
        text="Unduhan yang belum selesai telah dihapus dari sistem."
    )
    self.setup_cancel_btn.pack_forget()
    self.setup_retry_btn.pack(side="left", padx=6)
    self.setup_close_btn.pack(side="left", padx=6)

  def _show_setup_error(self, error_msg: str):
    self.setup_progress.stop()
    self.setup_progress.configure(mode="determinate")
    self.setup_progress.set(0)
    self.setup_stage_lbl.configure(text="Gagal Menyiapkan AI Backend")
    self.setup_detail_lbl.configure(
        text=f"{error_msg}\nPastikan koneksi internet aktif lalu klik Coba Lagi."
    )
    self.setup_cancel_btn.pack_forget()
    self.setup_retry_btn.pack(side="left", padx=6)
    self.setup_close_btn.pack(side="left", padx=6)

  def _cancel_ai_setup(self):
    if self._setup_cancel_event is None or self._setup_cancel_event.is_set():
      return
    self._setup_cancel_event.set()
    self.setup_cancel_btn.configure(state="disabled", text="Membatalkan...")
    self.setup_stage_lbl.configure(text="Membatalkan Unduhan...")
    self.setup_detail_lbl.configure(
        text="Menghentikan koneksi dan menghapus file unduhan yang belum selesai..."
    )

  def _start_ai_setup(self):
    self._is_ready = False
    cancel_event = threading.Event()
    self._setup_cancel_event = cancel_event

    self.setup_retry_btn.pack_forget()
    self.setup_close_btn.pack_forget()
    self.setup_cancel_btn.configure(state="normal", text="Batalkan")
    self.setup_cancel_btn.pack(side="left", padx=6)

    self._update_setup_ui(
        "Memeriksa komponen sistem...",
        "Mengecek instalasi Ollama dan model Llama 3.2...",
        None,
    )

    def _worker():
      try:
        ensure_model_ready(
            progress_callback=lambda s, d, p: self.after(
                0, self._update_setup_ui, s, d, p
            ),
            cancel_event=cancel_event,
        )
        if not cancel_event.is_set():
          self.after(0, self._unlock_main_app)
      except SetupCancelledError:
        self.after(0, self._show_setup_cancelled)
      except Exception as e:
        if cancel_event.is_set():
          self.after(0, self._show_setup_cancelled)
        else:
          self.after(0, self._show_setup_error, str(e))

    self._setup_thread = threading.Thread(target=_worker, daemon=True)
    self._setup_thread.start()

  # --- Helper Tampilan Chat ---
  def append_text(self, text: str):
    self.chat_box.configure(state="normal")
    self.chat_box.insert("end", text)
    self.chat_box.see("end")
    self.chat_box.configure(state="disabled")

  def _append_user_message(self, text: str):
    self.append_text(f"Anda:\n{text}\n\n")

  def _append_assistant_block(self, text: str):
    self.append_text(f"Assistant:\n{text}{CHAT_SEPARATOR}")

  def _reply_as_assistant(self, ok: bool, raw_status: str):
    def _generate():
      reply = self.service.format_status_reply(ok, raw_status)
      self.after(0, lambda: self._append_assistant_block(reply))

    threading.Thread(target=_generate, daemon=True).start()

  # --- Aksi Kontrol UI ---

  def _on_close(self):
    if not self._is_ready:
      sedang_berjalan = (
          self._setup_cancel_event is not None
          and not self._setup_cancel_event.is_set()
      )
      if sedang_berjalan:
        yakin = messagebox.askyesno(
            "Batalkan & Tutup Aplikasi",
            "Proses unduhan/instalasi komponen AI belum selesai.\n"
            "Jika ditutup sekarang, unduhan yang belum selesai akan dibatalkan dan dihapus.\n\n"
            "Tetap tutup aplikasi?",
        )
        if not yakin:
          return

        self._cancel_ai_setup()

        def _cleanup_and_exit():
          if self._setup_thread is not None:
            self._setup_thread.join(timeout=2.5)
          cleanup_incomplete_downloads(self.service.model_name)
          self.after(0, self.destroy)

        threading.Thread(target=_cleanup_and_exit, daemon=True).start()
        return

    self._stop_always_voice(log_status=False)
    self.destroy()

  def refresh_apps(self, silent: bool = False):
    def _scan():
      total = self.service.refresh_apps()
      if not silent:
        msg = f"Daftar perangkat lunak diperbarui ({total} software terdeteksi)."
        self.after(0, lambda m=msg: self._append_assistant_block(m))

    threading.Thread(target=_scan, daemon=True).start()

  def open_permission_picker(self):
    if not self._is_ready:
      return
    PermissionPickerWindow(
        self,
        current_allowed=self.service.allowed_paths,
        on_save_callback=self._on_permissions_updated,
    )

  def _on_permissions_updated(self, new_allowed: set[str]):
    self.service.allowed_paths = new_allowed
    self._reply_as_assistant(
        True,
        f"Izin akses diperbarui ({len(new_allowed)} item diizinkan).",
    )

  def show_guide(self):
    if not self._is_ready:
      return
    panduan = PETUNJUK_TOPIK.get("umum", "Panduan belum tersedia.")
    self.append_text(f"[System] {panduan}{CHAT_SEPARATOR}")

  def reset_chat(self):
    if not self._is_ready:
      return
    self.service.reset_messages()
    self.chat_box.configure(state="normal")
    self.chat_box.delete("1.0", "end")
    self.chat_box.configure(state="disabled")

  def _start_always_voice(self):
    if not self._is_ready or self.always_voice_active:
      return
    self.always_voice_active = True
    self._always_voice_stop = threading.Event()
    self.always_voice_btn.configure(
        text="Always Voice: ON", fg_color="#1f6aa5", hover_color="#144870"
    )

    self.append_text(
        "[System] Always Voice AKTIF di tampilan utama (hanya menanggapi"
        " perintah fitur).\n\n"
    )

    threading.Thread(
        target=listen_loop,
        kwargs={
            "stop_event": self._always_voice_stop,
            "on_transcript": lambda txt: self.after(
                0,
                lambda t=txt: self.process_command(t, from_always_voice=True),
            ),
            "language": "id-ID",
            "chunk_duration": 3.5,
            "energy_threshold": 450.0,
            "on_error": lambda err: self.after(
                0, lambda e=err: self.append_text(f"[Warning] {e}\n\n")
            ),
        },
        daemon=True,
    ).start()

  def _stop_always_voice(self, log_status: bool = True):
    if not self.always_voice_active:
      return
    self.always_voice_active = False
    if self._always_voice_stop is not None:
      self._always_voice_stop.set()
    self._always_voice_stop = None
    self.always_voice_btn.configure(
        text="Always Voice: OFF", fg_color="#2b2b2b", hover_color="#3a3a3a"
    )

  def toggle_always_voice(self):
    if not self._is_ready:
      return
    if self.always_voice_active:
      self._stop_always_voice(log_status=True)
    else:
      self._start_always_voice()

  def send_message(self):
    if not self._is_ready:
      return
    user_text = self.entry.get().strip()
    if not user_text:
      return
    self.entry.delete(0, "end")
    self.process_command(user_text, from_always_voice=False)

  # --- Pemrosesan Perintah ---
  def _handle_pending_uninstall(
      self, user_text: str, from_always_voice: bool
  ) -> str:
    if self.service.pending_uninstall is None:
      return "none"

    lower = user_text.strip().lower()
    if lower in CONFIRM_WORDS:
      data = self.service.pending_uninstall
      self.service.pending_uninstall = None
      self._append_user_message(user_text)

      def _run_uninst():
        ok, msg = execute_uninstall_target(data["uninstall_cmd"])
        self._reply_as_assistant(ok, msg)
        if ok:
          self.refresh_apps(silent=True)

      threading.Thread(target=_run_uninst, daemon=True).start()
      return "handled"

    if lower in CANCEL_WORDS:
      self.service.pending_uninstall = None
      self._append_user_message(user_text)
      self._reply_as_assistant(True, "Proses uninstall dibatalkan.")
      return "handled"

    if from_always_voice:
      return "ignored"

    self.service.pending_uninstall = None
    return "none"

  def _handle_file_command(
      self, user_text: str, action: str, params: dict
  ):
    self._append_user_message(user_text)
    allowed, deny_msg = self.service.check_file_permission(action, params)
    if not allowed:
      self._reply_as_assistant(False, deny_msg)
      return

    ok, result_msg = execute_file_command(
        action, params, allowed_paths=self.service.allowed_paths
    )
    if ok and action == "read_file":
      self.service.append_file_context(result_msg)
      self._reply_as_assistant(
          True, "File berhasil dibaca dan siap untuk dibahas."
      )
      return

    self._reply_as_assistant(ok, result_msg)

  def _execute_app_intent(self, intent: str, query: str):
    catalog, apps = self.service.get_apps_snapshot()

    if intent == "open_app":
      ok, status_msg = open_app_by_name(query, apps)
      self._reply_as_assistant(ok, status_msg)
    elif intent == "close_app":
      ok, status_msg = close_app_by_name(query, catalog, apps)
      self._reply_as_assistant(ok, status_msg)
    elif intent == "uninstall_app":
      ok, prompt_msg, payload = prepare_uninstall_request(query, catalog)
      if ok and payload is not None:

        def _prompt_confirm():
          self.service.pending_uninstall = payload
          self._append_assistant_block(prompt_msg)

        self.after(0, _prompt_confirm)
      else:
        self._reply_as_assistant(False, prompt_msg)

  def _spawn_app_intent(self, user_text: str, intent: str, query: str):
    self._append_user_message(user_text)
    threading.Thread(
        target=lambda: self._execute_app_intent(intent, query),
        daemon=True,
    ).start()

  def process_command(self, user_text: str, from_always_voice: bool = False):
    if not self._is_ready:
      return
    cleaned_text = user_text.strip()
    if not cleaned_text:
      return

    if self._handle_pending_uninstall(cleaned_text, from_always_voice) in (
        "handled",
        "ignored",
    ):
      return

    file_cmd = extract_file_command(cleaned_text)
    if file_cmd is not None:
      self._handle_file_command(cleaned_text, *file_cmd)
      return

    app_extractors = (
        ("uninstall_app", extract_uninstall_query),
        ("close_app", extract_close_app_query),
        ("open_app", extract_app_query),
    )
    for intent, extractor in app_extractors:
      query = extractor(cleaned_text)
      if query is not None:
        self._spawn_app_intent(cleaned_text, intent, query)
        return

    if from_always_voice:
      return

    self.send_btn.configure(state="disabled")
    self._append_user_message(cleaned_text)

    def _fallback_or_chat():
      try:
        intent, ai_target = self.service.classify_intent(cleaned_text)
        if intent != "chat" and ai_target:
          self._execute_app_intent(intent, ai_target)
          return
        self._stream_chat_to_ui(cleaned_text)
      finally:
        self.after(0, lambda: self.send_btn.configure(state="normal"))

    threading.Thread(target=_fallback_or_chat, daemon=True).start()

  def _stream_chat_to_ui(self, user_text: str):
    self.after(0, lambda: self.append_text("Assistant:\n"))
    buffer: list[str] = []
    try:
      for token in self.service.stream_chat(user_text):
        buffer.append(token)
        if len(buffer) >= 4:
          chunk_text = "".join(buffer)
          buffer.clear()
          self.after(0, self.append_text, chunk_text)

      if buffer:
        self.after(0, self.append_text, "".join(buffer))
    except Exception as e:
      self.after(
          0,
          self.append_text,
          f"[Error: Gagal memproses respons Ollama ({self.service.model_name})."
          f" Detail: {e}]",
      )
    finally:
      self.after(0, lambda: self.append_text(CHAT_SEPARATOR))


if __name__ == "__main__":
  app = LlamaDesktopApp()
  app.mainloop()