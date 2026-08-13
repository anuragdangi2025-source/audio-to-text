# AI Audio to Text

Local Dockerized web app that converts audio/video files into timestamped text using [faster-whisper](https://github.com/SYSTRAN/faster-whisper).

Runs entirely inside Docker — you do **not** need Python, Whisper, or FFmpeg installed on the host. Copy this folder to any machine with Docker and run it.

## Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Mac / Windows / Linux)

## Quick start

From this project directory:

```bash
docker compose up --build
```

Open:

```text
http://localhost:8000
```

First startup downloads the Whisper model into `./model-cache` (persisted). Later restarts reuse that cache.

## What you can do in the UI

1. Drag & drop or browse an audio/video file
2. Click **Transcribe**
3. Watch upload + transcription status
4. View the timestamped transcript
5. Copy or download `<original-filename>.txt`

Supported formats: `.mp3`, `.wav`, `.m4a`, `.mp4`, `.webm`, `.flac`, `.ogg`, `.aac`, `.mov`

## Speed tips

Default model is now **`base`** (much faster on CPU than `small`).

Runtime speed defaults:

- Batched inference (`WHISPER_USE_BATCHED=true`)
- `beam_size=1` (greedy decoding)
- VAD filter skips silence
- Audio is normalized once with FFmpeg (16 kHz mono WAV) before Whisper
- UI shows **% complete** + **ETA remaining**

Want more accuracy (slower)?

```bash
WHISPER_MODEL=small docker compose up --build
```

Want maximum speed?

```bash
WHISPER_MODEL=tiny docker compose up --build
```

Also increase Docker Desktop CPUs/Memory (Settings → Resources).

## Large files

There is **no small artificial app limit** (10/50/100 MB). The app is configured to accept large interview recordings (50–250+ MB and beyond, depending on host disk/RAM).

- Uploads are **streamed to disk** in chunks (not loaded fully into Python memory)
- Transcription reads media from disk
- Transcript lines are written **incrementally** to disk
- Soft ceiling defaults to **50 GiB** via `MAX_UPLOAD_BYTES` (change in `docker-compose.yml` if needed)

For very large/long files, increase Docker Desktop memory/CPU (see below).

## Project layout

```text
audio-to-text/
├── backend/
│   ├── main.py            # FastAPI routes
│   ├── transcription.py   # faster-whisper + FFmpeg
│   ├── jobs.py            # async job queue / status
│   ├── config.py
│   └── utils.py
├── frontend/
│   ├── index.html
│   ├── app.js
│   └── style.css
├── data/
│   ├── uploads/           # uploaded media (Docker volume)
│   └── transcripts/       # generated .txt files (Docker volume)
├── model-cache/           # Whisper model cache (Docker volume, created at runtime)
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── README.md
```

## Configuration

Environment variables (set in `docker-compose.yml` or a `.env` file next to it):

| Variable | Default | Description |
|---|---|---|
| `WHISPER_MODEL` | `small` | `tiny`, `base`, `small`, or `medium` |
| `WHISPER_DEVICE` | `cpu` | Use `cpu` for local Mac/Docker CPU |
| `WHISPER_COMPUTE_TYPE` | `int8` | Good default for CPU |
| `WHISPER_LANGUAGE` | `en` | Default language (backend is ready for other codes later) |
| `MAX_CONCURRENT_JOBS` | `1` | Parallel transcription jobs |
| `MAX_UPLOAD_BYTES` | `53687091200` | Soft max upload size (50 GiB) |

Example — use a smaller/faster model:

```bash
WHISPER_MODEL=base docker compose up --build
```

Or edit `docker-compose.yml`.

## Storage locations

Inside the container:

- Uploads: `/app/data/uploads`
- Transcripts: `/app/data/transcripts`
- Model cache: `/app/model-cache`

On the host (relative to this project folder — portable on any machine):

- `./data/uploads`
- `./data/transcripts`
- `./model-cache`

No host user home paths are hard-coded.

## API overview

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Health + model info |
| `POST` | `/api/upload` | Stream upload media to disk |
| `POST` | `/api/transcribe` | Queue transcription job `{ "job_id": "..." }` |
| `GET` | `/api/jobs/{job_id}` | Poll status |
| `GET` | `/api/jobs/{job_id}/transcript` | JSON transcript |
| `GET` | `/api/jobs/{job_id}/download` | Download `.txt` |
| `DELETE` | `/api/jobs/{job_id}` | Cleanup job files |

Job statuses: `uploaded` → `queued` → `processing` → `completed` / `failed`

## Common commands

Stop:

```bash
docker compose down
```

Rebuild after code changes:

```bash
docker compose up --build
```

View logs:

```bash
docker compose logs -f
```

Rebuild from scratch (image only; keeps `./data` and `./model-cache`):

```bash
docker compose build --no-cache
docker compose up
```

## Docker Desktop resources

For long interviews (1–2+ hours) or large files (200+ MB):

1. Open **Docker Desktop → Settings → Resources**
2. Increase **Memory** (8 GB+ recommended; 12–16 GB better for `small`/`medium`)
3. Increase **CPUs** if available
4. Ensure enough free disk for uploads + model cache

## Transcript format

```text
[0.00 - 4.52] Hello everyone.
[4.52 - 8.31] Today we are discussing Kubernetes.
[8.31 - 12.45] Let's talk about system design.
```

Download name matches the original stem, e.g. `interview cloud.mp3` → `interview cloud.txt`.

## Troubleshooting

### Model download is slow / fails on first run

- Needs network on first start to fetch the Whisper model
- Check logs: `docker compose logs -f`
- Cache persists in `./model-cache` after success

### FFmpeg / video extraction errors

- Confirm the container has FFmpeg: `docker compose exec audio-to-text ffmpeg -version`
- Try a different source file; corrupt containers/codecs can fail extraction
- `.mp4` / `.mov` are converted to WAV before transcription

### Whisper / transcription failures

- Check logs for the job error message
- Try `WHISPER_MODEL=tiny` to validate the pipeline quickly
- Ensure Docker has enough RAM
- Corrupt or silent audio may produce an empty transcript

### Upload seems stuck

- Large files take time to stream; watch the UI upload status
- Check host disk space under `./data`
- Confirm Docker Desktop has enough disk allocated

### Container restarted mid-job

- In-memory job status is lost on restart
- Uploaded files / finished transcripts under `./data` remain
- Re-upload and transcribe again if a job was interrupted

### Port already in use

Change the host port mapping in `docker-compose.yml`:

```yaml
ports:
  - "8080:8000"
```

Then open `http://localhost:8080`.

## Notes

- Designed for **local** use
- Model is loaded **once** at container startup (not per request)
- CPU `int8` by default; architecture can later use GPU by changing `WHISPER_DEVICE` / compute type and image
- Basic validation: extension, MIME (best-effort), safe filenames, no path traversal, concurrent job limit
