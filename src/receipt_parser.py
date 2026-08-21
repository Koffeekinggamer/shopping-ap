"""Parse grocery receipts from photos using SpaceXAI (xAI) vision."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
from pathlib import Path
from typing import Any, Optional

from .config import XAI_API_KEY, XAI_BASE_URL, XAI_MODEL
from .product_filter import split_restock_items

_GROCERY_ONLY_RULES = """
Only include food, drinks, and perishable / restockable grocery products
(produce, meat, dairy, bakery, frozen, pantry, pet food, baby food).
SKIP clothing, shoes, accessories, electronics, toys, housewares, gift cards,
fuel, and other one-off merchandise — do not list those at all.
"""

RECEIPT_PROMPT = """You are reading a grocery / store purchase receipt photo.

Extract purchased line items you can read. Return ONLY valid JSON (no markdown):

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
""" + _GROCERY_ONLY_RULES + """- If the image is not a receipt, return items as [] and explain in notes.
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
    kept, skipped = split_restock_items(items_out)
    notes = str(raw.get("notes") or "").strip()
    if skipped:
        skip_txt = "Skipped non-food: " + ", ".join(skipped[:12])
        notes = f"{notes} {skip_txt}".strip() if notes else skip_txt
    return {
        "store_name": (raw.get("store_name") or None),
        "purchase_date": (raw.get("purchase_date") or None),
        "items": kept,
        "skipped_items": skipped,
        "notes": notes or None,
        "raw": raw,
    }


MULTI_RECEIPT_PROMPT = """You are reading one or more photos of a grocery / store purchase receipt.
Photos may be the front, back, or extra pages of the SAME receipt (or a long receipt in sections).

Extract purchased line items you can read. Merge across photos. Return ONLY valid JSON (no markdown):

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
- Deduplicate the same line if it appears in overlapping photos (keep it once).
""" + _GROCERY_ONLY_RULES + """- If the images are not a receipt, return items as [] and explain in notes.
"""


def _client():
    from openai import OpenAI
    import httpx

    if not XAI_API_KEY:
        raise RuntimeError(
            "XAI_API_KEY is not set. Add it to .env to enable photo receipt reading, "
            "or enter items manually."
        )
    return OpenAI(
        api_key=XAI_API_KEY,
        base_url=XAI_BASE_URL,
        timeout=httpx.Timeout(180.0),
    )


def _response_text(response: Any) -> str:
    text = getattr(response, "output_text", None)
    if text:
        return text
    return str(response)


def parse_receipt_image(path: Path) -> dict[str, Any]:
    """
    Use SpaceXAI vision to parse a receipt image.
    Raises RuntimeError if XAI_API_KEY is missing or the API fails.
    """
    return parse_receipt_images([path])


def parse_receipt_images(paths: list[Path]) -> dict[str, Any]:
    """Parse one or more receipt photos in a single vision call when possible."""
    files = [Path(p) for p in paths]
    if not files:
        raise ValueError("No receipt images to parse.")
    missing = [p for p in files if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"Image not found: {missing[0]}")

    try:
        return _parse_images_together(files)
    except Exception:
        if len(files) == 1:
            raise
        parts = []
        errors = []
        for path in files:
            try:
                parts.append(parse_receipt_image_single(path))
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
        if not parts:
            raise RuntimeError("Could not read any photos. " + "; ".join(errors))
        merged = merge_parsed_receipts(parts)
        if errors:
            note = merged.get("notes") or ""
            skipped = "Skipped " + "; ".join(errors)
            merged["notes"] = f"{note} {skipped}".strip()
        return merged


def parse_receipt_image_single(path: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Image not found: {path}")
    client = _client()
    response = client.responses.create(
        model=XAI_MODEL,
        input=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_image",
                        "image_url": _image_data_url(path),
                        "detail": "high",
                    },
                    {"type": "input_text", "text": RECEIPT_PROMPT},
                ],
            }
        ],
    )
    parsed = _extract_json(_response_text(response))
    return _normalize_parsed(parsed)


def _parse_images_together(paths: list[Path]) -> dict[str, Any]:
    client = _client()
    content: list[dict[str, Any]] = []
    for path in paths:
        content.append(
            {
                "type": "input_image",
                "image_url": _image_data_url(path),
                "detail": "high",
            }
        )
    prompt = MULTI_RECEIPT_PROMPT if len(paths) > 1 else RECEIPT_PROMPT
    content.append({"type": "input_text", "text": prompt})
    response = client.responses.create(
        model=XAI_MODEL,
        input=[{"role": "user", "content": content}],
    )
    parsed = _extract_json(_response_text(response))
    return _normalize_parsed(parsed)


def merge_parsed_receipts(parsed_list: list[dict]) -> dict[str, Any]:
    """Concatenate items from separately parsed photos into one receipt draft."""
    items: list[dict] = []
    skipped: list[str] = []
    stores: list[str] = []
    dates: list[str] = []
    notes: list[str] = []
    raws: list[Any] = []
    for parsed in parsed_list:
        if not isinstance(parsed, dict):
            continue
        items.extend(parsed.get("items") or [])
        skipped.extend(parsed.get("skipped_items") or [])
        store = parsed.get("store_name")
        if store:
            stores.append(str(store))
        day = parsed.get("purchase_date")
        if day:
            dates.append(str(day)[:10])
        note = parsed.get("notes")
        if note:
            notes.append(str(note))
        if parsed.get("raw") is not None:
            raws.append(parsed.get("raw"))
    return {
        "store_name": stores[0] if stores else None,
        "purchase_date": dates[0] if dates else None,
        "items": items,
        "skipped_items": skipped,
        "notes": " · ".join(notes) if notes else None,
        "raw": {"parts": raws} if raws else {},
    }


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
