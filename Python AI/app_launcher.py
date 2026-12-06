from collections.abc import Iterable
import csv
from difflib import SequenceMatcher, get_close_matches
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import winreg

DEFAULT_ALIASES: dict[str, str] = {
    "kalkulator": "calc",
    "calculator": "calc",
    "calc": "calc",
    "taskmgr": "Taskmgr.exe",
    "task manager": "Taskmgr.exe",
    "manajer tugas": "Taskmgr.exe",
    "notepad": "notepad",
    "catatan": "notepad",
    "explorer": "explorer",
    "file explorer": "explorer",
    "penjelajah file": "explorer",
    "cmd": "cmd",
    "command prompt": "cmd",
    "terminal": "cmd",
    "powershell": "powershell",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "chrome": "google chrome",
    "google chrome": "google chrome",
    "browser": "google chrome",
    "edge": "microsoft edge",
    "microsoft edge": "microsoft edge",
}

KNOWN_EXECUTABLES: dict[str, str] = {
    "taskmgr": "Taskmgr.exe",
    "task manager": "Taskmgr.exe",
    "manajer tugas": "Taskmgr.exe",
    "calc": "CalculatorApp.exe",
    "calculator": "CalculatorApp.exe",
    "kalkulator": "CalculatorApp.exe",
    "notepad": "notepad.exe",
    "catatan": "notepad.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "code": "Code.exe",
    "vscode": "Code.exe",
    "vs code": "Code.exe",
    "visual studio code": "Code.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "browser": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "spotify": "Spotify.exe",
    "discord": "Discord.exe",
    "word": "WINWORD.EXE",
    "microsoft word": "WINWORD.EXE",
    "excel": "EXCEL.EXE",
    "microsoft excel": "EXCEL.EXE",
    "powerpoint": "POWERPNT.EXE",
    "microsoft powerpoint": "POWERPNT.EXE",
    "git bash": "mintty.exe",
    "git": "mintty.exe",
}

DIRECT_LAUNCH_TARGETS: dict[str, tuple[str, str]] = {
    "calc": ("Calculator", "calc"),
    "notepad": ("Notepad", "notepad"),
    "explorer": ("File Explorer", "explorer"),
    "cmd": ("Command Prompt", "cmd"),
    "powershell": ("Windows PowerShell", "powershell"),
    "code": ("Visual Studio Code", "code"),
}

REGISTRY_UNINSTALL_SOURCES: tuple[tuple[int, str], ...] = (
    (
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    ),
    (
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    ),
    (
        winreg.HKEY_CURRENT_USER,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    ),
)

SKIP_SHORTCUT_KEYWORDS = (
    "uninstall",
    "unins",
    "readme",
    "release notes",
    "license",
    "help",
    "documentation",
)

NON_SOFTWARE_KEYWORDS = (
    "driver",
    "display adapter",
    "graphics driver",
    "audio driver",
    "chipset",
    "bluetooth",
    "wi-fi",
    "wireless",
    "ethernet",
    "usb",
    "acpi",
    "firmware",
    "bios",
    "vulkan runtime",
    "microsoft visual c++",
    "redistributable",
    "update for windows",
    "security update",
)

PROTECTED_PROCESSES = frozenset({
    "explorer.exe",
    "svchost.exe",
    "csrss.exe",
    "wininit.exe",
    "winlogon.exe",
    "lsass.exe",
    "services.exe",
    "smss.exe",
    "system",
    "dwm.exe",
})

INVALID_AI_TARGETS = frozenset(
    {"none", "null", "unknown", "tidak ada", "kosong", ""}
)

OPEN_PATTERNS: tuple[str, ...] = (
    r"^(?:buka(?:kan)?|open|jalankan|jalankankan|launch|start|run)\s+(.+)$",
    r"^(?:nyalakan|aktifkan|hidupkan|munculkan|tampilkan|panggil(?:kan)?)\s+(.+)$",
    r"^(?:bisa|mau|pengen|pingin|ingin|butuh|perlu)\s+(?:buka(?:kan)?|open|jalankan|launch)\s+(.+)$",
)

CLOSE_PATTERNS: tuple[str, ...] = (
    r"^(?:tutup(?:kan)?|close|matikan|hentikan|exit|quit)\s+(.+)$",
    r"^(?:keluar(?:\s+dari)?)\s+(.+)$",
    r"^(?:bisa|mau|pengen|pingin|ingin|butuh|perlu)\s+(?:tutup(?:kan)?|close|matikan)\s+(.+)$",
)

UNINSTALL_PATTERNS: tuple[str, ...] = (
    r"^(?:uninstall|uninstal|copot(?:\s+pemasangan)?)\s+(.+)$",
    r"^(?:hapus|buang)\s+(?:aplikasi|app|software|program|perangkat\s+lunak)\s+(.+)$",
)

STRIP_CHARS = " .!?\"'`“”‘’"
MATCH_CUTOFF = 0.6
USER_CONFIG_PATH = Path(__file__).with_name("user_apps.json")

FILLER_PREFIX_RE = re.compile(
    r"^(?:(?:"
    r"eh|oh|hmm|kak|bang|mas|mbak|min|ai|"
    r"kira[\s\-]*kira|mungkin|coba|tolong|please|"
    r"kamu|anda|lu|lo|bisa|dapat|sanggup|mau|pengen|pingin|ingin|butuh|perlu|"
    r"dong|yuk|ayo"
    r")\s+)+",
    flags=re.IGNORECASE,
)

FILLER_SUFFIX_RE = re.compile(
    r"(?:\s+(?:dong|ya|yah|yuk|deh|kok|sih|please|sekarang|aja|saja|doang|dulu))+$",
    flags=re.IGNORECASE,
)

APP_NOUN_PREFIX_RE = re.compile(
    r"^(?:aplikasi|app|apps|software|program|tool|tools|perangkat\s+lunak)\s+",
    flags=re.IGNORECASE,
)

CLAUSE_TAIL_RE = re.compile(
    r"\s*(?:,|;|\b(?:karena|soalnya|sebab|saya\s+sudah|aku\s+sudah|udah|biar|agar)\b).*$",
    flags=re.IGNORECASE,
)


def _hidden_subprocess_kwargs() -> dict:
  """Menyembunyikan jendela konsol saat menjalankan perintah sistem di Windows."""
  if sys.platform != "win32":
    return {}
  startupinfo = subprocess.STARTUPINFO()
  startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
  startupinfo.wShowWindow = subprocess.SW_HIDE
  return {
      "startupinfo": startupinfo,
      "creationflags": subprocess.CREATE_NO_WINDOW,
  }


def _normalize_whitespace(text: str, lowercase: bool = False) -> str:
  """Menormalkan spasi berlebih dan tanda baca di tepi teks."""
  cleaned = re.sub(r"\s+", " ", text.strip()).strip(STRIP_CHARS)
  return cleaned.lower() if lowercase else cleaned


def _clean_app_candidate(raw_query: str) -> str:
  """Membersihkan kata pengisi, klausa tambahan, dan kata benda seperti 'aplikasi'."""
  if not isinstance(raw_query, str):
    return ""
  candidate = _normalize_whitespace(raw_query)
  if not candidate:
    return ""

  candidate = CLAUSE_TAIL_RE.sub("", candidate).strip(STRIP_CHARS)
  for _ in range(3):
    prev = candidate
    candidate = FILLER_PREFIX_RE.sub("", candidate).strip()
    candidate = APP_NOUN_PREFIX_RE.sub("", candidate).strip()
    candidate = FILLER_SUFFIX_RE.sub("", candidate).strip(STRIP_CHARS)
    candidate = CLAUSE_TAIL_RE.sub("", candidate).strip(STRIP_CHARS)
    if candidate == prev:
      break

  return candidate.strip()


def normalize_ai_app_target(raw_target: str | None) -> str | None:
  """Membersihkan target nama aplikasi yang dihasilkan oleh model AI."""
  if not raw_target or not isinstance(raw_target, str):
    return None
  cleaned = _clean_app_candidate(raw_target)
  if not cleaned or cleaned.lower() in INVALID_AI_TARGETS:
    return None
  return cleaned


def _load_user_overrides() -> tuple[dict[str, str], dict[str, str]]:
  """Memuat alias & executable tambahan dari file user_apps.json jika tersedia."""
  if not USER_CONFIG_PATH.exists():
    return {}, {}
  try:
    data = json.loads(USER_CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
      return {}, {}
    aliases = {
        _normalize_whitespace(k, lowercase=True): v.strip()
        for k, v in data.get("aliases", {}).items()
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
    }
    executables = {
        _normalize_whitespace(k, lowercase=True): v.strip()
        for k, v in data.get("executables", {}).items()
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
    }
    return aliases, executables
  except (OSError, ValueError):
    return {}, {}


def _is_software_entry(display_name: str, system_component: int) -> bool:
  """Menyaring agar yang masuk katalog adalah aplikasi perangkat lunak, bukan hardware/driver."""
  name_l = display_name.strip().lower()
  if not name_l or system_component == 1:
    return False
  return not any(kw in name_l for kw in NON_SOFTWARE_KEYWORDS)


def _read_registry_value(app_key, value_name: str, default=None):
  """Membaca satu nilai registry secara aman tanpa blok try-except berulang."""
  try:
    val, _ = winreg.QueryValueEx(app_key, value_name)
    return val
  except OSError:
    return default


def _parse_registry_app_entry(app_key) -> tuple[str, dict[str, str]] | None:
  """Mengekstrak satu entri aplikasi dari subkey Uninstall di Windows Registry."""
  display_name = _read_registry_value(app_key, "DisplayName")
  if not isinstance(display_name, str) or not display_name.strip():
    return None

  raw_sys_comp = _read_registry_value(app_key, "SystemComponent", 0)
  try:
    sys_comp_val = int(raw_sys_comp)
  except (TypeError, ValueError):
    sys_comp_val = 0

  if not _is_software_entry(display_name, sys_comp_val):
    return None

  uninstall_str = ""
  for val_name in ("QuietUninstallString", "UninstallString"):
    val = _read_registry_value(app_key, val_name)
    if isinstance(val, str) and val.strip():
      uninstall_str = val.strip()
      break

  norm_name = _normalize_whitespace(display_name, lowercase=True)
  return norm_name, {
      "display_name": display_name.strip(),
      "launch_target": "",
      "exe_name": "",
      "uninstall_cmd": uninstall_str,
  }


def _scan_registry_software() -> dict[str, dict[str, str]]:
  """Memindai daftar perangkat lunak terinstal dari Windows Registry (HKLM & HKCU)."""
  registry_entries: dict[str, dict[str, str]] = {}

  for hive, subkey in REGISTRY_UNINSTALL_SOURCES:
    try:
      with winreg.OpenKey(hive, subkey) as root_key:
        sub_count = winreg.QueryInfoKey(root_key)[0]
        for idx in range(sub_count):
          try:
            app_key_name = winreg.EnumKey(root_key, idx)
            with winreg.OpenKey(root_key, app_key_name) as app_key:
              parsed = _parse_registry_app_entry(app_key)
              if not parsed:
                continue
              norm_name, entry = parsed
              if norm_name not in registry_entries:
                registry_entries[norm_name] = entry
              elif entry["uninstall_cmd"] and not registry_entries[
                  norm_name
              ].get("uninstall_cmd"):
                registry_entries[norm_name]["uninstall_cmd"] = entry[
                    "uninstall_cmd"
                ]
          except OSError:
            continue
    except OSError:
      continue

  return registry_entries


def _resolve_lnk_targets(lnk_paths: list[Path]) -> dict[str, str]:
  """Membaca TargetPath asli (.exe) dari daftar file .lnk secara batch di Windows."""
  if sys.platform != "win32" or not lnk_paths:
    return {}

  ps_script = (
      "$sh = New-Object -ComObject WScript.Shell; "
      "$input | ForEach-Object { "
      "  try { "
      "    $sc = $sh.CreateShortcut($_); "
      '    if ($sc.TargetPath) { "$_|$($sc.TargetPath)" } '
      "  } catch {} "
      "}"
  )
  stdin_payload = "\n".join(str(p) for p in lnk_paths)
  try:
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        input=stdin_payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        timeout=10,
        **_hidden_subprocess_kwargs(),
    )
    if proc.returncode != 0:
      return {}

    resolved: dict[str, str] = {}
    for line in proc.stdout.splitlines():
      if "|" not in line:
        continue
      lnk_str, target_str = line.split("|", 1)
      lnk_str = lnk_str.strip()
      target_str = target_str.strip()
      if lnk_str and target_str:
        resolved[lnk_str] = target_str
    return resolved
  except (OSError, subprocess.SubprocessError):
    return {}


def _scan_start_menu_shortcuts(catalog: dict[str, dict[str, str]]) -> None:
  """Melengkapi katalog dengan shortcut (.lnk) & target .exe aslinya dari Start Menu."""
  start_menu_dirs = (
      Path(os.environ.get("APPDATA", ""))
      / "Microsoft"
      / "Windows"
      / "Start Menu"
      / "Programs",
      Path(os.environ.get("PROGRAMDATA", "C:/ProgramData"))
      / "Microsoft"
      / "Windows"
      / "Start Menu"
      / "Programs",
  )

  collected_lnks: list[Path] = []
  for base_dir in start_menu_dirs:
    if not base_dir.exists():
      continue
    for lnk_path in base_dir.rglob("*.lnk"):
      raw_name = _normalize_whitespace(lnk_path.stem, lowercase=True)
      if not raw_name or any(
          skip in raw_name for skip in SKIP_SHORTCUT_KEYWORDS
      ):
        continue
      collected_lnks.append(lnk_path)

  resolved_targets = _resolve_lnk_targets(collected_lnks)

  for lnk_path in collected_lnks:
    raw_name = _normalize_whitespace(lnk_path.stem, lowercase=True)
    target_path_str = resolved_targets.get(str(lnk_path), "")
    exe_name = ""
    if target_path_str and Path(target_path_str).suffix.lower() == ".exe":
      exe_name = Path(target_path_str).name

    if raw_name in catalog:
      if not catalog[raw_name].get("launch_target"):
        catalog[raw_name]["launch_target"] = str(lnk_path)
      if exe_name and not catalog[raw_name].get("exe_name"):
        catalog[raw_name]["exe_name"] = exe_name
    else:
      catalog[raw_name] = {
          "display_name": lnk_path.stem.strip(),
          "launch_target": str(lnk_path),
          "exe_name": exe_name,
          "uninstall_cmd": "",
      }


def _scan_uwp_apps(catalog: dict[str, dict[str, str]]) -> None:
  """Memindai aplikasi Microsoft Store / UWP via Get-StartApps."""
  if sys.platform != "win32":
    return

  ps_cmd = (
      "Get-StartApps | ForEach-Object { "
      'if ($_.Name -and $_.AppID) { "$($_.Name)|$($_.AppID)" } '
      "}"
  )
  try:
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        timeout=10,
        **_hidden_subprocess_kwargs(),
    )
    if proc.returncode != 0:
      return

    for line in proc.stdout.splitlines():
      if "|" not in line:
        continue
      raw_disp, app_id = line.split("|", 1)
      norm_name = _normalize_whitespace(raw_disp, lowercase=True)
      app_id = app_id.strip()
      if not norm_name or not app_id:
        continue
      if any(skip in norm_name for skip in SKIP_SHORTCUT_KEYWORDS):
        continue

      shell_target = rf"shell:AppsFolder\{app_id}"
      if norm_name in catalog:
        if not catalog[norm_name].get("launch_target"):
          catalog[norm_name]["launch_target"] = shell_target
      else:
        catalog[norm_name] = {
            "display_name": raw_disp.strip(),
            "launch_target": shell_target,
            "exe_name": "",
            "uninstall_cmd": "",
        }
  except (OSError, subprocess.SubprocessError):
    pass


def scan_installed_software() -> dict[str, dict[str, str]]:
  """Memindai seluruh aplikasi (Registry + Start Menu .lnk + Store/UWP + Alias)."""
  catalog = _scan_registry_software()
  user_aliases, user_executables = _load_user_overrides()

  for key, (disp, target) in DIRECT_LAUNCH_TARGETS.items():
    exe_guess = KNOWN_EXECUTABLES.get(key, "")
    if key in catalog:
      if not catalog[key].get("launch_target"):
        catalog[key]["launch_target"] = target
      if exe_guess and not catalog[key].get("exe_name"):
        catalog[key]["exe_name"] = exe_guess
    else:
      catalog[key] = {
          "display_name": disp,
          "launch_target": target,
          "exe_name": exe_guess,
          "uninstall_cmd": "",
      }

  _scan_start_menu_shortcuts(catalog)
  _scan_uwp_apps(catalog)

  all_executables = {**KNOWN_EXECUTABLES, **user_executables}
  for name, info in catalog.items():
    if not info.get("exe_name") and name in all_executables:
      info["exe_name"] = all_executables[name]

  merged_aliases = {**DEFAULT_ALIASES, **user_aliases}
  for alias, target_key in merged_aliases.items():
    if alias in catalog:
      continue
    target_norm = _normalize_whitespace(target_key, lowercase=True)
    source = catalog.get(target_norm)
    if source:
      catalog[alias] = {
          "display_name": source["display_name"],
          "launch_target": source["launch_target"],
          "exe_name": source.get("exe_name", all_executables.get(alias, "")),
          "uninstall_cmd": source.get("uninstall_cmd", ""),
      }
    else:
      catalog[alias] = {
          "display_name": target_key,
          "launch_target": target_key,
          "exe_name": all_executables.get(
              alias, all_executables.get(target_norm, "")
          ),
          "uninstall_cmd": "",
      }

  return catalog


def scan_installed_apps() -> dict[str, str]:
  """Mengembalikan mapping nama aplikasi -> launch_target."""
  return {
      name: info["launch_target"]
      for name, info in scan_installed_software().items()
      if info.get("launch_target")
  }


def _extract_by_patterns(text: str, patterns: tuple[str, ...]) -> str | None:
  """Mengekstrak kandidat nama aplikasi berdasarkan daftar pola regex."""
  cleaned = _normalize_whitespace(text)
  if not cleaned:
    return None

  working = FILLER_PREFIX_RE.sub("", cleaned).strip()
  if not working:
    return None

  for pattern in patterns:
    match = re.match(pattern, working, flags=re.IGNORECASE)
    if match:
      extracted = _clean_app_candidate(match.group(1))
      return extracted or None

  return None


def extract_app_query(text: str) -> str | None:
  """Mengekstrak nama aplikasi untuk dibuka."""
  return _extract_by_patterns(text, OPEN_PATTERNS)


def extract_close_app_query(text: str) -> str | None:
  """Mengekstrak nama aplikasi yang ingin ditutup dari berbagai variasi kalimat."""
  return _extract_by_patterns(text, CLOSE_PATTERNS)


def extract_uninstall_query(text: str) -> str | None:
  """Mengekstrak nama perangkat lunak yang ingin di-uninstall."""
  return _extract_by_patterns(text, UNINSTALL_PATTERNS)


def _token_overlap_score(query: str, candidate: str) -> float:
  """Menghitung skor kecocokan kata (token) antara query dan nama aplikasi."""
  q_tokens = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 1]
  c_tokens = [
      t for t in re.findall(r"[a-z0-9]+", candidate.lower()) if len(t) > 1
  ]
  if not q_tokens or not c_tokens:
    return 0.0

  q_set = set(q_tokens)
  c_set = set(c_tokens)
  exact_overlap = len(q_set & c_set)

  prefix_hits = sum(
      0.75
      for qt in q_tokens
      if qt not in c_set
      and any(ct.startswith(qt) or qt.startswith(ct) for ct in c_tokens)
  )

  return min((exact_overlap + prefix_hits) / len(q_set), 1.0)


def _match_best_key(query: str, candidates: Iterable[str]) -> str:
  """Mencari kunci kandidat terbaik dengan urutan: exact -> substring -> token -> fuzzy."""
  cleaned = _clean_app_candidate(query).lower()
  candidate_list = list(candidates)
  if not cleaned or not candidate_list:
    return ""

  candidate_set = set(candidate_list)
  if cleaned in candidate_set:
    return cleaned

  substring_matches = [
      name for name in candidate_list if cleaned in name or name in cleaned
  ]
  if substring_matches:
    substring_matches.sort(
        key=lambda name: (
            0 if name.startswith(cleaned) else 1,
            abs(len(name) - len(cleaned)),
            -SequenceMatcher(None, cleaned, name).ratio(),
        )
    )
    return substring_matches[0]

  best_token_name = ""
  best_token_score = 0.0
  for name in candidate_list:
    score = _token_overlap_score(cleaned, name)
    if score > best_token_score:
      best_token_score = score
      best_token_name = name

  if best_token_score >= MATCH_CUTOFF:
    return best_token_name

  close = get_close_matches(cleaned, candidate_list, n=1, cutoff=MATCH_CUTOFF)
  return close[0] if close else ""


def find_software_entry(
    query: str, catalog: dict[str, dict[str, str]]
) -> tuple[dict[str, str] | None, str]:
  """Mencari entri perangkat lunak paling sesuai dari `catalog`."""
  best_key = _match_best_key(query, catalog.keys())
  return (catalog[best_key], best_key) if best_key else (None, "")


def find_app_target(query: str, apps: dict[str, str]) -> tuple[str | None, str]:
  """Mencari target peluncuran aplikasi dari mapping `apps`."""
  best_key = _match_best_key(query, apps.keys())
  return (apps[best_key], best_key) if best_key else (None, "")


# --- Eksekusi Aksi Aplikasi ---
def open_app_by_name(query: str, apps: dict[str, str]) -> tuple[bool, str]:
  """Mencari dan membuka aplikasi berdasarkan nama/perintah."""
  normalized_q = normalize_ai_app_target(query)
  if not normalized_q:
    return False, "Nama aplikasi kosong atau tidak valid."

  target, matched_name = find_app_target(normalized_q, apps)
  if not target:
    return (
        False,
        f"Aplikasi '{normalized_q}' tidak ditemukan di daftar perangkat lunak"
        " lokal.",
    )

  try:
    os.startfile(target)
    label = matched_name or normalized_q
    return True, f"Membuka {label}..."
  except OSError as e:
    return False, f"Gagal membuka '{matched_name or normalized_q}': {e}"


def _get_running_executables() -> dict[str, str]:
  """Mengambil daftar proses .exe yang sedang aktif via tasklist (stem_lower -> ImageName)."""
  if sys.platform != "win32":
    return {}
  try:
    proc = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        timeout=10,
        **_hidden_subprocess_kwargs(),
    )
    if proc.returncode != 0:
      return {}

    running: dict[str, str] = {}
    reader = csv.reader(io.StringIO(proc.stdout))
    for row in reader:
      if not row:
        continue
      image_name = row[0].strip()
      if not image_name.lower().endswith(".exe"):
        continue
      if image_name.lower() in PROTECTED_PROCESSES:
        continue
      stem_l = Path(image_name).stem.lower()
      running[stem_l] = image_name
      running[image_name.lower()] = image_name
    return running
  except (OSError, subprocess.SubprocessError):
    return {}


def _resolve_process_name(
    query: str,
    catalog: dict[str, dict[str, str]],
    apps: dict[str, str],
) -> tuple[str | None, str]:
  """Menentukan nama file .exe proses Windows dari kamus, katalog .lnk, atau proses aktif."""
  cleaned = _clean_app_candidate(query).lower()
  if not cleaned:
    return None, ""

  _, user_executables = _load_user_overrides()
  all_executables = {**KNOWN_EXECUTABLES, **user_executables}

  if cleaned in all_executables:
    return all_executables[cleaned], cleaned

  entry, entry_key = find_software_entry(cleaned, catalog)
  if entry_key in all_executables:
    return all_executables[entry_key], entry_key
  if entry and entry.get("exe_name"):
    return entry["exe_name"], entry_key or cleaned

  target, matched_name = find_app_target(cleaned, apps)
  if matched_name in all_executables:
    return all_executables[matched_name], matched_name
  if target and not target.lower().startswith("shell:"):
    target_path = Path(target)
    if target_path.suffix.lower() == ".exe":
      return target_path.name, matched_name or cleaned
    if not target_path.suffix and "." not in target_path.name:
      return f"{target_path.name}.exe", matched_name or cleaned

  running = _get_running_executables()
  if running:
    matched_proc_key = _match_best_key(cleaned, running.keys())
    if matched_proc_key:
      return running[matched_proc_key], matched_name or entry_key or cleaned

  token = re.sub(r"[^a-z0-9._-]", "", cleaned.split()[0])
  if token:
    exe_name = token if token.endswith(".exe") else f"{token}.exe"
    return exe_name, matched_name or entry_key or cleaned

  return None, ""


def close_app_by_name(
    query: str,
    catalog: dict[str, dict[str, str]],
    apps: dict[str, str],
) -> tuple[bool, str]:
  """Menutup aplikasi yang sedang berjalan di Windows berdasarkan nama."""
  normalized_q = normalize_ai_app_target(query)
  if not normalized_q:
    return False, "Nama aplikasi yang ingin ditutup kosong atau tidak valid."

  exe_name, matched_label = _resolve_process_name(normalized_q, catalog, apps)
  if not exe_name:
    return (
        False,
        f"Tidak dapat menentukan proses aplikasi untuk '{normalized_q}'.",
    )

  if exe_name.lower() in PROTECTED_PROCESSES:
    return (
        False,
        f"Menutup '{exe_name}' diblokir demi menjaga stabilitas sistem"
        " Windows.",
    )

  label = matched_label or normalized_q
  try:
    proc = subprocess.run(
        ["taskkill", "/IM", exe_name, "/T", "/F"],
        capture_output=True,
        text=True,
        timeout=15,
        **_hidden_subprocess_kwargs(),
    )
    if proc.returncode == 0:
      return True, f"Menutup aplikasi {matched_label or exe_name} ({exe_name})..."
    return (
        False,
        f"Aplikasi '{label}' ({exe_name}) tidak sedang berjalan atau gagal"
        " ditutup.",
    )
  except (OSError, subprocess.SubprocessError) as e:
    return False, f"Gagal menutup '{label}': {e}"


def prepare_uninstall_request(
    query: str, catalog: dict[str, dict[str, str]]
) -> tuple[bool, str, dict | None]:
  """Menyiapkan data verifikasi sebelum mengeksekusi uninstall perangkat lunak."""
  normalized_q = normalize_ai_app_target(query)
  if not normalized_q:
    return False, "Nama perangkat lunak kosong atau tidak valid.", None

  entry, matched_key = find_software_entry(normalized_q, catalog)
  if not entry or not matched_key:
    return (
        False,
        f"Perangkat lunak '{normalized_q}' tidak ditemukan di daftar aplikasi"
        " terinstal.",
        None,
    )

  display_name = entry.get("display_name") or matched_key
  uninstall_cmd = (entry.get("uninstall_cmd") or "").strip()
  if not uninstall_cmd:
    return (
        False,
        f"Perintah uninstall otomatis untuk '{display_name}' tidak tersedia di"
        " data sistem. Silakan uninstall melalui Windows Settings > Apps.",
        None,
    )

  payload = {
      "key": matched_key,
      "display_name": display_name,
      "uninstall_cmd": uninstall_cmd,
  }
  prompt = (
      "Verifikasi Uninstall: Anda akan meng-uninstall perangkat lunak"
      f" '{display_name}' ({uninstall_cmd}).\nKetik 'ya' untuk melanjutkan"
      " atau 'batal' untuk membatalkan."
  )
  return True, prompt, payload


def execute_uninstall_target(uninstall_cmd: str) -> tuple[bool, str]:
  """Menjalankan perintah uninstall setelah pengguna memberikan verifikasi."""
  cmd = uninstall_cmd.strip()
  if not cmd:
    return False, "Perintah uninstall kosong."

  try:
    subprocess.Popen(cmd, shell=True)
    return True, f"Uninstaller dijalankan: {cmd}"
  except OSError as e:
    return False, f"Gagal menjalankan uninstaller '{cmd}': {e}"


if __name__ == "__main__":
  found_software = scan_installed_software()
  found_apps = scan_installed_apps()
  print(
      f"Total software: {len(found_software)} | Launchable apps:"
      f" {len(found_apps)}"
  )
  for test_q in (
      "buka kalkulator",
      "tutup notepad",
      "uninstall contoh app",
  ):
    print(
        f"Input: '{test_q}' -> open_q: '{extract_app_query(test_q)}', "
        f"close_q: '{extract_close_app_query(test_q)}', "
        f"uninstall_q: '{extract_uninstall_query(test_q)}'"
    )