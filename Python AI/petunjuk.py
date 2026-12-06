from dataclasses import dataclass
import re

TOPICS: tuple[str, ...] = ("umum", "aplikasi", "file", "izin", "voice")

PETUNJUK_TOPIK: dict[str, str] = {
    "umum": (
        "Panduan Singkat Asisten Desktop:\n"
        "- Aplikasi: cukup ketik 'buka kalkulator', 'tutup chrome', atau"
        " 'uninstall vlc'.\n"
        "- File & Folder: bisa membuat folder/file, membuka atau membaca"
        " isi file, mencari file, memindahkan file, atau menghapus file.\n"
        "- Izin Folder: klik tombol 'Izin File' di atas dan centang folder"
        " yang boleh diakses asisten.\n"
        "- Mode Suara: klik 'Always Voice' di bawah jika ingin memberi"
        " perintah dengan suara."
    ),
    "aplikasi": (
        "Cara Mengatur Aplikasi:\n"
        "- Membuka aplikasi: ketik 'buka kalkulator' atau 'buka chrome'.\n"
        "- Menutup aplikasi: ketik 'tutup chrome' atau 'tutup notepad'.\n"
        "- Menghapus software (uninstall): ketik 'uninstall vlc', lalu balas"
        " 'ya' untuk melanjutkan atau 'batal' untuk membatalkan.\n"
        "- Aplikasi baru belum muncul? Klik tombol 'Refresh Apps' di bagian"
        " atas."
    ),
    "file": (
        "Cara Mengelola File & Folder:\n"
        "1. Klik 'Izin File' dulu lalu centang folder yang boleh dipakai"
        " asisten (isi di dalamnya ikut diizinkan).\n"
        "2. Buat folder/file: ketik 'buat folder Catatan' atau 'buat file"
        " todo.txt isi: ceklis'.\n"
        "3. Buka atau baca isi file: ketik 'buka file catatan.txt' atau"
        " 'baca file catatan.txt' (bisa file teks, PDF, Word, Excel,"
        " PowerPoint, dan ZIP).\n"
        "4. Cari file: ketik 'cari pdf laporan di downloads'.\n"
        "5. Pindah file: ketik 'pindah file catatan.txt ke <nama folder>'.\n"
        "6. Hapus file: ketik 'hapus file catatan.txt' (file akan masuk ke"
        " Recycle Bin)."
    ),
    "izin": (
        "Cara Mengatur Izin Folder:\n"
        "- Demi keamanan komputer Anda, asisten hanya boleh melihat atau"
        " mengubah file di folder yang sudah Anda izinkan.\n"
        "- Klik tombol 'Izin File' di atas, centang folder pada daftar atau"
        " tekan '+ Pilih Folder', lalu klik 'Simpan Izin'."
    ),
    "voice": (
        "Cara Pakai Perintah Suara (Always Voice):\n"
        "- Klik 'Always Voice: OFF' di bagian bawah sampai berubah menjadi"
        " 'Always Voice: ON'.\n"
        "- Ucapkan perintah dengan jelas dalam bahasa Indonesia, misalnya"
        " 'buka kalkulator', 'tutup chrome', atau 'baca file catatan'.\n"
        "- Saat Always Voice aktif, asisten hanya merespons perintah fitur"
        " atau jawaban 'ya' / 'batal'."
    ),
}

# Sinyal umum bahwa pengguna sedang meminta petunjuk, cara pakai, atau daftar fitur
_ASK_GUIDE_RE = re.compile(
    r"\b(?:"
    r"petunjuk|panduan|bantuan|help|tutor(?:ial)?|"
    r"fitur|kemampuan|perintah|menu|tombol|"
    r"(?:cara|gimana|bagaimana|gmn|bgmn)(?:\s+(?:pakai|pake|menggunakan|pakainya|atur|mengatur|ngatur|jalankan|menjalankan|kerja|bekerja|akses|mengakses))?|"
    r"(?:fungsi|kegunaan|guna|manfaat)(?:\s+(?:nya|dari|ini|fitur|tombol))?|"
    r"bisa\s+(?:apa|ngapain)(?:\s+saja)?|"
    r"(?:apa|apaan)(?:\s+(?:saja|aja))?\s+(?:yg|yang)\s+(?:bisa|dapat|tersedia|ada|dimiliki)|"
    r"(?:memiliki|punya|ada)\s+fitur"
    r")\b",
    flags=re.IGNORECASE,
)

# Abaikan pertanyaan teknis/kode/debug agar tidak terpotong oleh panduan fitur
_EXCLUDE_RE = re.compile(
    r"\b(?:"
    r"jelaskan\s+kode|review\s+kode|kenapa\s+error|penyebab\s+error|debug|analisis\s+kode|"
    r"cara\s+memperbaiki\s+bug|kode\s+python"
    r")\b",
    flags=re.IGNORECASE,
)

# Input singkat yang langsung merujuk pada bantuan atau nama topik
_SHORT_GUIDE_RE = re.compile(
    r"^(?:petunjuk|panduan|bantuan|help|fitur|perintah|izin(?:\s*file)?|always[\s\-]*voice)$",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class TopicRule:
  """Aturan pencocokan kata kunci untuk satu topik petunjuk."""

  topic: str
  pattern: re.Pattern[str]


# Urutan dari topik spesifik ke topik umum
_TOPIC_RULES: tuple[TopicRule, ...] = (
    TopicRule(
        topic="voice",
        pattern=re.compile(
            r"\b(?:always[\s\-]*voice|voice|suara|mikrofon|mic|ngomong|bicara)\b",
            flags=re.IGNORECASE,
        ),
    ),
    TopicRule(
        topic="izin",
        pattern=re.compile(
            r"\b(?:izin(?:\s+file|\s+folder|\s+akses)?|perizinan|permission|hak\s+akses|akses\s+ditolak|whitelist)\b",
            flags=re.IGNORECASE,
        ),
    ),
    TopicRule(
        topic="file",
        pattern=re.compile(
            r"\b(?:file|berkas|dokumen|folder|direktori|path|hapus(?:\s+file)?|pindah(?:kan)?(?:\s+file)?|baca(?:\s+file)?|buka(?:\s+file)?|buat(?:\s+file|\s+folder)?|cari(?:\s+file)?|recycle[\s\-]*bin|sampah)\b",
            flags=re.IGNORECASE,
        ),
    ),
    TopicRule(
        topic="aplikasi",
        pattern=re.compile(
            r"\b(?:aplikasi|apl|app|software|program|buka(?:\s+app|\s+aplikasi)?|tutup(?:\s+app|\s+aplikasi)?|uninstall|copot|refresh[\s\-]*apps)\b",
            flags=re.IGNORECASE,
        ),
    ),
    TopicRule(
        topic="umum",
        pattern=re.compile(
            r"\b(?:petunjuk|panduan|bantuan|help|fitur|kemampuan|perintah|asisten|bot|semua\s+fitur|daftar\s+perintah)\b",
            flags=re.IGNORECASE,
        ),
    ),
)


def _match_topic(cleaned_text: str) -> str:
  """Menentukan topik petunjuk terbaik berdasarkan teks yang sudah dinormalkan."""
  for rule in _TOPIC_RULES:
    if rule.pattern.search(cleaned_text):
      return rule.topic
  return "umum"


def get_petunjuk(topik: str = "umum") -> str:
  """Mengambil teks petunjuk berdasarkan nama topik dengan fallback aman ke 'umum'."""
  return PETUNJUK_TOPIK.get(topik, PETUNJUK_TOPIK["umum"])


def cari_petunjuk(teks: str) -> str | None:
  """Mengembalikan teks petunjuk instan jika teks meminta bantuan atau topik panduan."""
  if not isinstance(teks, str):
    return None

  cleaned = re.sub(r"\s+", " ", teks.strip().lower())
  if not cleaned or _EXCLUDE_RE.search(cleaned):
    return None

  if _ASK_GUIDE_RE.search(cleaned) or _SHORT_GUIDE_RE.fullmatch(cleaned):
    return get_petunjuk(_match_topic(cleaned))

  return None