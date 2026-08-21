"""Generate shopping lists from purchase frequency + unchecked carryover."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any, Optional

from . import db
from .config import DEFAULT_INTERVAL_DAYS, MIN_HISTORY_PURCHASES, RESTOCK_THRESHOLD
from .normalize import display_name, normalize_name
from .product_filter import is_restock_item


def _parse_day(value: str) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        try:
            return datetime.fromisoformat(value).date()
        except ValueError:
            return None


def _avg_interval_days(days: list[date]) -> float:
    if len(days) < 2:
        return DEFAULT_INTERVAL_DAYS
    ordered = sorted(days)
    gaps = [(ordered[i] - ordered[i - 1]).days for i in range(1, len(ordered))]
    gaps = [g for g in gaps if g > 0]
    if not gaps:
        return DEFAULT_INTERVAL_DAYS
    return sum(gaps) / len(gaps)


def history_recommendations(today: Optional[date] = None) -> list[dict]:
    """
    Recommend restocks from receipt history.
    Uses average purchase interval and average quantity per trip.
    """
    today = today or date.today()
    events = db.purchase_history()
    by_item: dict[str, list[dict]] = defaultdict(list)
    for ev in events:
        if not is_restock_item(ev.get("name") or ""):
            continue
        key = ev["normalized_name"] or normalize_name(ev["name"])
        if key:
            by_item[key].append(ev)

    recs: list[dict] = []
    for key, rows in by_item.items():
        dates: list[date] = []
        qty_by_day: dict[date, float] = defaultdict(float)
        display = display_name(rows[-1]["name"])
        unit = rows[-1].get("unit")
        for r in rows:
            d = _parse_day(r.get("purchase_date") or "")
            if not d:
                continue
            dates.append(d)
            qty_by_day[d] += float(r.get("quantity") or 1)
            display = display_name(r["name"])
            if r.get("unit"):
                unit = r["unit"]

        if not dates:
            continue

        unique_days = sorted(set(dates))
        trip_qtys = [qty_by_day[d] for d in unique_days]
        avg_qty = sum(trip_qtys) / len(trip_qtys) if trip_qtys else 1.0
        avg_qty = max(round(avg_qty, 2), 0.25)
        last = unique_days[-1]
        days_since = (today - last).days
        interval = _avg_interval_days(unique_days)
        threshold_days = interval * RESTOCK_THRESHOLD

        # Single purchase: still suggest after DEFAULT_INTERVAL
        if len(unique_days) < MIN_HISTORY_PURCHASES:
            due = days_since >= DEFAULT_INTERVAL_DAYS
            confidence = "low"
            reason = (
                f"Bought once on {last.isoformat()} ({days_since}d ago); "
                f"suggesting restock after ~{int(DEFAULT_INTERVAL_DAYS)} days"
            )
        else:
            due = days_since >= threshold_days
            confidence = "high" if len(unique_days) >= 3 else "medium"
            reason = (
                f"Usually every ~{interval:.0f} days; last bought {days_since}d ago "
                f"({last.isoformat()}), avg qty {avg_qty:g}"
            )

        if not due:
            continue

        recs.append(
            {
                "name": display,
                "normalized_name": key,
                "quantity": avg_qty,
                "unit": unit,
                "source": "history",
                "reason": reason,
                "confidence": confidence,
                "days_since": days_since,
                "interval_days": interval,
            }
        )

    recs.sort(key=lambda r: (-r["days_since"], r["name"].lower()))
    return recs


def merge_list_candidates(
    history_items: list[dict],
    carryover_items: list[dict],
    recipe_items: Optional[list[dict]] = None,
) -> list[dict]:
    """
    Merge history + unchecked carryover + optional recipes.
    Same normalized item → quantities add when both carryover and algorithm apply.
    """
    merged: dict[str, dict] = {}

    def _add(item: dict, source_label: str) -> None:
        key = item.get("normalized_name") or normalize_name(item.get("name") or "")
        if not key:
            return
        qty = float(item.get("quantity") or 1)
        if qty <= 0:
            qty = 1.0
        name = display_name(item.get("name") or key)
        unit = item.get("unit")
        reason = item.get("reason") or ""

        if key not in merged:
            merged[key] = {
                "name": name,
                "normalized_name": key,
                "quantity": qty,
                "unit": unit,
                "source": source_label,
                "reason": reason,
                "parts": [source_label],
            }
            return

        existing = merged[key]
        existing["quantity"] = round(float(existing["quantity"]) + qty, 2)
        if unit and not existing.get("unit"):
            existing["unit"] = unit
        if source_label not in existing["parts"]:
            existing["parts"].append(source_label)
        # Prefer a readable combined source + reason
        existing["source"] = "+".join(existing["parts"])
        bits = [r for r in [existing.get("reason"), reason] if r]
        # de-dupe reason snippets
        seen = set()
        uniq = []
        for b in bits:
            if b not in seen:
                seen.add(b)
                uniq.append(b)
        existing["reason"] = " | ".join(uniq)
        # Prefer longer/better display name
        if len(name) > len(existing["name"]):
            existing["name"] = name

    for h in history_items:
        _add(h, "history")

    for c in carryover_items:
        item = dict(c)
        if not item.get("reason"):
            item["reason"] = "Not checked off last list — carried forward"
        _add(item, "carryover")

    for r in recipe_items or []:
        item = dict(r)
        if not item.get("reason"):
            item["reason"] = "From selected recipe(s)"
        _add(item, "recipe")

    out = list(merged.values())
    for row in out:
        row.pop("parts", None)
        row["quantity"] = max(round(float(row["quantity"]), 2), 0.25)
    out.sort(key=lambda x: x["name"].lower())
    return out


def generate_list(
    *,
    include_history: bool = True,
    include_carryover: bool = True,
    recipe_ids: Optional[list[int]] = None,
    notes: Optional[str] = None,
) -> dict[str, Any]:
    """Build recommendations, persist a new active shopping list, return details."""
    history_items = history_recommendations() if include_history else []
    carryover = db.get_unchecked_from_latest_list() if include_carryover else []
    carryover = [c for c in carryover if is_restock_item(c.get("name") or "")]
    recipe_items: list[dict] = []
    if recipe_ids:
        recipe_items = db.get_recipe_ingredient_totals(recipe_ids)
        for r in recipe_items:
            r["reason"] = "From selected recipe(s)"
            r["source"] = "recipe"

    merged = merge_list_candidates(history_items, carryover, recipe_items)
    if not merged:
        return {
            "list_id": None,
            "items": [],
            "message": (
                "Nothing to put on a list yet. Add a few receipts first "
                "(or leave items unchecked on a prior list)."
            ),
        }

    list_id = db.create_shopping_list(merged, notes=notes)
    return {
        "list_id": list_id,
        "items": merged,
        "history_count": len(history_items),
        "carryover_count": len(carryover),
        "recipe_count": len(recipe_items),
        "message": f"Created list with {len(merged)} item(s).",
    }
