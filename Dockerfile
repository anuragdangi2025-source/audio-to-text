# Lightweight runtime image — Whisper model is NOT baked in.
# Model downloads once into the ./model-cache volume on first start.

FROM python:3.11-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        cmake \
        pkg-config \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt \
    && find /opt/venv -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null || true \
    && find /opt/venv -type d -name 'tests' -exec rm -rf {} + 2>/dev/null || true \
    && find /opt/venv -type d -name 'test' -exec rm -rf {} + 2>/dev/null || true \
    && find /opt/venv -type f -name '*.pyc' -delete \
    && find /opt/venv -type f -name '*.pyo' -delete \
    && find /opt/venv -type f \( -name '*.md' -o -name '*.txt' -o -name 'LICENSE*' \) -delete 2>/dev/null || true


FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    APP_BASE_DIR=/app \
    DATA_DIR=/app/data \
    UPLOAD_DIR=/app/data/uploads \
    TRANSCRIPT_DIR=/app/data/transcripts \
    HF_HOME=/app/model-cache \
    HUGGINGFACE_HUB_CACHE=/app/model-cache/hub \
    TRANSFORMERS_CACHE=/app/model-cache/transformers \
    WHISPER_MODEL=base \
    WHISPER_DEVICE=cpu \
    WHISPER_COMPUTE_TYPE=int8 \
    WHISPER_LANGUAGE=en \
    WHISPER_BEAM_SIZE=1 \
    WHISPER_VAD_FILTER=true \
    WHISPER_CONDITION_ON_PREVIOUS_TEXT=false \
    WHISPER_USE_BATCHED=true \
    WHISPER_BATCH_SIZE=8 \
    WHISPER_PREPROCESS_AUDIO=true \
    MAX_CONCURRENT_JOBS=1 \
    PORT=8000

WORKDIR /app

# FFmpeg only (no recommends) for audio/video decode.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && apt-get purge -y --auto-remove \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*

COPY --from=builder /opt/venv /opt/venv
COPY backend ./backend
COPY frontend ./frontend
COPY scripts/entrypoint.sh /app/scripts/entrypoint.sh

RUN chmod +x /app/scripts/entrypoint.sh \
    && mkdir -p /app/data/uploads /app/data/transcripts /app/model-cache

EXPOSE 8000

ENTRYPOINT ["/app/scripts/entrypoint.sh"]
