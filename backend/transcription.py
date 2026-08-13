"""faster-whisper model lifecycle and incremental transcription."""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from backend.config import (
    TRANSCRIPT_DIR,
    WHISPER_BATCH_SIZE,
    WHISPER_BEAM_SIZE,
    WHISPER_COMPUTE_TYPE,
    WHISPER_CONDITION_ON_PREVIOUS_TEXT,
    WHISPER_CPU_THREADS,
    WHISPER_DEVICE,
    WHISPER_LANGUAGE,
    WHISPER_MODEL,
    WHISPER_NUM_WORKERS,
    WHISPER_PREPROCESS_AUDIO,
    WHISPER_USE_BATCHED,
    WHISPER_VAD_FILTER,
)
from backend.jobs import Job
from backend.utils import transcript_download_name

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[Job, str, float], None]


class TranscriptionEngine:
    """Loads Whisper once and transcribes media from disk."""

    def __init__(self) -> None:
        self._model = None
        self._pipeline = None
        self._model_name = WHISPER_MODEL
        self._device = WHISPER_DEVICE
        self._compute_type = WHISPER_COMPUTE_TYPE
        self._loading = False
        self._load_error: Optional[str] = None
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return self._model is not None

    @property
    def loading(self) -> bool:
        return self._loading and self._model is None

    @property
    def load_error(self) -> Optional[str]:
        return self._load_error

    def status(self) -> dict:
        if self.ready:
            state = "ready"
        elif self._load_error:
            state = "failed"
        elif self._loading:
            state = "loading"
        else:
            state = "idle"
        return {
            "state": state,
            "ready": self.ready,
            "loading": self.loading,
            "error": self._load_error,
            "model": self._model_name,
            "device": self._device,
            "compute_type": self._compute_type,
            "cpu_threads": WHISPER_CPU_THREADS,
            "beam_size": WHISPER_BEAM_SIZE,
            "vad_filter": WHISPER_VAD_FILTER,
            "batched": bool(self._pipeline is not None),
            "batch_size": WHISPER_BATCH_SIZE if self._pipeline is not None else None,
        }

    def load_async(self) -> None:
        with self._lock:
            if self._model is not None or self._loading:
                return
            self._loading = True
            self._load_error = None

        thread = threading.Thread(target=self.load, name="whisper-model-loader", daemon=True)
        thread.start()

    def load(self) -> None:
        with self._lock:
            if self._model is not None:
                return
            self._loading = True
            self._load_error = None

        try:
            from faster_whisper import WhisperModel

            logger.info(
                "Loading Whisper model=%s device=%s compute_type=%s cpu_threads=%s batched=%s",
                self._model_name,
                self._device,
                self._compute_type,
                WHISPER_CPU_THREADS,
                WHISPER_USE_BATCHED,
            )
            model = WhisperModel(
                self._model_name,
                device=self._device,
                compute_type=self._compute_type,
                cpu_threads=WHISPER_CPU_THREADS,
                num_workers=WHISPER_NUM_WORKERS,
            )

            pipeline = None
            if WHISPER_USE_BATCHED:
                try:
                    from faster_whisper import BatchedInferencePipeline

                    pipeline = BatchedInferencePipeline(model=model)
                    logger.info("Batched inference enabled (batch_size=%s)", WHISPER_BATCH_SIZE)
                except Exception:  # noqa: BLE001
                    logger.exception("Batched pipeline unavailable; falling back to standard mode")

            with self._lock:
                self._model = model
                self._pipeline = pipeline
                self._loading = False
                self._load_error = None
            logger.info("Whisper model loaded and cached in memory.")
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._model = None
                self._pipeline = None
                self._loading = False
                self._load_error = str(exc) or exc.__class__.__name__
            logger.exception("Failed to load Whisper model")
            raise

    def transcribe_job(self, job: Job, on_progress: ProgressCallback) -> None:
        if self._model is None:
            raise RuntimeError("Whisper model is not loaded.")

        media_path = job.upload_path
        if not media_path.exists():
            raise FileNotFoundError(f"Media file not found: {media_path.name}")

        language = job.language or WHISPER_LANGUAGE
        work_dir = Path(tempfile.mkdtemp(prefix=f"whisper_{job.id}_"))
        audio_path = media_path

        try:
            on_progress(job, "Preparing media...", 3.0)
            started = time.monotonic()

            # Normalize to 16k mono WAV for faster/stabler Whisper decode on long interviews.
            if WHISPER_PREPROCESS_AUDIO or media_path.suffix.lower() != ".wav":
                on_progress(job, "Converting audio with FFmpeg...", 8.0)
                audio_path = work_dir / "audio.wav"
                self._extract_audio(media_path, audio_path)

            on_progress(job, "Transcribing... 0%", 10.0)

            transcribe_kwargs = {
                "language": language,
                "beam_size": WHISPER_BEAM_SIZE,
                "best_of": 1,
                "vad_filter": WHISPER_VAD_FILTER,
                "vad_parameters": {
                    "min_silence_duration_ms": 400,
                    "speech_pad_ms": 200,
                },
                "condition_on_previous_text": WHISPER_CONDITION_ON_PREVIOUS_TEXT,
                "word_timestamps": False,
            }

            if self._pipeline is not None:
                segments, info = self._pipeline.transcribe(
                    str(audio_path),
                    batch_size=WHISPER_BATCH_SIZE,
                    **transcribe_kwargs,
                )
            else:
                segments, info = self._model.transcribe(
                    str(audio_path),
                    **transcribe_kwargs,
                )

            duration = getattr(info, "duration", None)
            detected = getattr(info, "language", None)
            job.duration_seconds = float(duration) if duration is not None else None
            job.detected_language = detected

            transcript_name = f"{job.id}_{transcript_download_name(job.original_filename)}"
            if not transcript_name.endswith(".txt"):
                transcript_name = f"{transcript_name}.txt"

            transcript_path = TRANSCRIPT_DIR / transcript_name
            line_count = 0

            with open(transcript_path, "w", encoding="utf-8") as out:
                for segment in segments:
                    line = f"[{segment.start:.2f} - {segment.end:.2f}] {segment.text.strip()}"
                    out.write(line + "\n")
                    out.flush()
                    line_count += 1

                    audio_pos = float(segment.end)
                    job.audio_processed_seconds = audio_pos
                    elapsed = time.monotonic() - started

                    if duration and duration > 0:
                        audio_frac = min(1.0, max(0.0, audio_pos / float(duration)))
                        pct = 10.0 + (audio_frac * 85.0)
                        if audio_frac >= 0.02:
                            total_est = elapsed / audio_frac
                            job.eta_seconds = max(0.0, total_est - elapsed)
                        else:
                            job.eta_seconds = None
                        msg = (
                            f"Transcribing... {audio_frac * 100:.0f}% "
                            f"({_clock(audio_pos)} / {_clock(float(duration))})"
                        )
                    else:
                        pct = min(95.0, 10.0 + line_count * 0.8)
                        job.eta_seconds = None
                        msg = f"Transcribing... {line_count} segment(s)"

                    # Update every segment so UI % / ETA stays fresh.
                    on_progress(job, msg, pct)

            if line_count == 0:
                with open(transcript_path, "w", encoding="utf-8") as out:
                    out.write("")
                job.eta_seconds = 0.0
                on_progress(job, "No speech detected in the media file.", 95.0)

            job.transcript_filename = transcript_name
            job.eta_seconds = 0.0
            on_progress(job, "Finalizing transcript...", 98.0)
            logger.info(
                "Job %s wrote %s segments to %s in %.1fs",
                job.id,
                line_count,
                transcript_path.name,
                time.monotonic() - started,
            )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    @staticmethod
    def _extract_audio(source: Path, destination: Path) -> None:
        """Fast mono 16kHz WAV extract/normalize."""
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            "0",
            "-i",
            str(source),
            "-vn",
            "-sn",
            "-dn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(destination),
        ]
        try:
            result = subprocess.run(
                cmd,
                check=False,
                capture_output=True,
                text=True,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                "FFmpeg is not available inside the container. Rebuild the Docker image."
            ) from exc

        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "Unknown FFmpeg error").strip()
            if len(detail) > 800:
                detail = detail[-800:]
            raise RuntimeError(f"FFmpeg failed to extract audio: {detail}")

        if not destination.exists() or destination.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced an empty audio file. The media may be corrupt.")


def _clock(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


engine = TranscriptionEngine()
