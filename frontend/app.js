(() => {
  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  const fileMeta = document.getElementById("file-meta");
  const fileNameEl = document.getElementById("file-name");
  const fileSizeEl = document.getElementById("file-size");
  const fileTypeEl = document.getElementById("file-type");
  const transcribeBtn = document.getElementById("transcribe-btn");
  const clearBtn = document.getElementById("clear-btn");
  const uploadStatusEl = document.getElementById("upload-status");
  const jobStatusEl = document.getElementById("job-status");
  const statusMessageEl = document.getElementById("status-message");
  const errorMessageEl = document.getElementById("error-message");
  const progressBar = document.getElementById("progress-bar");
  const progressPercentEl = document.getElementById("progress-percent");
  const etaStatusEl = document.getElementById("eta-status");
  const audioProgressEl = document.getElementById("audio-progress");
  const transcriptView = document.getElementById("transcript-view");
  const copyBtn = document.getElementById("copy-btn");
  const downloadBtn = document.getElementById("download-btn");
  const modelStatusEl = document.getElementById("model-status");

  const ALLOWED_EXT = new Set([
    ".mp3", ".wav", ".m4a", ".mp4", ".webm", ".flac", ".ogg", ".aac", ".mov",
  ]);

  const state = {
    file: null,
    jobId: null,
    transcript: "",
    downloadFilename: "transcript.txt",
    pollTimer: null,
    healthTimer: null,
    busy: false,
    modelReady: false,
  };

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes)) return "—";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let size = bytes;
    let i = 0;
    while (size >= 1024 && i < units.length - 1) {
      size /= 1024;
      i += 1;
    }
    return i === 0 ? `${bytes} ${units[i]}` : `${size.toFixed(2)} ${units[i]}`;
  }

  function extensionOf(name) {
    const idx = name.lastIndexOf(".");
    return idx >= 0 ? name.slice(idx).toLowerCase() : "";
  }

  function setError(message) {
    if (!message) {
      errorMessageEl.textContent = "";
      errorMessageEl.classList.add("hidden");
      return;
    }
    errorMessageEl.textContent = message;
    errorMessageEl.classList.remove("hidden");
  }

  function setProgress(value, etaHuman = null, audioLabel = null) {
    const pct = Math.max(0, Math.min(100, Number(value) || 0));
    progressBar.style.width = `${pct}%`;
    progressPercentEl.textContent = `${pct.toFixed(pct >= 10 ? 0 : 1)}%`;
    etaStatusEl.textContent = etaHuman ? `ETA: ${etaHuman}` : "ETA: —";
    if (audioLabel) {
      audioProgressEl.textContent = audioLabel;
    }
  }

  function updateActionButtons() {
    transcribeBtn.disabled = state.busy || !state.file;
    clearBtn.disabled = state.busy
      ? false
      : !(state.file || state.jobId || state.transcript);
  }

  function setBusy(busy) {
    state.busy = busy;
    updateActionButtons();
  }

  function setModelStatus(health) {
    modelStatusEl.classList.remove("ready", "loading", "failed");
    if (!health) {
      modelStatusEl.textContent = "Cannot reach backend. Is Docker running?";
      modelStatusEl.classList.add("failed");
      state.modelReady = false;
      return;
    }

    if (health.model_ready) {
      state.modelReady = true;
      modelStatusEl.classList.add("ready");
      const mode = health.batched ? "batched" : "standard";
      modelStatusEl.textContent = `Model ready: ${health.model} (${health.device}/${health.compute_type}, ${mode})`;
      return;
    }

    state.modelReady = false;
    if (health.model_error) {
      modelStatusEl.classList.add("failed");
      modelStatusEl.textContent = `Model failed: ${health.model_error}`;
      return;
    }

    modelStatusEl.classList.add("loading");
    modelStatusEl.textContent =
      "Loading Whisper model... You can still select/upload a file.";
  }

  async function refreshHealth() {
    try {
      const response = await fetch("/api/health");
      if (!response.ok) {
        setModelStatus(null);
        return null;
      }
      const health = await response.json();
      setModelStatus(health);
      return health;
    } catch (_) {
      setModelStatus(null);
      return null;
    }
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function resetUi(full = true) {
    stopPolling();
    setError("");
    setProgress(0, null, "Audio processed: —");
    uploadStatusEl.textContent = "Waiting for file";
    jobStatusEl.textContent = "Idle";
    statusMessageEl.textContent = "Select a file to begin.";
    transcriptView.textContent = "No transcript yet.";
    copyBtn.disabled = true;
    downloadBtn.disabled = true;
    state.jobId = null;
    state.transcript = "";
    state.downloadFilename = "transcript.txt";

    if (full) {
      state.file = null;
      fileInput.value = "";
      fileMeta.classList.add("hidden");
      fileNameEl.textContent = "—";
      fileSizeEl.textContent = "—";
      fileTypeEl.textContent = "—";
    }
    setBusy(false);
  }

  function selectFile(file) {
    if (!file) return;
    const ext = extensionOf(file.name);
    if (!ALLOWED_EXT.has(ext)) {
      setError(
        `Unsupported file type (${ext || "unknown"}). Allowed: ${[...ALLOWED_EXT].join(", ")}`,
      );
      return;
    }

    stopPolling();
    state.file = file;
    state.jobId = null;
    state.transcript = "";
    setError("");
    setProgress(0, null, "Audio processed: —");
    fileMeta.classList.remove("hidden");
    fileNameEl.textContent = file.name;
    fileSizeEl.textContent = formatBytes(file.size);
    fileTypeEl.textContent = file.type || ext.replace(".", "") || "unknown";
    uploadStatusEl.textContent = "Ready to upload";
    jobStatusEl.textContent = "Idle";
    statusMessageEl.textContent = state.modelReady
      ? "Click Transcribe to upload and process this file."
      : "File selected. You can click Transcribe now — upload will start, then transcription waits for the model.";
    transcriptView.textContent = "No transcript yet.";
    copyBtn.disabled = true;
    downloadBtn.disabled = true;
    setBusy(false);
  }

  function uploadFile(file) {
    return new Promise((resolve, reject) => {
      uploadStatusEl.textContent = "Uploading...";
      statusMessageEl.textContent = "Streaming file to server disk...";
      setProgress(2, "calculating...", "Audio processed: —");

      const form = new FormData();
      form.append("file", file, file.name);

      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/upload");
      xhr.timeout = 0;

      xhr.upload.onprogress = (event) => {
        if (!event.lengthComputable) return;
        const pct = Math.max(2, Math.min(12, (event.loaded / event.total) * 12));
        setProgress(pct, "Uploading...", "Audio processed: —");
        uploadStatusEl.textContent = `Uploading... ${formatBytes(event.loaded)} / ${formatBytes(event.total)}`;
      };

      xhr.onload = () => {
        let payload = null;
        try {
          payload = JSON.parse(xhr.responseText || "{}");
        } catch (_) {
          payload = null;
        }

        if (xhr.status >= 200 && xhr.status < 300) {
          uploadStatusEl.textContent = "Uploaded";
          setProgress(12, "Starting...", "Audio processed: —");
          resolve(payload);
          return;
        }

        const detail =
          payload?.detail || `Upload failed (${xhr.status || "network error"})`;
        reject(new Error(typeof detail === "string" ? detail : JSON.stringify(detail)));
      };

      xhr.onerror = () => {
        reject(new Error("Upload failed due to a network/browser error. Try again."));
      };

      xhr.ontimeout = () => {
        reject(new Error("Upload timed out. Try again."));
      };

      xhr.send(form);
    });
  }

  async function startTranscription(jobId) {
    jobStatusEl.textContent = "queued";
    statusMessageEl.textContent = "Queued for transcription...";

    const response = await fetch("/api/transcribe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: jobId }),
    });

    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail =
        payload?.detail || `Could not start transcription (${response.status})`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return payload;
  }

  async function waitForModelReady() {
    if (state.modelReady) return true;

    jobStatusEl.textContent = "waiting";
    statusMessageEl.textContent =
      "File uploaded. Waiting for Whisper model to finish loading...";

    const deadline = Date.now() + 60 * 60 * 1000;
    while (Date.now() < deadline) {
      if (!state.busy) return false;
      const health = await refreshHealth();
      if (health?.model_ready) return true;
      if (health?.model_error) {
        throw new Error(`Whisper model failed to load: ${health.model_error}`);
      }
      await new Promise((r) => setTimeout(r, 2000));
    }
    throw new Error("Timed out waiting for Whisper model to become ready.");
  }

  async function fetchJob(jobId) {
    const response = await fetch(`/api/jobs/${jobId}`);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail =
        payload?.detail || `Failed to fetch job status (${response.status})`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return payload;
  }

  async function fetchTranscript(jobId) {
    const response = await fetch(`/api/jobs/${jobId}/transcript`);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail =
        payload?.detail || `Failed to load transcript (${response.status})`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return payload;
  }

  function applyJobUpdate(job) {
    jobStatusEl.textContent = job.status || "unknown";
    statusMessageEl.textContent = job.message || "";

    const pct =
      typeof job.progress_percent === "number"
        ? job.progress_percent
        : typeof job.progress === "number"
          ? job.progress
          : 0;

    let audioLabel = "Audio processed: —";
    if (job.audio_processed_human || job.duration_human) {
      audioLabel = `Audio processed: ${job.audio_processed_human || "0:00"} / ${job.duration_human || "—"}`;
    }

    const eta =
      job.status === "completed"
        ? "Done"
        : job.eta_human
          ? `${job.eta_human} remaining`
          : "calculating...";

    setProgress(pct, eta, audioLabel);

    if (job.download_filename) {
      state.downloadFilename = job.download_filename;
    }
  }

  function pollJob(jobId) {
    stopPolling();
    const tick = async () => {
      try {
        const job = await fetchJob(jobId);
        applyJobUpdate(job);

        if (job.status === "completed") {
          stopPolling();
          const result = await fetchTranscript(jobId);
          state.transcript = result.transcript || "";
          state.downloadFilename =
            result.download_filename || state.downloadFilename;
          transcriptView.textContent = state.transcript.trim()
            ? state.transcript
            : "(No speech detected)";
          copyBtn.disabled = !state.transcript;
          downloadBtn.disabled = false;
          setProgress(100, "Done", audioProgressEl.textContent);
          statusMessageEl.textContent = "Transcription completed.";
          setBusy(false);
        } else if (job.status === "failed") {
          stopPolling();
          setError(job.error || job.message || "Transcription failed.");
          setBusy(false);
        }
      } catch (err) {
        stopPolling();
        setError(err.message || String(err));
        setBusy(false);
      }
    };

    tick();
    state.pollTimer = setInterval(tick, 1000);
  }

  async function onTranscribe() {
    if (!state.file || state.busy) return;

    setBusy(true);
    setError("");
    copyBtn.disabled = true;
    downloadBtn.disabled = true;
    transcriptView.textContent = "Processing...";

    try {
      const uploaded = await uploadFile(state.file);
      state.jobId = uploaded.job_id;
      uploadStatusEl.textContent = `Uploaded (${uploaded.size_human || formatBytes(state.file.size)})`;

      await waitForModelReady();
      if (!state.busy) return;

      await startTranscription(state.jobId);
      jobStatusEl.textContent = "processing";
      statusMessageEl.textContent = "Processing / transcribing...";
      pollJob(state.jobId);
    } catch (err) {
      setError(err.message || String(err));
      transcriptView.textContent = "No transcript yet.";
      setBusy(false);
    }
  }

  async function onClear() {
    const jobId = state.jobId;
    resetUi(true);
    if (!jobId) return;
    try {
      await fetch(`/api/jobs/${jobId}`, { method: "DELETE" });
    } catch (_) {
      // Best-effort cleanup; UI already reset.
    }
  }

  async function onCopy() {
    if (!state.transcript) return;
    try {
      await navigator.clipboard.writeText(state.transcript);
      statusMessageEl.textContent = "Transcript copied to clipboard.";
    } catch (_) {
      setError("Could not copy to clipboard in this browser.");
    }
  }

  function onDownload() {
    if (!state.jobId) return;
    window.location.href = `/api/jobs/${state.jobId}/download`;
  }

  ["dragenter", "dragover"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropzone.classList.add("dragover");
    });
  });

  ["dragleave", "drop"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropzone.classList.remove("dragover");
    });
  });

  dropzone.addEventListener("drop", (e) => {
    const file = e.dataTransfer?.files?.[0];
    selectFile(file);
  });

  dropzone.addEventListener("click", (e) => {
    if (e.target.closest("label") || e.target === fileInput) return;
    fileInput.click();
  });

  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });

  fileInput.addEventListener("change", () => {
    selectFile(fileInput.files?.[0]);
  });

  transcribeBtn.addEventListener("click", onTranscribe);
  clearBtn.addEventListener("click", onClear);
  copyBtn.addEventListener("click", onCopy);
  downloadBtn.addEventListener("click", onDownload);

  resetUi(true);
  refreshHealth();
  state.healthTimer = setInterval(refreshHealth, 5000);
})();
