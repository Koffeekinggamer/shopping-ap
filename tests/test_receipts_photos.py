"""Photo compression and multi-receipt merge."""

from __future__ import annotations

import base64
import io

from PIL import Image

from src.image_prep import compress_image_bytes, decode_capture_photos
from src.receipt_parser import merge_parsed_receipts


def _jpeg_bytes(width: int, height: int, quality: int = 95) -> bytes:
    img = Image.new("RGB", (width, height), (240, 240, 245))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def test_compress_shrinks_large_image():
    original = _jpeg_bytes(3000, 2000)
    out = compress_image_bytes(original)
    result = Image.open(io.BytesIO(out))
    assert max(result.size) <= 1600
    assert result.format == "JPEG"
    assert len(out) < len(original)


def test_compress_keeps_small_image_reasonable():
    original = _jpeg_bytes(800, 600)
    out = compress_image_bytes(original)
    result = Image.open(io.BytesIO(out))
    assert result.size[0] == 800
    assert result.size[1] == 600


def test_decode_capture_photos():
    payload = {
        "done": True,
        "nonce": "abc",
        "photos": [
            {"name": "a.jpg", "data": base64.b64encode(b"hello").decode("ascii")},
            {"name": "empty.jpg", "data": ""},
            {"name": "skip"},
        ],
    }
    blobs = decode_capture_photos(payload)
    assert blobs == [b"hello"]


def test_merge_parsed_receipts_concatenates_pages():
    first = {
        "store_name": "Kroger",
        "purchase_date": "2026-08-01",
        "items": [{"name": "Milk", "quantity": 1, "unit": "gal", "price": 3.5}],
        "notes": "page 1",
        "raw": {"n": 1},
    }
    second = {
        "store_name": None,
        "purchase_date": None,
        "items": [{"name": "Eggs", "quantity": 12, "unit": None, "price": None}],
        "notes": "page 2",
        "raw": {"n": 2},
    }
    merged = merge_parsed_receipts([first, second])
    assert merged["store_name"] == "Kroger"
    assert merged["purchase_date"] == "2026-08-01"
    assert [i["name"] for i in merged["items"]] == ["Milk", "Eggs"]
    assert "page 1" in (merged["notes"] or "")
    assert "page 2" in (merged["notes"] or "")
