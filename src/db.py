"""SQLite persistence for receipts, lists, recipes, and purchase history."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator, Optional

from .config import DB_PATH, ensure_dirs
from .normalize import display_name, normalize_name
from .product_filter import is_restock_item, split_restock_items


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS receipts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                image_path TEXT,
                store_name TEXT,
                purchase_date TEXT,
                notes TEXT,
                raw_json TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS receipt_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                receipt_id INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                quantity REAL NOT NULL DEFAULT 1,
                unit TEXT,
                price REAL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS shopping_lists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS shopping_list_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                list_id INTEGER NOT NULL REFERENCES shopping_lists(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                quantity REAL NOT NULL DEFAULT 1,
                unit TEXT,
                source TEXT NOT NULL DEFAULT 'history',
                reason TEXT,
                checked INTEGER NOT NULL DEFAULT 0,
                checked_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS recipes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                notes TEXT,
                servings REAL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS recipe_ingredients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                quantity REAL NOT NULL DEFAULT 1,
                unit TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_receipt_items_norm
                ON receipt_items(normalized_name);
            CREATE INDEX IF NOT EXISTS idx_list_items_list
                ON shopping_list_items(list_id);
            CREATE INDEX IF NOT EXISTS idx_list_items_checked
                ON shopping_list_items(checked);
            """
        )
    purge_non_food_history()


def row_to_dict(row: Optional[sqlite3.Row]) -> Optional[dict]:
    if row is None:
        return None
    return dict(row)


# ── Receipts ──────────────────────────────────────────────────────────────


def purge_non_food_history() -> int:
    """Drop clothes and other non-grocery lines already stored in receipt history."""
    deleted = 0
    with connect() as conn:
        rows = conn.execute("SELECT id, name FROM receipt_items").fetchall()
        for row in rows:
            if not is_restock_item(row["name"]):
                conn.execute(
                    "DELETE FROM receipt_items WHERE id = ?",
                    (int(row["id"]),),
                )
                deleted += 1
    return deleted


def add_receipt(
    *,
    image_path: Optional[str],
    store_name: Optional[str],
    purchase_date: Optional[str],
    notes: Optional[str],
    raw: Optional[dict],
    items: list[dict],
) -> int:
    created = _now()
    items, skipped = split_restock_items(items)
    if skipped:
        skip_txt = "Skipped non-food: " + ", ".join(skipped[:12])
        notes = f"{notes} {skip_txt}".strip() if notes else skip_txt
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO receipts (image_path, store_name, purchase_date, notes, raw_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                image_path,
                store_name,
                purchase_date or date.today().isoformat(),
                notes,
                json.dumps(raw or {}, default=str),
                created,
            ),
        )
        receipt_id = int(cur.lastrowid)
        for item in items:
            name = display_name(str(item.get("name") or "").strip())
            if not name:
                continue
            qty = float(item.get("quantity") or 1)
            if qty <= 0:
                qty = 1.0
            conn.execute(
                """
                INSERT INTO receipt_items
                    (receipt_id, name, normalized_name, quantity, unit, price, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    receipt_id,
                    name,
                    normalize_name(name),
                    qty,
                    (item.get("unit") or "") or None,
                    item.get("price"),
                    created,
                ),
            )
        return receipt_id


def list_receipts(limit: int = 50) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT r.*,
                   (SELECT COUNT(*) FROM receipt_items i WHERE i.receipt_id = r.id) AS item_count
            FROM receipts r
            ORDER BY COALESCE(r.purchase_date, r.created_at) DESC, r.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_receipt_items(receipt_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM receipt_items
            WHERE receipt_id = ?
            ORDER BY id
            """,
            (receipt_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def delete_receipt(receipt_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM receipts WHERE id = ?", (receipt_id,))


def purchase_history() -> list[dict]:
    """Each receipt line as a purchase event for the algorithm."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT
                i.name,
                i.normalized_name,
                i.quantity,
                i.unit,
                COALESCE(r.purchase_date, substr(r.created_at, 1, 10)) AS purchase_date,
                r.store_name,
                r.id AS receipt_id
            FROM receipt_items i
            JOIN receipts r ON r.id = i.receipt_id
            ORDER BY purchase_date ASC, i.id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


# ── Shopping lists ─────────────────────────────────────────────────────────


def get_active_list() -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT * FROM shopping_lists
            WHERE status = 'active'
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        return row_to_dict(row)


def get_list_items(list_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM shopping_list_items
            WHERE list_id = ?
            ORDER BY checked ASC, name COLLATE NOCASE ASC
            """,
            (list_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def set_item_checked(item_id: int, checked: bool) -> None:
    with connect() as conn:
        conn.execute(
            """
            UPDATE shopping_list_items
            SET checked = ?, checked_at = ?
            WHERE id = ?
            """,
            (1 if checked else 0, _now() if checked else None, item_id),
        )


def archive_list(list_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE shopping_lists SET status = 'archived' WHERE id = ?",
            (list_id,),
        )


def create_shopping_list(items: list[dict], notes: Optional[str] = None) -> int:
    """Archive any active list, then create a new active list with items."""
    created = _now()
    with connect() as conn:
        conn.execute(
            "UPDATE shopping_lists SET status = 'archived' WHERE status = 'active'"
        )
        cur = conn.execute(
            """
            INSERT INTO shopping_lists (created_at, status, notes)
            VALUES (?, 'active', ?)
            """,
            (created, notes),
        )
        list_id = int(cur.lastrowid)
        for item in items:
            name = display_name(str(item.get("name") or "").strip())
            if not name:
                continue
            qty = float(item.get("quantity") or 1)
            if qty <= 0:
                qty = 1.0
            conn.execute(
                """
                INSERT INTO shopping_list_items
                    (list_id, name, normalized_name, quantity, unit, source, reason, checked, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    list_id,
                    name,
                    normalize_name(name),
                    qty,
                    (item.get("unit") or "") or None,
                    item.get("source") or "history",
                    item.get("reason"),
                    created,
                ),
            )
        return list_id


def add_manual_list_item(
    list_id: int,
    name: str,
    quantity: float = 1.0,
    unit: Optional[str] = None,
) -> None:
    name = display_name(name)
    if not name:
        return
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO shopping_list_items
                (list_id, name, normalized_name, quantity, unit, source, reason, checked, created_at)
            VALUES (?, ?, ?, ?, ?, 'manual', 'Added by hand', 0, ?)
            """,
            (list_id, name, normalize_name(name), max(quantity, 0.01), unit, _now()),
        )


def get_unchecked_from_latest_list() -> list[dict]:
    """Unchecked items from the most recent list (active or archived)."""
    with connect() as conn:
        latest = conn.execute(
            """
            SELECT id FROM shopping_lists
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        if not latest:
            return []
        rows = conn.execute(
            """
            SELECT name, normalized_name, quantity, unit, source, reason
            FROM shopping_list_items
            WHERE list_id = ? AND checked = 0
            ORDER BY id
            """,
            (int(latest["id"]),),
        ).fetchall()
        return [dict(r) for r in rows]


def list_past_lists(limit: int = 20) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT l.*,
                   (SELECT COUNT(*) FROM shopping_list_items i WHERE i.list_id = l.id) AS total_items,
                   (SELECT COUNT(*) FROM shopping_list_items i
                    WHERE i.list_id = l.id AND i.checked = 1) AS checked_items
            FROM shopping_lists l
            ORDER BY l.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


# ── Recipes ───────────────────────────────────────────────────────────────


def add_recipe(
    name: str,
    ingredients: list[dict],
    notes: Optional[str] = None,
    servings: Optional[float] = None,
) -> int:
    created = _now()
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO recipes (name, notes, servings, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (display_name(name), notes, servings, created),
        )
        recipe_id = int(cur.lastrowid)
        for ing in ingredients:
            iname = display_name(str(ing.get("name") or "").strip())
            if not iname:
                continue
            conn.execute(
                """
                INSERT INTO recipe_ingredients
                    (recipe_id, name, normalized_name, quantity, unit)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    recipe_id,
                    iname,
                    normalize_name(iname),
                    float(ing.get("quantity") or 1),
                    (ing.get("unit") or "") or None,
                ),
            )
        return recipe_id


def list_recipes() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT r.*,
                   (SELECT COUNT(*) FROM recipe_ingredients i WHERE i.recipe_id = r.id) AS ingredient_count
            FROM recipes r
            ORDER BY r.name COLLATE NOCASE
            """
        ).fetchall()
        return [dict(r) for r in rows]


def get_recipe_ingredients(recipe_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM recipe_ingredients
            WHERE recipe_id = ?
            ORDER BY id
            """,
            (recipe_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def delete_recipe(recipe_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))


def get_recipe_ingredient_totals(recipe_ids: list[int]) -> list[dict]:
    if not recipe_ids:
        return []
    placeholders = ",".join("?" * len(recipe_ids))
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT name, normalized_name, unit, SUM(quantity) AS quantity
            FROM recipe_ingredients
            WHERE recipe_id IN ({placeholders})
            GROUP BY normalized_name, unit
            ORDER BY name COLLATE NOCASE
            """,
            tuple(recipe_ids),
        ).fetchall()
        return [dict(r) for r in rows]


def stats_summary() -> dict[str, Any]:
    with connect() as conn:
        receipts = conn.execute("SELECT COUNT(*) AS c FROM receipts").fetchone()["c"]
        items = conn.execute("SELECT COUNT(*) AS c FROM receipt_items").fetchone()["c"]
        recipes = conn.execute("SELECT COUNT(*) AS c FROM recipes").fetchone()["c"]
        lists = conn.execute("SELECT COUNT(*) AS c FROM shopping_lists").fetchone()["c"]
        return {
            "receipts": receipts,
            "receipt_items": items,
            "recipes": recipes,
            "lists": lists,
            "db_path": str(DB_PATH),
        }
