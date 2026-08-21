"""Shrink receipt photos before storage and vision API calls."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

MAX_SIDE = 1600
JPEG_QUALITY = 78


def compress_image_bytes(
    data: bytes,
    *,
    max_side: int = MAX_SIDE,
    quality: int = JPEG_QUALITY,
) -> bytes:
    """Return an oriented, resized JPEG. No-ops small images besides convert/orient."""
    with Image.open(io.BytesIO(data)) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        elif img.mode == "L":
            img = img.convert("RGB")
        w, h = img.size
        longest = max(w, h)
        if longest > max_side:
            scale = max_side / float(longest)
            img = img.resize(
                (max(1, int(w * scale)), max(1, int(h * scale))),
                Image.Resampling.LANCZOS,
            )
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=quality, optimize=True)
        return out.getvalue()


def save_compressed_jpeg(data: bytes, dest: Path) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(compress_image_bytes(data))
    return dest


def decode_capture_photos(payload: dict[str, Any] | None) -> list[bytes]:
    """Decode base64 JPEGs from the photo-capture component."""
    if not payload:
        return []
    out: list[bytes] = []
    for photo in payload.get("photos") or []:
        if not isinstance(photo, dict):
            continue
        data = photo.get("data") or ""
        if not data:
            continue
        try:
            out.append(base64.b64decode(data, validate=False))
        except Exception:
            continue
    return out
