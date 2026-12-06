import io
import threading
import time
import wave
import numpy as np
import sounddevice as sd
import speech_recognition as sr


def _calc_rms(recording: np.ndarray) -> float:
  """Menghitung nilai RMS energi suara dari array PCM int16."""
  if recording is None or recording.size == 0:
    return 0.0
  return float(np.sqrt(np.mean(recording.astype(np.float32) ** 2)))


def _has_speech_energy(
    recording: np.ndarray, threshold: float = 450.0
) -> bool:
  """Deteksi energi suara sederhana (RMS) agar tidak mengirim ke API saat hening."""
  return _calc_rms(recording) >= threshold


def _transcribe_pcm(
    recording: np.ndarray,
    language: str = "id-ID",
    sample_rate: int = 16000,
) -> tuple[bool, str]:
  """Mengonversi array PCM int16 menjadi teks menggunakan Google Speech Recognition."""
  if recording is None or recording.size == 0 or np.max(np.abs(recording)) == 0:
    return False, "Tidak ada sinyal suara yang terdeteksi."

  wav_buffer = io.BytesIO()
  with wave.open(wav_buffer, "wb") as wf:
    wf.setnchannels(1)
    wf.setsampwidth(2)  # int16 = 2 bytes per sample
    wf.setframerate(sample_rate)
    wf.writeframes(recording.tobytes())
  wav_buffer.seek(0)

  recognizer = sr.Recognizer()
  recognizer.energy_threshold = 300
  recognizer.dynamic_energy_threshold = True

  try:
    with sr.AudioFile(wav_buffer) as source:
      audio_data = recognizer.record(source)
    text = recognizer.recognize_google(audio_data, language=language).strip()
    if not text:
      return False, "Suara terdengar, tetapi teks tidak terbaca."
    return True, text
  except sr.UnknownValueError:
    return False, "Maaf, suara tidak cukup jelas untuk dikenali."
  except sr.RequestError as e:
    return (
        False,
        f"Layanan pengenalan suara gagal dihubungi (cek koneksi internet): {e}",
    )
  except Exception as e:
    return False, f"Terjadi kesalahan saat memproses suara: {e}"


def listen_once(
    language: str = "id-ID",
    duration: float = 5.0,
    sample_rate: int = 16000,
) -> tuple[bool, str]:
  """Merekam suara satu kali dari mikrofon lalu mengubahnya menjadi teks."""
  try:
    recording = sd.rec(
        int(duration * sample_rate),
        samplerate=sample_rate,
        channels=1,
        dtype="int16",
    )
    sd.wait()
  except Exception as e:
    return False, f"Gagal merekam suara dari mikrofon: {e}"

  return _transcribe_pcm(recording, language=language, sample_rate=sample_rate)


def _record_adaptive_chunk(
    stop_event: threading.Event,
    chunk_duration: float,
    sample_rate: int,
    energy_threshold: float,
    max_extra_sec: float = 2.5,
) -> np.ndarray | None:
  """Merekam potongan suara dan memperpanjang sedikit jika pembicaraan masih aktif."""
  frames = [
      sd.rec(
          int(chunk_duration * sample_rate),
          samplerate=sample_rate,
          channels=1,
          dtype="int16",
      )
  ]
  sd.wait()

  if stop_event.is_set():
    return None

  # Jika bagian akhir rekaman masih mengandung suara cukup kuat, tambah sedikit durasi
  tail_samples = min(frames[0].shape[0], int(0.8 * sample_rate))
  extra_recorded = 0.0
  step_sec = 0.8

  while (
      not stop_event.is_set()
      and extra_recorded < max_extra_sec
      and tail_samples > 0
      and _has_speech_energy(frames[-1][-tail_samples:], threshold=energy_threshold * 0.85)
  ):
    extra_chunk = sd.rec(
        int(step_sec * sample_rate),
        samplerate=sample_rate,
        channels=1,
        dtype="int16",
    )
    sd.wait()
    frames.append(extra_chunk)
    extra_recorded += step_sec

  if stop_event.is_set():
    return None

  return np.concatenate(frames, axis=0)


def listen_loop(
    stop_event: threading.Event,
    on_transcript,
    language: str = "id-ID",
    chunk_duration: float = 3.5,
    sample_rate: int = 16000,
    energy_threshold: float = 450.0,
    on_error=None,
):
  """Loop mendengarkan suara secara terus-menerus sampai `stop_event` di-set."""
  consecutive_net_errors = 0

  while not stop_event.is_set():
    try:
      recording = _record_adaptive_chunk(
          stop_event=stop_event,
          chunk_duration=chunk_duration,
          sample_rate=sample_rate,
          energy_threshold=energy_threshold,
      )
    except Exception as e:
      if on_error and not stop_event.is_set():
        on_error(f"Gagal merekam suara di mode Always Voice: {e}")
      time.sleep(1.0)
      continue

    if stop_event.is_set() or recording is None:
      break

    # Lewati transkripsi jika ruangan hening / hanya noise rendah
    if not _has_speech_energy(recording, threshold=energy_threshold):
      continue

    ok, result = _transcribe_pcm(
        recording, language=language, sample_rate=sample_rate
    )
    if stop_event.is_set():
      break

    if ok and result:
      consecutive_net_errors = 0
      on_transcript(result)
    elif "gagal dihubungi" in result.lower():
      consecutive_net_errors += 1
      if on_error and consecutive_net_errors in (1, 3):
        on_error(result)
      time.sleep(min(6.0, 1.5 * consecutive_net_errors))