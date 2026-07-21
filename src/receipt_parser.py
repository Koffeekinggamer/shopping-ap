"""Parse grocery receipts from photos using SpaceXAI (xAI) vision."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
from pathlib import Path
from typing import Any, Optional

from .config import XAI_API_KEY, XAI_BASE_URL, XAI_MODEL

RECEIPT_PROMPT = """You are reading a grocery / store purchase receipt photo.

Extract every purchased line item you can read. Return ONLY valid JSON (no markdown):

{
  "store_name": "store name or null",
  "purchase_date": "YYYY-MM-DD or null",
  "items": [
    {
      "name": "product name as on receipt (clean, human readable)",
      "quantity": 1.0,
      "unit": "each or oz or lb etc or null",
      "price": 0.00
    }
  ],
  "notes": "optional short note about confidence / hard-to-read parts"
}

Rules:
- quantity must be a number (default 1 if unknown).
- Prefer household grocery names (e.g. "Milk" not cryptic PLU codes alone).
- If a code and a name both appear, keep the name.
- Skip tax, subtotal, total, payment, change, loyalty lines.
- If the image is not a receipt, return items as [] and explain in notes.
"""


def _image_data_url(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    if mime not in ("image/jpeg", "image/png", "image/jpg"):
        # Streamlit camera is often jpeg; default jpeg for bytes dumps
        mime = "image/jpeg"
    data = path.read_bytes()
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _extract_json(text: str) -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("Empty model response")
    # Strip markdown fences if present
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _normalize_parsed(raw: dict) -> dict[str, Any]:
    items_out: list[dict] = []
    for item in raw.get("items") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        try:
            qty = float(item.get("quantity") or 1)
        except (TypeError, ValueError):
            qty = 1.0
        if qty <= 0:
            qty = 1.0
        price = item.get("price")
        try:
            price = float(price) if price is not None and price != "" else None
        except (TypeError, ValueError):
            price = None
        unit = item.get("unit")
        unit = str(unit).strip() if unit else None
        items_out.append(
            {
                "name": name,
                "quantity": qty,
                "unit": unit or None,
                "price": price,
            }
        )
    return {
        "store_name": (raw.get("store_name") or None),
        "purchase_date": (raw.get("purchase_date") or None),
        "items": items_out,
        "notes": raw.get("notes"),
        "raw": raw,
    }


def parse_receipt_image(path: Path) -> dict[str, Any]:
    """
    Use SpaceXAI vision to parse a receipt image.
    Raises RuntimeError if XAI_API_KEY is missing or the API fails.
    """
    if not XAI_API_KEY:
        raise RuntimeError(
            "XAI_API_KEY is not set. Add it to .env to enable photo receipt reading, "
            "or enter items manually."
        )
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Image not found: {path}")

    from openai import OpenAI
    import httpx

    client = OpenAI(
        api_key=XAI_API_KEY,
        base_url=XAI_BASE_URL,
        timeout=httpx.Timeout(120.0),
    )
    image_url = _image_data_url(path)

    response = client.responses.create(
        model=XAI_MODEL,
        input=[
            {
                "role": "user",
                "content": [
                    {"type": "input_image", "image_url": image_url, "detail": "high"},
                    {"type": "input_text", "text": RECEIPT_PROMPT},
                ],
            }
        ],
    )
    text = getattr(response, "output_text", None)
    if not text:
        # Fallback walk of response structure
        text = str(response)
    parsed = _extract_json(text)
    return _normalize_parsed(parsed)


def vision_available() -> bool:
    return bool(XAI_API_KEY)


def parse_manual_lines(text: str) -> list[dict]:
    """
    Simple manual entry helper.
    Lines like: Milk
                Eggs x12
                Bread 2 loaves
    """
    items: list[dict] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        qty = 1.0
        unit: Optional[str] = None
        name = line
        m = re.match(
            r"^(?P<name>.+?)\s*[x×]\s*(?P<qty>\d+(\.\d+)?)\s*(?P<unit>[a-zA-Z]+)?\s*$",
            line,
            re.I,
        )
        if m:
            name = m.group("name").strip()
            qty = float(m.group("qty"))
            unit = m.group("unit")
        else:
            m2 = re.match(
                r"^(?P<qty>\d+(\.\d+)?)\s+(?P<unit>[a-zA-Z]+)\s+(?P<name>.+)$",
                line,
            )
            if m2:
                qty = float(m2.group("qty"))
                unit = m2.group("unit")
                name = m2.group("name").strip()
            else:
                m3 = re.match(
                    r"^(?P<name>.+?)\s+(?P<qty>\d+(\.\d+)?)\s*(?P<unit>[a-zA-Z]+)?\s*$",
                    line,
                )
                if m3 and not re.search(r"\d", m3.group("name") or ""):
                    name = m3.group("name").strip()
                    qty = float(m3.group("qty"))
                    unit = m3.group("unit")
        items.append({"name": name, "quantity": qty, "unit": unit, "price": None})
    return items
