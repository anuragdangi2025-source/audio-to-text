"""FastAPI application: upload, async transcription jobs, transcript APIs."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import aiofiles
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.config import (
    ALLOWED_EXTENSIONS,
    MAX_UPLOAD_BYTES,
    TRANSCRIPT_DIR,
    UPLOAD_CHUNK_SIZE,
    UPLOAD_DIR,
    WHISPER_COMPUTE_TYPE,
    WHISPER_DEVICE,
    WHISPER_LANGUAGE,
    WHISPER_MODEL,
    ensure_directories,
)
from backend.jobs import JobStatus, job_manager
from backend.transcription import engine
from backend.utils import (
    format_bytes,
    is_allowed_extension,
    is_allowed_mime,
    make_stored_filename,
    sanitize_original_filename,
    transcript_download_name,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("audio_to_text")

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class TranscribeRequest(BaseModel):
    job_id: str = Field(..., min_length=8, max_length=64)
    language: Optional[str] = Field(
        default=None,
        description="Optional language code (e.g. en). Defaults to server WHISPER_LANGUAGE.",
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_directories()
    job_manager.set_transcribe_fn(engine.transcribe_job)
    logger.info(
        "Starting up | model=%s device=%s compute_type=%s language=%s uploads=%s transcripts=%s",
        WHISPER_MODEL,
        WHISPER_DEVICE,
        WHISPER_COMPUTE_TYPE,
        WHISPER_LANGUAGE,
        UPLOAD_DIR,
        TRANSCRIPT_DIR,
    )
    # Load model in background so the UI/API are available immediately.
    engine.load_async()
    yield
    job_manager.shutdown()
    logger.info("Shutdown complete")


app = FastAPI(
    title="AI Audio to Text",
    description="Local Dockerized faster-whisper transcription service",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/api/health")
async def health() -> dict:
    model_status = engine.status()
    return {
        "status": "ok" if model_status["ready"] else "starting",
        "model": WHISPER_MODEL,
        "device": WHISPER_DEVICE,
        "compute_type": WHISPER_COMPUTE_TYPE,
        "language": WHISPER_LANGUAGE,
        "model_ready": model_status["ready"],
        "model_loading": model_status["loading"],
        "model_state": model_status["state"],
        "model_error": model_status["error"],
        "batched": model_status.get("batched", False),
        "batch_size": model_status.get("batch_size"),
        "allowed_extensions": sorted(ALLOWED_EXTENSIONS),
        "max_upload_bytes": MAX_UPLOAD_BYTES,
        "max_upload_human": format_bytes(MAX_UPLOAD_BYTES),
    }


@app.post("/api/upload")
async def upload_media(file: UploadFile = File(...)) -> JSONResponse:
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided.")

    original_filename = sanitize_original_filename(file.filename)
    if not is_allowed_extension(original_filename):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported file type for '{original_filename}'. "
                f"Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
            ),
        )

    content_type = file.content_type or "application/octet-stream"
    # Extension is the primary check; browsers often send odd/empty MIME types.
    if not is_allowed_mime(content_type):
        logger.warning(
            "Unusual MIME type %s for %s — allowing based on extension",
            content_type,
            original_filename,
        )
        content_type = "application/octet-stream"

    stored_filename = make_stored_filename(original_filename)
    destination = UPLOAD_DIR / stored_filename

    # Stream multipart upload directly to disk — never load the whole file into RAM.
    size_bytes = 0
    try:
        async with aiofiles.open(destination, "wb") as out:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                size_bytes += len(chunk)
                if size_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"Upload exceeds configured MAX_UPLOAD_BYTES "
                            f"({format_bytes(MAX_UPLOAD_BYTES)}). "
                            "Raise MAX_UPLOAD_BYTES in docker-compose.yml if needed."
                        ),
                    )
                await out.write(chunk)
    except HTTPException:
        if destination.exists():
            destination.unlink(missing_ok=True)
        raise
    except OSError as exc:
        if destination.exists():
            destination.unlink(missing_ok=True)
        logger.exception("Upload failed due to filesystem error")
        raise HTTPException(
            status_code=507,
            detail=f"Failed to store upload (disk full or permission error): {exc}",
        ) from exc
    finally:
        await file.close()

    if size_bytes == 0:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    job = job_manager.create_job(
        original_filename=original_filename,
        stored_filename=stored_filename,
        content_type=content_type,
        size_bytes=size_bytes,
    )

    return JSONResponse(
        {
            "job_id": job.id,
            "original_filename": job.original_filename,
            "size_bytes": job.size_bytes,
            "size_human": format_bytes(job.size_bytes),
            "content_type": job.content_type,
            "status": job.status.value,
            "message": job.message,
        }
    )


@app.post("/api/transcribe")
async def start_transcription(payload: TranscribeRequest) -> JSONResponse:
    job = job_manager.get_job(payload.job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    if not engine.ready:
        if engine.load_error:
            raise HTTPException(
                status_code=503,
                detail=f"Whisper model failed to load: {engine.load_error}",
            )
        raise HTTPException(
            status_code=503,
            detail="Whisper model is still downloading/loading. Please wait and try again.",
        )

    language = (payload.language or WHISPER_LANGUAGE or None)
    if language is not None:
        language = language.strip() or None

    try:
        job = job_manager.enqueue(payload.job_id, language=language)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found.") from None
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return JSONResponse(
        {
            "job_id": job.id,
            "status": job.status.value,
            "message": job.message,
            "language": job.language,
        }
    )


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str) -> JSONResponse:
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    data = job.to_dict()
    data["size_human"] = format_bytes(job.size_bytes)
    data["download_filename"] = transcript_download_name(job.original_filename)
    return JSONResponse(data)


@app.get("/api/jobs/{job_id}/transcript")
async def get_transcript(job_id: str) -> JSONResponse:
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    if job.status == JobStatus.FAILED:
        raise HTTPException(
            status_code=409,
            detail=job.error or "Transcription failed.",
        )

    if job.status != JobStatus.COMPLETED or not job.transcript_path:
        raise HTTPException(
            status_code=409,
            detail=f"Transcript not ready. Current status: {job.status.value}",
        )

    path = job.transcript_path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Transcript file missing on disk.")

    # Read from disk (already written incrementally during processing).
    text = path.read_text(encoding="utf-8")
    return JSONResponse(
        {
            "job_id": job.id,
            "original_filename": job.original_filename,
            "download_filename": transcript_download_name(job.original_filename),
            "transcript": text,
        }
    )


@app.get("/api/jobs/{job_id}/download")
async def download_transcript(job_id: str) -> FileResponse:
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    if job.status != JobStatus.COMPLETED or not job.transcript_path:
        raise HTTPException(
            status_code=409,
            detail=f"Transcript not ready. Current status: {job.status.value}",
        )

    path = job.transcript_path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Transcript file missing on disk.")

    filename = transcript_download_name(job.original_filename)
    return FileResponse(
        path,
        media_type="text/plain; charset=utf-8",
        filename=filename,
    )


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str) -> JSONResponse:
    """Clear a job and remove its upload/transcript files from disk."""
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    if job.status in {JobStatus.QUEUED, JobStatus.PROCESSING}:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a job while transcription is in progress.",
        )

    # Remove files safely within data directories only.
    for path in (job.upload_path, job.transcript_path):
        if path is None:
            continue
        try:
            resolved = path.resolve()
            if resolved.is_relative_to(UPLOAD_DIR.resolve()) or resolved.is_relative_to(
                TRANSCRIPT_DIR.resolve()
            ):
                if resolved.is_file():
                    resolved.unlink(missing_ok=True)
        except OSError:
            logger.warning("Failed to remove %s", path, exc_info=True)

    job_manager.delete_job(job_id)
    return JSONResponse({"job_id": job_id, "deleted": True})


@app.get("/")
async def index_page() -> FileResponse:
    index_file = FRONTEND_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Frontend not found.")
    return FileResponse(index_file)


# Serve remaining static assets (CSS/JS). API routes above take precedence.
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
else:
    logger.warning("Frontend directory not found at %s", FRONTEND_DIR)
