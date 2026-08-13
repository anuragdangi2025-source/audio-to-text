"""Shared helpers for safe filenames, validation, and formatting."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from backend.config import ALLOWED_EXTENSIONS, ALLOWED_MIME_TYPES


_UNSAFE_CHARS = re.compile(r"[^\w\s.\-()]+", re.UNICODE)
_MULTI_SPACE = re.compile(r"\s+")


def get_extension(filename: str) -> str:
    return Path(filename).suffix.lower()


def is_allowed_extension(filename: str) -> bool:
    return get_extension(filename) in ALLOWED_EXTENSIONS


def is_allowed_mime(content_type: str | None) -> bool:
    if content_type is None:
        return True
    mime = content_type.split(";")[0].strip().lower()
    return mime in ALLOWED_MIME_TYPES


def sanitize_original_filename(filename: str) -> str:
    """Return a display/safe original basename without path components."""
    name = Path(filename).name
    name = name.replace("\x00", "")
    name = _UNSAFE_CHARS.sub("", name)
    name = _MULTI_SPACE.sub(" ", name).strip(" .")
    if not name:
        name = "audio"
    # Preserve extension if still present after sanitization.
    if not Path(name).suffix and Path(filename).suffix:
        name = f"{name}{Path(filename).suffix.lower()}"
    return name[:240]


def make_stored_filename(original_filename: str) -> str:
    """Generate a unique on-disk filename that avoids collisions/path traversal."""
    safe = sanitize_original_filename(original_filename)
    ext = get_extension(safe)
    stem = Path(safe).stem[:80] or "audio"
    stem = re.sub(r"[^\w.\-]+", "_", stem)
    return f"{uuid.uuid4().hex}_{stem}{ext}"


def format_bytes(num_bytes: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(num_bytes)
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


def transcript_download_name(original_filename: str) -> str:
    """nvidia 3 kubernetes cloud.mp3 -> nvidia 3 kubernetes cloud.txt"""
    safe = sanitize_original_filename(original_filename)
    return f"{Path(safe).stem}.txt"
