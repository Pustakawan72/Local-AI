import glob
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request

OLLAMA_HOST = "http://127.0.0.1:11434"
OLLAMA_DOWNLOAD_URL = "https://ollama.com/download/OllamaSetup.exe"
MODEL_NAME = "llama3.2:1b"


class SetupCancelledError(Exception):
    """Exception khusus ketika pengguna membatalkan proses instalasi/unduhan."""


def _format_mb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def find_ollama_exe() -> str | None:
    ollama_cmd = shutil.which("ollama")
    if ollama_cmd:
        return ollama_cmd

    default_path = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")
    if os.path.exists(default_path):
        return default_path

    return None


def cleanup_incomplete_downloads(model_name: str = MODEL_NAME):
    """Menghapus sisa installer Ollama dan potongan unduhan model yang belum selesai."""
    # 1. Hapus installer sementara di folder Temp
    temp_installer = os.path.join(tempfile.gettempdir(), "OllamaSetup.exe")
    if os.path.exists(temp_installer):
        try:
            os.remove(temp_installer)
        except OSError:
            pass

    # 2. Hapus registrasi model jika sempat tercatat sebagian di Ollama
    try:
        payload = json.dumps({"model": model_name}).encode("utf-8")
        req = urllib.request.Request(
            f"{OLLAMA_HOST}/api/delete",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="DELETE",
        )
        with urllib.request.urlopen(req, timeout=3):
            pass
    except Exception:
        pass

    # 3. Hapus seluruh file potongan (-partial) di direktori blobs Ollama
    models_root = os.environ.get(
        "OLLAMA_MODELS", os.path.join(os.path.expanduser("~"), ".ollama", "models")
    )
    blobs_dir = os.path.join(models_root, "blobs")
    if os.path.isdir(blobs_dir):
        for _ in range(6):
            partial_files = glob.glob(os.path.join(blobs_dir, "*partial*"))
            if not partial_files:
                break
            for fpath in partial_files:
                try:
                    os.remove(fpath)
                except OSError:
                    pass
            time.sleep(0.3)


def _check_cancelled(cancel_event: threading.Event | None):
    if cancel_event is not None and cancel_event.is_set():
        raise SetupCancelledError("Proses dibatalkan oleh pengguna.")


def install_ollama_silently(
    progress_callback=None, cancel_event: threading.Event | None = None
):
    temp_installer = os.path.join(tempfile.gettempdir(), "OllamaSetup.exe")
    if os.path.exists(temp_installer):
        try:
            os.remove(temp_installer)
        except OSError:
            pass

    req = urllib.request.Request(
        OLLAMA_DOWNLOAD_URL,
        headers={"User-Agent": "Mozilla/5.0"},
    )

    try:
        with urllib.request.urlopen(req, timeout=20) as resp, open(
            temp_installer, "wb"
        ) as out_file:
            total_size = int(resp.headers.get("Content-Length", 0))
            downloaded = 0
            chunk_size = 65536

            while True:
                _check_cancelled(cancel_event)
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                out_file.write(chunk)
                downloaded += len(chunk)

                if progress_callback:
                    if total_size > 0:
                        pct = min(100.0, (downloaded / total_size) * 100)
                        detail = (
                            f"{pct:.1f}% ({_format_mb(downloaded)} /"
                            f" {_format_mb(total_size)})"
                        )
                        progress_callback(
                            "Tahap 1/2: Mengunduh Ollama Setup...", detail, pct
                        )
                    else:
                        progress_callback(
                            "Tahap 1/2: Mengunduh Ollama Setup...",
                            f"Terunduh {_format_mb(downloaded)}...",
                            None,
                        )

        _check_cancelled(cancel_event)
        if progress_callback:
            progress_callback(
                "Tahap 1/2: Memasang Ollama Runtime...",
                "Menjalankan instalasi otomatis di latar belakang, mohon tunggu...",
                None,
            )

        proc = subprocess.Popen(
            [temp_installer, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"]
        )
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise SetupCancelledError("Instalasi Ollama dibatalkan.")
            time.sleep(0.2)

        if proc.returncode != 0:
            raise RuntimeError(f"Installer Ollama keluar dengan kode {proc.returncode}.")
    finally:
        if os.path.exists(temp_installer):
            try:
                os.remove(temp_installer)
            except OSError:
                pass


def is_ollama_running() -> bool:
    try:
        with urllib.request.urlopen(f"{OLLAMA_HOST}/api/tags", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def ensure_ollama_server(
    progress_callback=None, cancel_event: threading.Event | None = None
):
    _check_cancelled(cancel_event)
    ollama_exe = find_ollama_exe()
    if not ollama_exe:
        install_ollama_silently(
            progress_callback=progress_callback, cancel_event=cancel_event
        )
        ollama_exe = find_ollama_exe()
        if not ollama_exe:
            raise RuntimeError("Instalasi Ollama gagal atau ollama.exe tidak ditemukan.")

    if is_ollama_running():
        return

    if progress_callback:
        progress_callback(
            "Menghubungkan Layanan Ollama...",
            "Menyalakan server lokal 127.0.0.1:11434...",
            None,
        )

    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.Popen(
        [ollama_exe, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
    )

    for _ in range(25):
        _check_cancelled(cancel_event)
        if is_ollama_running():
            return
        time.sleep(1)

    raise RuntimeError("Layanan Ollama gagal menyala dalam 25 detik.")


def is_model_installed(model_name: str = MODEL_NAME) -> bool:
    with urllib.request.urlopen(f"{OLLAMA_HOST}/api/tags", timeout=5) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name", "") for m in data.get("models", [])]
        return any(m == model_name or m.startswith(f"{model_name}:") for m in models)


def ensure_model_ready(
    progress_callback=None, cancel_event: threading.Event | None = None
):
    """
    Memastikan Ollama terinstal, aktif, dan model llama3.2:1b siap digunakan.
    Jika dibatalkan lewat cancel_event, otomatis membersihkan unduhan yang belum selesai.
    """
    try:
        ensure_ollama_server(
            progress_callback=progress_callback, cancel_event=cancel_event
        )

        if is_model_installed(MODEL_NAME):
            if progress_callback:
                progress_callback(
                    "Semua Komponen Siap", f"Model {MODEL_NAME} tersedia.", 100.0
                )
            return

        payload = json.dumps({"model": MODEL_NAME, "stream": True}).encode("utf-8")
        req = urllib.request.Request(
            f"{OLLAMA_HOST}/api/pull",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with urllib.request.urlopen(req, timeout=20) as resp:
            for raw_line in resp:
                _check_cancelled(cancel_event)
                line = raw_line.decode("utf-8").strip()
                if not line:
                    continue
                status_obj = json.loads(line)
                if status_obj.get("error"):
                    raise RuntimeError(
                        f"Gagal mengunduh model: {status_obj['error']}"
                    )

                if progress_callback:
                    total = status_obj.get("total", 0)
                    completed = status_obj.get("completed", 0)
                    status_text = status_obj.get("status", "Memproses...")

                    if total > 0:
                        pct = min(100.0, (completed / total) * 100)
                        detail = (
                            f"{pct:.1f}% ({_format_mb(completed)} /"
                            f" {_format_mb(total)}) — {status_text}"
                        )
                        progress_callback(
                            f"Tahap 2/2: Mengunduh Model {MODEL_NAME}...",
                            detail,
                            pct,
                        )
                    else:
                        progress_callback(
                            f"Tahap 2/2: Menyiapkan Model {MODEL_NAME}...",
                            status_text,
                            None,
                        )

        _check_cancelled(cancel_event)
        if not is_model_installed(MODEL_NAME):
            raise RuntimeError(
                f"Unduhan selesai, tetapi model {MODEL_NAME} belum terdeteksi."
            )

        if progress_callback:
            progress_callback(
                "Semua Komponen Siap",
                f"Model {MODEL_NAME} siap digunakan.",
                100.0,
            )

    except SetupCancelledError:
        cleanup_incomplete_downloads(MODEL_NAME)
        raise