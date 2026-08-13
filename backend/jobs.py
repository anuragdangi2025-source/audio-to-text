"""In-memory job registry with background transcription workers."""

from __future__ import annotations

import asyncio
import logging
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

from backend.config import MAX_CONCURRENT_JOBS, TRANSCRIPT_DIR, UPLOAD_DIR

logger = logging.getLogger(__name__)


class JobStatus(str, Enum):
    UPLOADED = "uploaded"
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def format_eta(seconds: Optional[float]) -> Optional[str]:
    if seconds is None:
        return None
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def format_clock(seconds: Optional[float]) -> Optional[str]:
    if seconds is None:
        return None
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


@dataclass
class Job:
    id: str
    original_filename: str
    stored_filename: str
    content_type: str
    size_bytes: int
    status: JobStatus = JobStatus.UPLOADED
    language: Optional[str] = None
    message: str = "File uploaded successfully."
    progress: float = 0.0
    eta_seconds: Optional[float] = None
    audio_processed_seconds: Optional[float] = None
    duration_seconds: Optional[float] = None
    detected_language: Optional[str] = None
    error: Optional[str] = None
    transcript_filename: Optional[str] = None
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)
    started_at: Optional[str] = None
    completed_at: Optional[str] = None

    @property
    def upload_path(self) -> Path:
        return UPLOAD_DIR / self.stored_filename

    @property
    def transcript_path(self) -> Optional[Path]:
        if not self.transcript_filename:
            return None
        return TRANSCRIPT_DIR / self.transcript_filename

    def touch(self, message: Optional[str] = None) -> None:
        self.updated_at = _utc_now()
        if message is not None:
            self.message = message

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        data["progress_percent"] = round(float(self.progress or 0.0), 1)
        data["eta_human"] = format_eta(self.eta_seconds)
        data["audio_processed_human"] = format_clock(self.audio_processed_seconds)
        data["duration_human"] = format_clock(self.duration_seconds)
        data["has_transcript"] = bool(
            self.status == JobStatus.COMPLETED
            and self.transcript_path
            and self.transcript_path.exists()
        )
        return data


class JobManager:
    """Tracks jobs and runs transcription work in a bounded thread pool."""

    def __init__(self, max_workers: int = MAX_CONCURRENT_JOBS) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="whisper-worker",
        )
        self._transcribe_fn: Optional[Callable[[Job, Callable[[Job, str, float], None]], None]] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def set_transcribe_fn(
        self,
        fn: Callable[[Job, Callable[[Job, str, float], None]], None],
    ) -> None:
        self._transcribe_fn = fn

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def create_job(
        self,
        *,
        original_filename: str,
        stored_filename: str,
        content_type: str,
        size_bytes: int,
    ) -> Job:
        job = Job(
            id=uuid.uuid4().hex,
            original_filename=original_filename,
            stored_filename=stored_filename,
            content_type=content_type or "application/octet-stream",
            size_bytes=size_bytes,
            status=JobStatus.UPLOADED,
            message="File uploaded successfully.",
            progress=0.0,
        )
        with self._lock:
            self._jobs[job.id] = job
        logger.info("Created job %s for %s (%s bytes)", job.id, original_filename, size_bytes)
        return job

    def get_job(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)

    def enqueue(self, job_id: str, language: Optional[str] = None) -> Job:
        if self._transcribe_fn is None:
            raise RuntimeError("Transcription engine is not ready.")

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)

            if job.status in {JobStatus.QUEUED, JobStatus.PROCESSING}:
                raise ValueError("Transcription is already in progress for this job.")

            if not job.upload_path.exists():
                job.status = JobStatus.FAILED
                job.error = "Uploaded media file is missing from disk."
                job.message = job.error
                job.touch()
                raise FileNotFoundError(job.error)

            job.language = language
            job.status = JobStatus.QUEUED
            job.progress = 0.0
            job.eta_seconds = None
            job.audio_processed_seconds = None
            job.error = None
            job.started_at = None
            job.completed_at = None
            job.touch("Queued for transcription...")

        self._executor.submit(self._run_job, job_id)
        return job

    def _update_progress(self, job: Job, message: str, progress: float) -> None:
        with self._lock:
            if job.status in {JobStatus.FAILED, JobStatus.COMPLETED}:
                return
            job.status = JobStatus.PROCESSING
            job.progress = max(0.0, min(100.0, progress))
            job.touch(message)

    def _run_job(self, job_id: str) -> None:
        assert self._transcribe_fn is not None

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = JobStatus.PROCESSING
            job.started_at = _utc_now()
            job.progress = 1.0
            job.eta_seconds = None
            job.touch("Starting transcription...")

        try:
            self._transcribe_fn(job, self._update_progress)
            with self._lock:
                job.status = JobStatus.COMPLETED
                job.progress = 100.0
                job.eta_seconds = 0.0
                job.completed_at = _utc_now()
                job.error = None
                job.touch("Transcription completed.")
            logger.info("Job %s completed", job_id)
        except Exception as exc:  # noqa: BLE001
            err = str(exc) or exc.__class__.__name__
            logger.error("Job %s failed: %s\n%s", job_id, err, traceback.format_exc())
            with self._lock:
                job.status = JobStatus.FAILED
                job.error = err
                job.eta_seconds = None
                job.completed_at = _utc_now()
                job.touch(f"Transcription failed: {err}")

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.pop(job_id, None)
        return job is not None

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


job_manager = JobManager()
