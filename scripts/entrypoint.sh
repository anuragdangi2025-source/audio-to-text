#!/bin/sh
set -eu

RUNTIME_CACHE="${HF_HOME:-/app/model-cache}"
MODEL_NAME="${WHISPER_MODEL:-base}"
MARKER_DIR="${RUNTIME_CACHE}/hub/models--Systran--faster-whisper-${MODEL_NAME}"
SNAPSHOTS_DIR="${MARKER_DIR}/snapshots"

mkdir -p "${RUNTIME_CACHE}" /app/data/uploads /app/data/transcripts

if [ -d "${SNAPSHOTS_DIR}" ] && [ -n "$(ls -A "${SNAPSHOTS_DIR}" 2>/dev/null || true)" ]; then
  echo "Whisper model cache already present for ${MODEL_NAME}."
else
  echo "Whisper model (${MODEL_NAME}) will download into ${RUNTIME_CACHE} on first load (persisted via volume)."
fi

exec uvicorn backend.main:app --host 0.0.0.0 --port "${PORT:-8000}" --timeout-keep-alive 300
