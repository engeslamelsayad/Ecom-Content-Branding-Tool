"""Speech to text on our own server: no key, no per-minute bill.

Used when no OpenAI key is connected, or when OpenAI fails. The model
(Whisper large-v3-turbo, int8 on CPU) is downloaded once into storage, which
is the persistent volume in production, and loaded only for the length of one
file: it needs about 2GB of RAM, and RAM is billed while it is held.
"""
from __future__ import annotations

import gc
import logging
import os
import subprocess
import threading
from pathlib import Path

from .config import settings

log = logging.getLogger("ecbt")

SAMPLE_RATE = 16000
# One file at a time: two models at once would double the memory.
_lock = threading.Lock()

# Whisper's well-known filler on music, silence or the wrong language (subtitle
# credits from its training data). Nobody says these in an ad.
HALLUCINATIONS = ("نانسي قنقر", "اشتركوا في القناة", "اشترك في القناة", "amara.org", "subtitles by")


def available() -> bool:
    if not settings.local_transcription:
        return False
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def model_dir() -> Path:
    return settings.storage_dir / "models" / "whisper"


def is_downloaded() -> bool:
    return any(model_dir().rglob("model.bin")) if model_dir().is_dir() else False


def _pcm(path: Path):
    """Mono 16kHz float samples, decoded by our ffmpeg (the one the rest of the
    media code uses) rather than by PyAV, whose newer releases break the
    decoder bundled with faster-whisper."""
    import numpy as np

    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path), "-vn", "-ac", "1",
         "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"],
        capture_output=True, timeout=600)
    if result.returncode != 0:
        raise ValueError("تعذّر قراءة الصوت")
    return np.frombuffer(result.stdout, np.float32)


def keep(text: str, no_speech_prob: float, avg_logprob: float, compression_ratio: float) -> bool:
    """Drop what Whisper invents rather than hears."""
    text = text.strip()
    if not text or any(h in text.lower() for h in HALLUCINATIONS):
        return False
    if no_speech_prob > 0.6 and avg_logprob < -1.0:   # Whisper's own "no speech" rule
        return False
    return compression_ratio <= 2.4                    # a phrase repeated in a loop


def transcribe(path: Path) -> dict:
    """Blocking; run it in a thread. Same shape as OpenAI's verbose_json."""
    from faster_whisper import WhisperModel

    audio = _pcm(path)
    if not len(audio):
        return {"language": None, "segments": [], "engine": f"local:{settings.whisper_model}"}
    with _lock:
        model = WhisperModel(settings.whisper_model, device="cpu", compute_type="int8",
                             download_root=str(model_dir()),
                             cpu_threads=min(os.cpu_count() or 4, 8))
        try:
            # Language is detected, never assumed: a competitor may not speak the
            # operator's dialect, and a forced wrong language makes Whisper invent text.
            segments, info = model.transcribe(audio, vad_filter=True, beam_size=5,
                                              condition_on_previous_text=False)
            kept = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
                    for s in segments
                    if keep(s.text, s.no_speech_prob, s.avg_logprob, s.compression_ratio)]
            language, confidence = info.language, round(float(info.language_probability or 0), 2)
        finally:
            del model
            gc.collect()
    return {"language": language, "language_probability": confidence, "segments": kept,
            "engine": f"local:{settings.whisper_model}"}
