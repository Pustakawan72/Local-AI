from collections.abc import Callable
from dataclasses import dataclass
import os
import sys
from pathlib import Path
import re
import shutil
import zipfile

try:
  from permission_manager import is_path_allowed, load_allowed_paths
except ImportError:
  from Setting.permission_manager import is_path_allowed, load_allowed_paths

try:
  from send2trash import send2trash
except ImportError:
  send2trash = None

TEXT_EXTENSIONS: frozenset[str] = frozenset({
    ".txt",
    ".md",
    ".py",
    ".js",
    ".ts",
    ".json",
    ".csv",
    ".log",
    ".html",
    ".css",
    ".yaml",
    ".yml",
})

NON_TEXT_EXTENSIONS: frozenset[str] = frozenset({
    ".pdf",
    ".docx",
    ".doc",
    ".rtf",
    ".odt",
    ".xlsx",
    ".xls",
    ".ods",
    ".pptx",
    ".ppt",
    ".odp",
    ".zip",
    ".rar",
    ".7z",
})

IGNORED_DIR_NAMES: frozenset[str] = frozenset(
    {"__pycache__", "node_modules", ".venv", "venv"}
)

ALIAS_ROOTS: dict[str, Callable[[Path], Path]] = {
    "desktop": lambda home: home / "Desktop",
    "downloads": lambda home: home / "Downloads",
    "download": lambda home: home / "Downloads",
    "unduhan": lambda home: home / "Downloads",
    "documents": lambda home: home / "Documents",
    "dokumen": lambda home: home / "Documents",
    "home": lambda home: home,
    "c": lambda _: Path("C:/"),
    "c:": lambda _: Path("C:/"),
    "local disk c": lambda _: Path("C:/"),
}

DRIVE_C_ALIASES: frozenset[str] = frozenset(
    {"local disk c", "local disk (c:)", "disk c", "drive c"}
)

TYPE_FILTER_MAP: dict[str, frozenset[str]] = {
    "pdf": frozenset({".pdf"}),
    "word": frozenset({".docx", ".doc"}),
    "docx": frozenset({".docx"}),
    "excel": frozenset({".xlsx", ".xls", ".csv"}),
    "xlsx": frozenset({".xlsx"}),
    "ppt": frozenset({".pptx", ".ppt"}),
    "pptx": frozenset({".pptx"}),
    "zip": frozenset({".zip", ".rar", ".7z"}),
    "teks": TEXT_EXTENSIONS,
    "txt": frozenset({".txt"}),
}

STRIP_PUNCT = " .!?\"'`“”‘’"
QUOTE_CHARS = "\"'"
DEFAULT_MAX_CHARS = 8000
DEFAULT_SEARCH_LIMIT = 20
DEFAULT_FILE_MATCH_LIMIT = 10

FILLER_PREFIX_RE = re.compile(
    r"^(?:(?:eh|oh|hmm|kak|bang|mas|mbak|min|ai|tolong|please|coba|bisa|dong|yuk|ayo)\s+)+",
    flags=re.IGNORECASE,
)

FILLER_SUFFIX_RE = re.compile(
    r"(?:\s+(?:dong|ya|yah|yuk|deh|kok|sih|please|sekarang|aja|saja|doang|dulu))+$",
    flags=re.IGNORECASE,
)


# --- Helper Umum & Validasi Izin ---
def _strip_quotes(value: str) -> str:
  return value.strip().strip(QUOTE_CHARS)


def _has_path_separator_or_drive(value: str) -> bool:
  """Mengecek apakah string mengandung pemisah direktori atau path absolut."""
  return "/" in value or "\\" in value or Path(value).is_absolute()

def get_resource_path(relative_path: str) -> str:
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)

def _is_ignored_relative_path(item: Path, root: Path) -> bool:
  """Menyaring file/folder tersembunyi atau direktori build/cache saat scan."""
  rel_parts = item.relative_to(root).parts
  return any(
      part.startswith(".") or part in IGNORED_DIR_NAMES for part in rel_parts
  )


def _clean_phrase(text: str) -> str:
  cleaned = re.sub(r"\s+", " ", text.strip()).strip(STRIP_PUNCT)
  for _ in range(3):
    prev = cleaned
    cleaned = FILLER_PREFIX_RE.sub("", cleaned).strip()
    cleaned = FILLER_SUFFIX_RE.sub("", cleaned).strip(STRIP_PUNCT)
    if cleaned == prev:
      break
  return cleaned


def _get_allowed_set(allowed_paths: set[str] | None = None) -> set[str]:
  """Mengambil daftar folder izin terbaru dari permission_manager.py."""
  return allowed_paths if allowed_paths is not None else load_allowed_paths()


def _require_allowed_paths(
    allowed_paths: set[str] | None = None,
    action_hint: str = "Buka menu 'Izin File' dan centang folder terlebih dahulu.",
) -> tuple[bool, set[str], str]:
  """Memastikan daftar folder izin tidak kosong."""
  allowed = _get_allowed_set(allowed_paths)
  if not allowed:
    return False, set(), f"Belum ada folder yang diizinkan. {action_hint}"
  return True, allowed, ""


def _ensure_permitted(
    target: Path, allowed_paths: set[str] | None = None
) -> tuple[bool, str]:
  """Memastikan target berada di dalam folder yang diizinkan di permission_manager."""
  ok_allowed, allowed, empty_msg = _require_allowed_paths(allowed_paths)
  if not ok_allowed:
    return False, empty_msg
  if not is_path_allowed(target, allowed):
    return (
        False,
        f"Akses ditolak: '{target}' tidak berada di dalam folder yang"
        " diizinkan pada 'Izin File'.",
    )
  return True, ""


def resolve_path(
    raw_path: str, allowed_paths: set[str] | None = None
) -> Path:
  """Mengubah path/alias menjadi Path absolut."""
  cleaned = _strip_quotes(raw_path)
  home = Path.home()

  normalized = cleaned.replace("\\", "/")
  lower = normalized.lower()

  if lower in DRIVE_C_ALIASES:
    return Path("C:/").resolve()
  if lower.startswith("local disk c/"):
    sub = normalized[len("local disk c/") :].lstrip("/")
    return (Path("C:/") / sub).resolve()

  for alias, resolver in ALIAS_ROOTS.items():
    root = resolver(home)
    if lower == alias:
      return root.resolve()
    if lower.startswith(f"{alias}/"):
      sub = normalized[len(alias) + 1 :].lstrip("/")
      return (root / sub).resolve()

  path_obj = Path(cleaned)
  if path_obj.is_absolute():
    return path_obj.resolve()

  allowed = _get_allowed_set(allowed_paths)
  first_seg = normalized.split("/", 1)[0].lower()
  for allowed_str in allowed:
    allowed_p = Path(allowed_str)
    if allowed_p.name.lower() == first_seg:
      rest = normalized[len(first_seg) :].lstrip("/")
      return (allowed_p / rest).resolve() if rest else allowed_p.resolve()

  if len(allowed) == 1:
    only_root = Path(next(iter(allowed)))
    return (only_root / cleaned.lstrip("/\\")).resolve()

  return (Path.cwd() / cleaned.lstrip("/\\")).resolve()


# --- Pencarian & Seleksi File---
def _collect_matches_from_root(
    root: Path,
    tokens: list[str],
    seen: set[str],
    exact_query: str | None = None,
    allowed_exts: frozenset[str] | None = None,
    max_items: int = 20,
) -> tuple[list[Path], list[Path]]:
  """Memindai satu root path secara aman dan mengembalikan (exact_matches, partial_matches)."""
  exact: list[Path] = []
  partial: list[Path] = []
  if not root.exists():
    return exact, partial

  def _classify_file(file_path: Path) -> None:
    if allowed_exts and file_path.suffix.lower() not in allowed_exts:
      return
    res_str = str(file_path.resolve())
    if res_str in seen:
      return
    name_l = file_path.name.lower()
    stem_l = file_path.stem.lower()
    if exact_query and (name_l == exact_query or stem_l == exact_query):
      seen.add(res_str)
      exact.append(file_path.resolve())
    elif all(tok in name_l for tok in tokens):
      seen.add(res_str)
      partial.append(file_path.resolve())

  if root.is_file():
    _classify_file(root)
    return exact, partial

  if not root.is_dir():
    return exact, partial

  try:
    for item in root.rglob("*"):
      if _is_ignored_relative_path(item, root):
        continue
      if allowed_exts is None and not item.is_file():
        continue
      if allowed_exts is not None and not item.is_file():
        continue
      _classify_file(item)
      if len(exact) + len(partial) >= max_items:
        break
  except PermissionError:
    pass

  return exact, partial


def _find_matching_files_in_allowed(
    query_name: str,
    allowed_paths: set[str],
    limit: int = DEFAULT_FILE_MATCH_LIMIT,
) -> list[Path]:
  """Mencari file yang cocok dengan query_name HANYA di dalam folder yang diizinkan."""
  cleaned_q = _strip_quotes(query_name).lower()
  if not cleaned_q:
    return []

  exact_matches: list[Path] = []
  partial_matches: list[Path] = []
  seen: set[str] = set()
  tokens = [t for t in cleaned_q.split() if t]

  for p_str in sorted(allowed_paths):
    if len(exact_matches) + len(partial_matches) >= limit * 2:
      break
    ex, pa = _collect_matches_from_root(
        Path(p_str),
        tokens=tokens,
        seen=seen,
        exact_query=cleaned_q,
        max_items=limit * 2,
    )
    exact_matches.extend(ex)
    partial_matches.extend(pa)

  return (exact_matches + partial_matches)[:limit]


def _select_unique_match(
    query_label: str, matches: list[Path]
) -> tuple[bool, Path | None, str]:
  """Memilih satu file unik dari daftar kandidat atau mengembalikan pesan ambiguitas."""
  q_lower = query_label.lower()
  exact_same = [
      m for m in matches if m.name.lower() == q_lower or m.stem.lower() == q_lower
  ]
  if len(exact_same) > 1:
    daftar = "\n".join(f"- {p}" for p in exact_same[:5])
    return (
        False,
        None,
        f"Ditemukan beberapa file bernama '{query_label}'. Sebutkan path"
        f" lebih spesifik:\n{daftar}",
    )
  if len(matches) > 1 and not exact_same:
    daftar = "\n".join(f"- {p}" for p in matches[:5])
    return (
        False,
        None,
        f"Ditemukan beberapa file mirip '{query_label}'. Sebutkan nama file"
        f" lebih spesifik:\n{daftar}",
    )
  return True, (exact_same[0] if exact_same else matches[0]), ""


def _resolve_existing_file_target(
    file_query: str,
    allowed: set[str],
    action_label: str = "diproses",
) -> tuple[bool, Path | None, str]:
  """Mencari satu file target (baik path langsung maupun nama file) di folder yang diizinkan."""
  cleaned_query = _strip_quotes(file_query)
  if not cleaned_query:
    return (
        False,
        None,
        f"Sebutkan nama atau path file yang ingin {action_label}.",
    )

  if _has_path_separator_or_drive(cleaned_query):
    target = resolve_path(cleaned_query, allowed_paths=allowed)
    ok_perm, msg = _ensure_permitted(target, allowed)
    if not ok_perm:
      return False, None, msg
    if not target.exists():
      return False, None, f"File tidak ditemukan: {target}"
    if not target.is_file():
      return False, None, f"Target bukan file (melainkan folder): {target}"
    return True, target, ""

  direct_candidate = resolve_path(cleaned_query, allowed_paths=allowed)
  if direct_candidate.exists() and direct_candidate.is_file():
    ok_perm, msg = _ensure_permitted(direct_candidate, allowed)
    if ok_perm:
      return True, direct_candidate, ""

  matches = _find_matching_files_in_allowed(cleaned_query, allowed)
  if not matches:
    return (
        False,
        None,
        f"File '{cleaned_query}' tidak ditemukan di dalam folder yang"
        " diizinkan.",
    )

  ok_sel, chosen, sel_msg = _select_unique_match(cleaned_query, matches)
  if not ok_sel or chosen is None:
    return False, None, sel_msg

  ok_perm, msg = _ensure_permitted(chosen, allowed)
  if not ok_perm:
    return False, None, msg
  return True, chosen, ""


def open_file_by_name(
    file_query: str,
    allowed_paths: set[str] | None = None,
) -> tuple[bool, str]:
  """Memindai seluruh folder yang diizinkan dan membuka file yang cocok jika ditemukan."""
  try:
    cleaned_query = _strip_quotes(file_query)
    if not cleaned_query:
      return False, "Sebutkan nama file yang ingin dibuka."

    if _has_path_separator_or_drive(cleaned_query):
      return (
          False,
          "Cukup ketik nama filenya saja (contoh: 'buka file catatan'), tanpa"
          " menulis path lengkap.",
      )

    ok_allowed, allowed, empty_msg = _require_allowed_paths(
        allowed_paths,
        action_hint="Buka 'Izin File' dan centang folder terlebih dahulu.",
    )
    if not ok_allowed:
      return False, empty_msg

    matches = _find_matching_files_in_allowed(cleaned_query, allowed)
    if not matches:
      return (
          False,
          f"File '{cleaned_query}' tidak ditemukan di dalam folder yang"
          " diizinkan.",
      )

    ok_sel, target, sel_msg = _select_unique_match(cleaned_query, matches)
    if not ok_sel or target is None:
      return False, sel_msg

    ok_perm, msg = _ensure_permitted(target, allowed)
    if not ok_perm:
      return False, msg

    os.startfile(str(target))
    return True, f"Membuka file: {target}"
  except OSError as e:
    return False, f"Gagal membuka file '{file_query}': {e}"


def delete_file(
    file_query: str,
    allowed_paths: set[str] | None = None,
) -> tuple[bool, str]:
  """Memindahkan file ke Recycle Bin di dalam folder yang diizinkan."""
  try:
    if send2trash is None:
      return (
          False,
          "Paket `Send2Trash` belum terinstal. Jalankan `pip install"
          " Send2Trash` terlebih dahulu agar file bisa masuk ke Recycle Bin.",
      )

    ok_allowed, allowed, empty_msg = _require_allowed_paths(allowed_paths)
    if not ok_allowed:
      return False, empty_msg

    ok_target, target, err_msg = _resolve_existing_file_target(
        file_query, allowed, action_label="dihapus"
    )
    if not ok_target or target is None:
      return False, err_msg

    send2trash(str(target))
    return True, f"File dipindahkan ke Recycle Bin: {target}"
  except PermissionError:
    return (
        False,
        f"Akses sistem ditolak saat memindahkan file '{file_query}' ke"
        " Recycle Bin (mungkin file sedang dibuka).",
    )
  except OSError as e:
    return False, f"Gagal memindahkan file '{file_query}' ke Recycle Bin: {e}"


def create_folder(
    path_str: str, allowed_paths: set[str] | None = None
) -> tuple[bool, str]:
  """Membuat folder di dalam direktori yang diizinkan oleh permission_manager."""
  try:
    allowed = _get_allowed_set(allowed_paths)
    target = resolve_path(path_str, allowed_paths=allowed)
    ok_perm, msg = _ensure_permitted(target, allowed)
    if not ok_perm:
      return False, msg

    target.mkdir(parents=True, exist_ok=True)
    return True, f"Folder siap/dibuat: {target}"
  except PermissionError:
    return False, f"Akses sistem ditolak saat membuat folder '{path_str}'."
  except OSError as e:
    return False, f"Gagal membuat folder '{path_str}': {e}"


def write_text_file(
    path_str: str,
    content: str,
    overwrite: bool = True,
    allowed_paths: set[str] | None = None,
) -> tuple[bool, str]:
  try:
    allowed = _get_allowed_set(allowed_paths)
    target = resolve_path(path_str, allowed_paths=allowed)
    ok_perm, msg = _ensure_permitted(target, allowed)
    if not ok_perm:
      return False, msg

    if target.exists() and not overwrite:
      return False, f"File sudah ada dan tidak ditimpa: {target}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return True, f"File tersimpan: {target}"
  except OSError as e:
    return False, f"Gagal menulis file '{path_str}': {e}"


# --- Ekstraksi Konten Non-Teks ---
def _read_pdf_text(target: Path) -> str:
  try:
    from pypdf import PdfReader
  except ImportError:
    return (
        "Untuk membaca isi .pdf, instal paket `pypdf` terlebih dahulu"
        " (`pip install pypdf`)."
    )
  reader = PdfReader(str(target))
  pages_text = [
      f"[Halaman {idx}]\n{txt}"
      for idx, page in enumerate(reader.pages, start=1)
      if (txt := (page.extract_text() or "").strip())
  ]
  return (
      "\n\n".join(pages_text)
      if pages_text
      else "PDF tidak memiliki teks yang bisa diekstrak (mungkin hasil scan)."
  )


def _read_docx_text(target: Path) -> str:
  try:
    import docx
  except ImportError:
    return (
        "Untuk membaca isi .docx, instal paket `python-docx` terlebih dahulu"
        " (`pip install python-docx`)."
    )
  doc = docx.Document(str(target))
  parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
  for table in doc.tables:
    for row in table.rows:
      row_vals = [cell.text.strip() for cell in row.cells if cell.text.strip()]
      if row_vals:
        parts.append(" | ".join(row_vals))
  return "\n".join(parts) if parts else "Dokumen .docx kosong."


def _read_xlsx_text(target: Path) -> str:
  try:
    import openpyxl
  except ImportError:
    return (
        "Untuk membaca isi .xlsx, instal paket `openpyxl` terlebih dahulu"
        " (`pip install openpyxl`)."
    )
  wb = openpyxl.load_workbook(str(target), data_only=True)
  sheets_out = []
  for sheet_name in wb.sheetnames:
    ws = wb[sheet_name]
    rows_out = [
        " | ".join("" if v is None else str(v) for v in row)
        for row in ws.iter_rows(values_only=True)
        if any(v is not None for v in row)
    ]
    sheets_out.append(
        f"[Sheet: {sheet_name}]\n"
        + ("\n".join(rows_out) if rows_out else "(Kosong)")
    )
  return "\n\n".join(sheets_out)


def _read_pptx_text(target: Path) -> str:
  try:
    from pptx import Presentation
  except ImportError:
    return (
        "Untuk membaca isi .pptx, instal paket `python-pptx` terlebih dahulu"
        " (`pip install python-pptx`)."
    )
  prs = Presentation(str(target))
  slides_out = []
  for i, slide in enumerate(prs.slides, start=1):
    texts = [
        shape.text_frame.text.strip()
        for shape in slide.shapes
        if shape.has_text_frame and shape.text_frame.text.strip()
    ]
    slides_out.append(
        f"[Slide {i}]\n" + ("\n".join(texts) if texts else "(Tanpa teks)")
    )
  return "\n\n".join(slides_out)


def _read_zip_contents(target: Path) -> str:
  with zipfile.ZipFile(str(target), "r") as zf:
    names = zf.namelist()
  if not names:
    return "Arsip .zip kosong."
  preview = "\n".join(names[:100])
  extra = (
      f"\n... (+{len(names) - 100} file lainnya)" if len(names) > 100 else ""
  )
  return f"Daftar isi arsip ({len(names)} item):\n{preview}{extra}"


NON_TEXT_READERS: dict[str, Callable[[Path], str]] = {
    ".pdf": _read_pdf_text,
    ".docx": _read_docx_text,
    ".xlsx": _read_xlsx_text,
    ".pptx": _read_pptx_text,
    ".zip": _read_zip_contents,
}


def _extract_non_text_content(target: Path) -> str:
  """Mengekstrak teks/ringkasan dari format non-teks umum."""
  ext = target.suffix.lower()
  reader = NON_TEXT_READERS.get(ext)
  if reader is not None:
    return reader(target)
  return (
      f"Format '{ext}' terdeteksi sebagai file non-teks. Ekstraksi otomatis"
      " untuk format biner/lama ini belum diaktifkan."
  )


def read_text_file(
    path_str: str,
    max_chars: int = DEFAULT_MAX_CHARS,
    allowed_paths: set[str] | None = None,
) -> tuple[bool, str]:
  try:
    allowed = _get_allowed_set(allowed_paths)
    target = resolve_path(path_str, allowed_paths=allowed)
    ok_perm, msg = _ensure_permitted(target, allowed)
    if not ok_perm:
      return False, msg

    if not target.exists() or not target.is_file():
      return False, f"File tidak ditemukan: {target}"

    ext = target.suffix.lower()
    if ext in TEXT_EXTENSIONS:
      content = target.read_text(encoding="utf-8", errors="replace")
    elif ext in NON_TEXT_EXTENSIONS:
      content = _extract_non_text_content(target)
    else:
      return False, f"Format file '{ext}' belum didukung untuk dibaca."

    if len(content) > max_chars:
      content = content[:max_chars] + "\n... [isi dipotong karena terlalu panjang]"
    return True, f"Isi {target.name}:\n{content}"
  except (OSError, zipfile.BadZipFile) as e:
    return False, f"Gagal membaca file '{path_str}': {e}"


# --- Pencarian & Pemindahan Item ---
def _scan_roots(
    roots: list[Path],
    keyword: str,
    allowed_exts: frozenset[str] | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
) -> list[str]:
  """Helper internal untuk memindai daftar folder dengan filter nama & ekstensi."""
  matches: list[str] = []
  seen: set[str] = set()
  tokens = [t for t in keyword.strip().lower().split() if t]

  for root in roots:
    if len(matches) >= limit:
      break
    _, partial = _collect_matches_from_root(
        Path(root),
        tokens=tokens,
        seen=seen,
        exact_query=None,
        allowed_exts=allowed_exts,
        max_items=limit - len(matches),
    )
    matches.extend(str(p) for p in partial)

  return matches[:limit]


def search_files(
    keyword: str,
    root_str: str | None = None,
    ext_filter: str | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
    allowed_paths: set[str] | None = None,
) -> tuple[bool, str]:
  """Mencari file/folder HANYA di dalam folder yang diizinkan oleh permission_manager."""
  try:
    ok_allowed, allowed, empty_msg = _require_allowed_paths(
        allowed_paths,
        action_hint="Buka 'Izin File' dan pilih folder terlebih dahulu.",
    )
    if not ok_allowed:
      return False, empty_msg

    allowed_exts = (
        TYPE_FILTER_MAP.get(ext_filter.lower()) if ext_filter else None
    )

    if root_str:
      root = resolve_path(root_str, allowed_paths=allowed)
      ok_perm, msg = _ensure_permitted(root, allowed)
      if not ok_perm:
        return False, msg
      if not root.exists() or not root.is_dir():
        return False, f"Folder pencarian tidak ditemukan: {root}"
      roots = [root]
      scope_label = str(root)
    else:
      roots = [Path(p) for p in sorted(allowed) if Path(p).is_dir()]
      scope_label = f"{len(roots)} folder yang diizinkan"

    matches = _scan_roots(
        roots, keyword=keyword, allowed_exts=allowed_exts, limit=limit
    )

    if not matches:
      type_note = f" (tipe: {ext_filter})" if ext_filter else ""
      return (
          False,
          f"Tidak ditemukan file/folder mengandung '{keyword}'{type_note} di"
          f" {scope_label}.",
      )

    return True, f"Ditemukan ({len(matches)}) di {scope_label}:\n" + "\n".join(
        matches
    )
  except OSError as e:
    return False, f"Gagal mencari '{keyword}': {e}"


def move_item(
    src_str: str,
    dst_str: str,
    allowed_paths: set[str] | None = None,
) -> tuple[bool, str]:
  try:
    ok_allowed, allowed, empty_msg = _require_allowed_paths(allowed_paths)
    if not ok_allowed:
      return False, empty_msg

    cleaned_src = _strip_quotes(src_str)
    cleaned_dst = _strip_quotes(dst_str)

    src = resolve_path(cleaned_src, allowed_paths=allowed)
    if not src.exists() and not _has_path_separator_or_drive(cleaned_src):
      ok_found, found_src, err_found = _resolve_existing_file_target(
          cleaned_src, allowed, action_label="dipindahkan"
      )
      if not ok_found or found_src is None:
        return False, err_found
      src = found_src

    dst = resolve_path(cleaned_dst, allowed_paths=allowed)

    ok_src, msg_src = _ensure_permitted(src, allowed)
    if not ok_src:
      return False, msg_src

    ok_dst, msg_dst = _ensure_permitted(dst, allowed)
    if not ok_dst:
      return False, msg_dst

    if not src.exists():
      return False, f"Sumber tidak ditemukan: {src}"

    final_dst = (dst / src.name) if (dst.exists() and dst.is_dir()) else dst
    final_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(final_dst))
    return True, f"Dipindahkan: {src} -> {final_dst}"
  except OSError as e:
    return False, f"Gagal memindahkan '{src_str}': {e}"


# --- Parser Perintah File ---
@dataclass(frozen=True)
class CommandRule:
  action: str
  pattern: re.Pattern[str]
  build_params: Callable[[re.Match[str]], dict]


def _build_write_file_params(match: re.Match[str]) -> dict:
  rest = match.group(1).strip()
  split_match = re.split(r"\s+(?:isi:|content:|\|)\s+", rest, maxsplit=1)
  if len(split_match) == 2:
    path_part, content_part = split_match
    return {"path": path_part.strip(), "content": content_part}
  return {"path": rest, "content": ""}


def _parse_create_folder_command(cleaned: str) -> dict | None:
  """Mem-parse perintah pembuatan folder."""
  m = re.match(
      r"^(?:buat(?:kan)?|bikin|create|tambah(?:kan)?)\s+(?:folder|direktori|directory|dir)\s+(.+)$",
      cleaned,
      re.IGNORECASE,
  )
  if not m:
    return None

  body = _clean_phrase(m.group(1))
  body = re.sub(
      r"^(?:baru\s+)?(?:yang\s+bernama\s+|bernama\s+|nama\s+|dengan\s+nama\s+)?",
      "",
      body,
      flags=re.IGNORECASE,
  ).strip()

  loc_match = re.search(
      r"\s+(?:di|pada|dalam|di\s+dalam|in)\s+(?:folder\s+|direktori\s+)?(.*)$",
      body,
      re.IGNORECASE,
  )
  if loc_match:
    folder_name = _strip_quotes(body[: loc_match.start()])
    parent_loc = _strip_quotes(loc_match.group(1))
    if not folder_name:
      return None
    if not parent_loc:
      return {"path": folder_name}
    parent_resolved = resolve_path(parent_loc)
    return {"path": str(parent_resolved / folder_name)}

  return {"path": body} if body else None


def _parse_search_command(cleaned: str) -> dict | None:
  """Mem-parse berbagai variasi perintah pencarian secara adaptif."""
  m = re.match(
      r"^(?:cari(?:kan)?|temukan|di\s*mana(?:\s+letak)?|dimana(?:\s+letak)?)\s+(.+)$",
      cleaned,
      re.IGNORECASE,
  )
  if not m:
    return None

  body = _clean_phrase(m.group(1))
  root_str: str | None = None
  ext_filter: str | None = None

  loc_match = re.search(
      r"\s+(?:di|pada|dalam|in)\s+(?:folder\s+|direktori\s+)?(.+)$",
      body,
      re.IGNORECASE,
  )
  if loc_match:
    root_str = _strip_quotes(loc_match.group(1))
    body = body[: loc_match.start()].strip()

  type_keys = "|".join(sorted(TYPE_FILTER_MAP.keys(), key=len, reverse=True))
  type_match = re.match(
      rf"^(?:file\s+|dokumen\s+|berkas\s+)?({type_keys})\s+(.+)$",
      body,
      re.IGNORECASE,
  )
  if type_match:
    ext_filter = type_match.group(1).lower()
    body = type_match.group(2).strip()
  else:
    body = re.sub(
        r"^(?:file|dokumen|berkas|folder)\s+(?:yang\s+bernama\s+|bernama\s+|tentang\s+)?",
        "",
        body,
        flags=re.IGNORECASE,
    ).strip()

  if root_str is None:
    parts = body.split(maxsplit=1)
    if len(parts) == 2:
      first_token = parts[0].lower().rstrip("/\\")
      if first_token in ALIAS_ROOTS or Path(parts[0]).is_absolute():
        root_str = parts[0]
        body = parts[1].strip()

  if not body:
    return None

  return {
      "root": root_str,
      "keyword": body,
      "ext_filter": ext_filter,
  }


COMMAND_RULES: tuple[CommandRule, ...] = (
    CommandRule(
        action="write_file",
        pattern=re.compile(
            r"^(?:buat(?:kan)?|bikin|tulis|create)\s+(?:file|berkas|dokumen)\s+(.+)$",
            re.IGNORECASE,
        ),
        build_params=_build_write_file_params,
    ),
    CommandRule(
        action="open_file",
        pattern=re.compile(
            r"^(?:buka(?:kan)?|open|jalankan)\s+(?:file|berkas|dokumen)\s+(.+)$",
            re.IGNORECASE,
        ),
        build_params=lambda m: {"query": m.group(1).strip()},
    ),
    CommandRule(
        action="read_file",
        pattern=re.compile(
            r"^(?:baca(?:kan)?|lihat|tampilkan|buka\s+isi)\s+(?:isi\s+)?(?:file|berkas|dokumen)\s+(.+)$",
            re.IGNORECASE,
        ),
        build_params=lambda m: {"path": m.group(1).strip()},
    ),
    CommandRule(
        action="delete_file",
        pattern=re.compile(
            r"^(?:hapus(?:kan)?|delete|remove|buang)\s+(?:file|berkas|dokumen)\s+(.+)$",
            re.IGNORECASE,
        ),
        build_params=lambda m: {"query": m.group(1).strip()},
    ),
    CommandRule(
        action="move_item",
        pattern=re.compile(
            r"^(?:pindah(?:kan)?|move)\s+(?:(?:file|berkas|dokumen)\s+)?(.+?)\s+(?:ke|to)\s+(?:(?:folder|direktori)\s+)?(.+)$",
            re.IGNORECASE,
        ),
        build_params=lambda m: {
            "src": m.group(1).strip(),
            "dst": m.group(2).strip(),
        },
    ),
)


def extract_file_command(text: str) -> tuple[str, dict] | None:
  cleaned = _clean_phrase(text)
  if not cleaned:
    return None

  folder_params = _parse_create_folder_command(cleaned)
  if folder_params is not None:
    return "create_folder", folder_params

  for rule in COMMAND_RULES:
    match = rule.pattern.match(cleaned)
    if match:
      return rule.action, rule.build_params(match)

  search_params = _parse_search_command(cleaned)
  if search_params is not None:
    return "search_files", search_params

  return None


def execute_file_command(
    action: str,
    params: dict,
    allowed_paths: set[str] | None = None,
) -> tuple[bool, str]:
  allowed = _get_allowed_set(allowed_paths)

  handlers: dict[str, Callable[[], tuple[bool, str]]] = {
      "create_folder": lambda: create_folder(
          params["path"], allowed_paths=allowed
      ),
      "write_file": lambda: write_text_file(
          params["path"], params.get("content", ""), allowed_paths=allowed
      ),
      "open_file": lambda: open_file_by_name(
          params["query"], allowed_paths=allowed
      ),
      "read_file": lambda: read_text_file(
          params["path"], allowed_paths=allowed
      ),
      "delete_file": lambda: delete_file(
          params["query"], allowed_paths=allowed
      ),
      "search_files": lambda: search_files(
          keyword=params["keyword"],
          root_str=params.get("root"),
          ext_filter=params.get("ext_filter"),
          allowed_paths=allowed,
      ),
      "move_item": lambda: move_item(
          params["src"], params["dst"], allowed_paths=allowed
      ),
  }

  handler = handlers.get(action)
  if handler is None:
    return False, f"Aksi file tidak dikenali: {action}"
  return handler()