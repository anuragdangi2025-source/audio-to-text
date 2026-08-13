"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from pathlib import Path


BASE_DIR = Path(os.getenv("APP_BASE_DIR", "/app"))
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", str(DATA_DIR / "uploads")))
TRANSCRIPT_DIR = Path(os.getenv("TRANSCRIPT_DIR", str(DATA_DIR / "transcripts")))

# Default to "base" for much faster CPU transcription. Use "small" for higher accuracy.
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "base").strip().lower()
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu").strip().lower()
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8").strip()
WHISPER_LANGUAGE = os.getenv("WHISPER_LANGUAGE", "en").strip() or None

# Speed knobs (CPU-friendly defaults).
_cpu_threads_raw = os.getenv("WHISPER_CPU_THREADS", "").strip()
WHISPER_CPU_THREADS = (
    max(1, int(_cpu_threads_raw))
    if _cpu_threads_raw
    else max(1, os.cpu_count() or 4)
)
WHISPER_NUM_WORKERS = max(1, int(os.getenv("WHISPER_NUM_WORKERS", "1") or "1"))
WHISPER_BEAM_SIZE = max(1, int(os.getenv("WHISPER_BEAM_SIZE", "1") or "1"))
WHISPER_BATCH_SIZE = max(1, int(os.getenv("WHISPER_BATCH_SIZE", "8") or "8"))
WHISPER_USE_BATCHED = os.getenv("WHISPER_USE_BATCHED", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
WHISPER_VAD_FILTER = os.getenv("WHISPER_VAD_FILTER", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
WHISPER_CONDITION_ON_PREVIOUS_TEXT = os.getenv(
    "WHISPER_CONDITION_ON_PREVIOUS_TEXT", "false"
).strip().lower() in {"1", "true", "yes", "on"}
# Normalize all media to 16kHz mono WAV before Whisper (usually faster for long files).
WHISPER_PREPROCESS_AUDIO = os.getenv("WHISPER_PREPROCESS_AUDIO", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

ALLOWED_MODELS = {"tiny", "base", "small", "medium"}
if WHISPER_MODEL not in ALLOWED_MODELS:
    raise ValueError(
        f"Invalid WHISPER_MODEL={WHISPER_MODEL!r}. "
        f"Allowed values: {', '.join(sorted(ALLOWED_MODELS))}"
    )

MAX_CONCURRENT_JOBS = max(1, int(os.getenv("MAX_CONCURRENT_JOBS", "1")))
UPLOAD_CHUNK_SIZE = max(64 * 1024, int(os.getenv("UPLOAD_CHUNK_SIZE", str(1024 * 1024))))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(50 * 1024 * 1024 * 1024)))  # 50 GiB

ALLOWED_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".m4a",
    ".mp4",
    ".webm",
    ".flac",
    ".ogg",
    ".aac",
    ".mov",
}

ALLOWED_MIME_TYPES = {
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
    "audio/wave",
    "audio/mp4",
    "audio/m4a",
    "audio/x-m4a",
    "audio/aac",
    "audio/flac",
    "audio/x-flac",
    "audio/ogg",
    "audio/webm",
    "video/mp4",
    "video/webm",
    "video/quicktime",
    "video/x-m4v",
    "application/octet-stream",
    "",
}

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))


def ensure_directories() -> None:
    """Create required data directories if they do not exist."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    TRANSCRIPT_DIR.mkdir(parents=True, exist_ok=True)
