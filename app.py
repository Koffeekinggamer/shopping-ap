"""
Domus Shopping — receipt-powered grocery lists for the household.
Login: Domus / 1208 (override with APP_USERNAME / APP_PASSWORD).
"""

from __future__ import annotations

import html
import json
import sys
from datetime import date, datetime
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import db
from src.config import APP_PASSWORD, APP_USERNAME, UPLOADS_DIR, ensure_dirs
from src.image_prep import decode_capture_photos, save_compressed_jpeg
from src.list_generator import generate_list, history_recommendations
from src.photo_capture import photo_capture_widget
from src.product_filter import split_restock_items
from src.receipt_parser import parse_manual_lines, parse_receipt_images, vision_available

st.set_page_config(
    page_title="Domus Shopping",
    page_icon="🛒",
    layout="wide",
    initial_sidebar_state="collapsed",
)

_THEME_CSS = (ROOT / "static" / "theme.css").read_text(encoding="utf-8")
st.markdown(f"<style>\n{_THEME_CSS}\n</style>", unsafe_allow_html=True)


def _init() -> None:
    ensure_dirs()
    db.init_db()
    if "authenticated" not in st.session_state:
        st.session_state.authenticated = False
    if "parsed_draft" not in st.session_state:
        st.session_state.parsed_draft = None
    if "draft_image_path" not in st.session_state:
        st.session_state.draft_image_path = None
    if "draft_image_paths" not in st.session_state:
        st.session_state.draft_image_paths = []
    if "last_capture_nonce" not in st.session_state:
        st.session_state.last_capture_nonce = None
    if "capture_generation" not in st.session_state:
        st.session_state.capture_generation = 0
    if "list_version" not in st.session_state:
        st.session_state.list_version = 0
    if "generate_flash" not in st.session_state:
        st.session_state.generate_flash = None


def login_page() -> None:
    st.markdown(
        """
        <div class="domus-hero">
          <h1>🛒 Domus Shopping</h1>
          <p>Receipts in → smart lists out. Built for your kitchen rhythm.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    col, _ = st.columns([1, 1])
    with col:
        with st.form("login_form"):
            st.subheader("Sign in")
            user = st.text_input("Username", value="", autocomplete="username")
            pw = st.text_input(
                "Password", type="password", value="", autocomplete="current-password"
            )
            submitted = st.form_submit_button("Enter", use_container_width=True, type="primary")
            if submitted:
                # Username is case-insensitive; strip whitespace on both fields
                ok_user = user.strip().lower() == APP_USERNAME.strip().lower()
                ok_pw = pw.strip() == APP_PASSWORD.strip()
                if ok_user and ok_pw:
                    st.session_state.authenticated = True
                    st.rerun()
                else:
                    st.error("That username or password doesn’t match.")
                    st.caption("Hint: username **Domus** (any capitalization) · password **1208**")


def save_upload(file_bytes: bytes, suffix: str = ".jpg") -> Path:
    ensure_dirs()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = UPLOADS_DIR / f"receipt-{stamp}.jpg"
    save_compressed_jpeg(file_bytes, path)
    return path


def _draft_image_path_value() -> str | None:
    paths = list(st.session_state.get("draft_image_paths") or [])
    if not paths and st.session_state.get("draft_image_path"):
        paths = [st.session_state.draft_image_path]
    if not paths:
        return None
    if len(paths) == 1:
        return str(paths[0])
    return json.dumps(paths)


def _clear_photo_draft(*, reset_widget: bool = False) -> None:
    st.session_state.parsed_draft = None
    st.session_state.draft_image_path = None
    st.session_state.draft_image_paths = []
    if reset_widget:
        st.session_state.capture_generation = int(st.session_state.capture_generation) + 1
        st.session_state.last_capture_nonce = None


def render_checklist(active: dict) -> None:
    items = db.get_list_items(int(active["id"]))
    if not items:
        st.info("This list is empty.")
        return

    remaining = [i for i in items if not i["checked"]]
    done = [i for i in items if i["checked"]]
    c1, c2, c3 = st.columns(3)
    c1.metric("To buy", len(remaining))
    c2.metric("In cart", len(done))
    c3.metric("Total", len(items))

    st.caption(
        "Tap to check off. Unchecked items carry into the next Generate List "
        "(quantities stack if history also wants more)."
    )

    version = int(st.session_state.get("list_version") or 0)
    for item in items:
        key = f"chk_{version}_{active['id']}_{item['id']}"
        unit = f" {item['unit']}" if item.get("unit") else ""
        qty = item.get("quantity")
        qty_txt = f"{qty:g}{unit}" if qty else ""
        title = item["name"]
        if qty_txt:
            title = f"{item['name']} · {qty_txt}"
        done_cls = "done" if item["checked"] else ""
        reason = item.get("reason") or ""
        src = item.get("source") or ""
        title_h = html.escape(title)
        reason_h = html.escape(reason)
        src_h = html.escape(src)

        # Mobile card: checkbox + title on one row, meta underneath
        left, right = st.columns([0.14, 0.86])
        with left:
            checked = st.checkbox(
                "done",
                value=bool(item["checked"]),
                key=key,
                label_visibility="collapsed",
            )
        with right:
            meta = f"<div class='item-meta'>{reason_h}</div>" if reason_h else ""
            pill = f"<span class='source-pill'>{src_h}</span>" if src_h else ""
            st.markdown(
                f"""
                <div class="list-card {done_cls}">
                  <div class="item-title">{title_h}</div>
                  {meta}
                  {pill}
                </div>
                """,
                unsafe_allow_html=True,
            )
        if checked != bool(item["checked"]):
            db.set_item_checked(int(item["id"]), checked)
            st.rerun()


def tab_shopping_list() -> None:
    st.subheader("Shopping list")

    with st.expander("Generate List settings", expanded=True):
        include_history = st.checkbox(
            "Use purchase frequency from receipts",
            value=True,
            help="Items that are due based on how often you usually buy them.",
        )
        include_carryover = st.checkbox(
            "Carry over unchecked items from the last list",
            value=True,
        )
        recipes = db.list_recipes()
        recipe_map = {f"{r['name']} (#{r['id']})": int(r["id"]) for r in recipes}
        selected = st.multiselect(
            "Add ingredients from recipes (optional)",
            options=list(recipe_map.keys()),
        )
        recipe_ids = [recipe_map[s] for s in selected]

        if st.button("✨ Generate List", type="primary", use_container_width=True):
            result = generate_list(
                include_history=include_history,
                include_carryover=include_carryover,
                recipe_ids=recipe_ids or None,
            )
            if result.get("list_id"):
                st.session_state.list_version = int(st.session_state.list_version) + 1
                st.session_state.generate_flash = result["message"]
                st.rerun()
            else:
                st.warning(result.get("message") or "No items generated.")

    # Fetch after generate so the checklist always matches the latest list.
    active = db.get_active_list()
    recs = history_recommendations()

    flash = st.session_state.generate_flash
    if flash:
        st.success(flash)
        st.session_state.generate_flash = None

    with st.expander("Preview: what history thinks you need", expanded=not active):
        if not recs:
            st.write(
                "No restock suggestions yet. Upload a few receipts over time so the app "
                "can learn your rhythm."
            )
        else:
            st.dataframe(
                [
                    {
                        "Item": r["name"],
                        "Qty": r["quantity"],
                        "Unit": r.get("unit") or "",
                        "Why": r["reason"],
                    }
                    for r in recs
                ],
                use_container_width=True,
                hide_index=True,
                key=f"history_preview_{st.session_state.list_version}",
            )

    if active:
        st.markdown(
            f"**Recommended list** · updated {active['created_at']}"
        )
        render_checklist(active)

        st.divider()
        st.markdown("#### Add one more item")
        with st.form("manual_add"):
            a1, a2, a3 = st.columns([3, 1, 1])
            m_name = a1.text_input("Item name")
            m_qty = a2.number_input("Qty", min_value=0.25, value=1.0, step=0.25)
            m_unit = a3.text_input("Unit", placeholder="each")
            if st.form_submit_button("Add to list"):
                if m_name.strip():
                    db.add_manual_list_item(
                        int(active["id"]), m_name, float(m_qty), m_unit or None
                    )
                    st.rerun()
                else:
                    st.error("Enter an item name.")
    else:
        st.info("No active list yet. Capture some receipts, then press **Generate List**.")

    past = db.list_past_lists(8)
    if past:
        with st.expander("Past lists"):
            for pl in past:
                st.write(
                    f"#{pl['id']} · {pl['created_at']} · {pl['status']} · "
                    f"{pl['checked_items']}/{pl['total_items']} checked"
                )


def _process_receipt_photos(blobs: list[bytes]) -> None:
    paths: list[str] = []
    for blob in blobs:
        paths.append(str(save_upload(blob)))
    st.session_state.draft_image_paths = paths
    st.session_state.draft_image_path = paths[0] if paths else None
    if vision_available():
        with st.spinner(
            f"Reading {len(paths)} photo{'s' if len(paths) != 1 else ''}…"
        ):
            try:
                parsed = parse_receipt_images([Path(p) for p in paths])
                st.session_state.parsed_draft = parsed
                found = len(parsed.get("items") or [])
                skipped = parsed.get("skipped_items") or []
                msg = (
                    f"Found {found} grocery item(s) across "
                    f"{len(paths)} photo{'s' if len(paths) != 1 else ''}. Review below."
                )
                if skipped:
                    msg += " Skipped non-food: " + ", ".join(str(s) for s in skipped[:8])
                    if len(skipped) > 8:
                        msg += "…"
                st.success(msg)
            except Exception as exc:
                st.session_state.parsed_draft = {
                    "store_name": None,
                    "purchase_date": date.today().isoformat(),
                    "items": [],
                    "notes": str(exc),
                    "raw": {},
                }
                st.error(f"Could not parse automatically: {exc}")
    else:
        st.session_state.parsed_draft = {
            "store_name": None,
            "purchase_date": date.today().isoformat(),
            "items": [],
            "notes": "Manual entry (no API key)",
            "raw": {},
        }
        st.info("Photos saved. Enter the items manually in the form below.")


def tab_receipts() -> None:
    st.subheader("Receipts")
    st.caption(
        "Take or add as many photos as you need. They shrink on your phone and "
        "aren’t read until you tap **Done — read receipts**. "
        "Only food, drinks, and perishable groceries are saved — clothes and "
        "other one-off items are skipped."
    )

    if not vision_available():
        st.warning(
            "Photo AI reading is off until you set **XAI_API_KEY** in a `.env` file "
            "(see `.env.example`). You can still add receipt items by typing them below."
        )

    mode = st.radio(
        "How are you adding this receipt?",
        ["📷 Photos", "⌨️ Type items"],
        horizontal=True,
    )

    if mode == "📷 Photos":
        if st.session_state.parsed_draft is None:
            result = photo_capture_widget(
                key=f"capture_{st.session_state.capture_generation}"
            )
            nonce = result.get("nonce") if isinstance(result, dict) else None
            if (
                isinstance(result, dict)
                and result.get("done")
                and nonce
                and nonce != st.session_state.last_capture_nonce
            ):
                st.session_state.last_capture_nonce = nonce
                blobs = decode_capture_photos(result)
                if not blobs:
                    st.error("No photos arrived. Try **Take photo** again.")
                else:
                    _process_receipt_photos(blobs)

        paths = list(st.session_state.get("draft_image_paths") or [])
        if paths:
            st.caption(f"{len(paths)} photo(s) queued for this receipt.")
            cols = st.columns(min(4, len(paths)))
            for i, p in enumerate(paths):
                with cols[i % len(cols)]:
                    try:
                        st.image(p, width=140)
                    except Exception:
                        st.caption(Path(p).name)

    if mode == "⌨️ Type items":
        with st.form("typed_receipt"):
            store = st.text_input("Store (optional)")
            pdate = st.date_input("Purchase date", value=date.today())
            blob = st.text_area(
                "Items (one per line)",
                placeholder="Milk\nEggs x12\n2 lb Bananas\nBread",
                height=160,
            )
            notes = st.text_input("Notes (optional)")
            if st.form_submit_button("Save receipt", type="primary"):
                items, skipped = split_restock_items(parse_manual_lines(blob))
                if not items:
                    st.error(
                        "Need at least one food or perishable item. "
                        "Clothes and other one-offs are not saved."
                    )
                else:
                    rid = db.add_receipt(
                        image_path=None,
                        store_name=store or None,
                        purchase_date=pdate.isoformat(),
                        notes=notes or None,
                        raw={"source": "manual"},
                        items=items,
                    )
                    msg = f"Saved receipt #{rid} with {len(items)} grocery item(s)."
                    if skipped:
                        msg += " Skipped: " + ", ".join(skipped[:8])
                    st.success(msg)
                    _clear_photo_draft()

    draft = st.session_state.parsed_draft
    if draft is not None and mode != "⌨️ Type items":
        st.markdown("#### Review & save")
        discard = st.button("Start over with new photos")
        if discard:
            _clear_photo_draft(reset_widget=True)
            st.rerun()
        with st.form("save_parsed"):
            store = st.text_input("Store", value=draft.get("store_name") or "")
            default_day = date.today()
            if draft.get("purchase_date"):
                try:
                    default_day = date.fromisoformat(str(draft["purchase_date"])[:10])
                except ValueError:
                    pass
            pdate = st.date_input("Purchase date", value=default_day)
            lines = []
            for it in draft.get("items") or []:
                q = it.get("quantity") or 1
                u = it.get("unit") or ""
                if u:
                    lines.append(f"{it['name']} x{q:g} {u}".strip())
                else:
                    lines.append(f"{it['name']} x{q:g}")
            blob = st.text_area(
                "Grocery items (edit freely — clothes and other non-food are dropped on save)",
                value="\n".join(lines),
                height=200,
            )
            notes = st.text_input("Notes", value=draft.get("notes") or "")
            if st.form_submit_button("Save to history", type="primary"):
                items, skipped = split_restock_items(parse_manual_lines(blob))
                if not items:
                    st.error(
                        "Need at least one food or perishable item. "
                        "Clothes and other one-offs are not saved."
                    )
                else:
                    rid = db.add_receipt(
                        image_path=_draft_image_path_value(),
                        store_name=store or None,
                        purchase_date=pdate.isoformat(),
                        notes=notes or None,
                        raw=draft.get("raw") or draft,
                        items=items,
                    )
                    _clear_photo_draft(reset_widget=True)
                    msg = f"Saved receipt #{rid} with {len(items)} grocery item(s)."
                    if skipped:
                        msg += " Skipped: " + ", ".join(skipped[:8])
                    st.success(msg)
                    st.rerun()

    st.divider()
    st.markdown("#### Receipt history")
    receipts = db.list_receipts(40)
    if not receipts:
        st.write("No receipts yet.")
        return
    for r in receipts:
        with st.expander(
            f"#{r['id']} · {r.get('store_name') or 'Store?'} · "
            f"{r.get('purchase_date') or r['created_at'][:10]} · {r['item_count']} items"
        ):
            items = db.get_receipt_items(int(r["id"]))
            st.dataframe(
                [
                    {
                        "Item": i["name"],
                        "Qty": i["quantity"],
                        "Unit": i.get("unit") or "",
                        "Price": i.get("price"),
                    }
                    for i in items
                ],
                use_container_width=True,
                hide_index=True,
            )
            if st.button("Delete receipt", key=f"del_r_{r['id']}"):
                db.delete_receipt(int(r["id"]))
                st.rerun()


def tab_recipes() -> None:
    st.subheader("Recipes")
    st.caption(
        "Save recipes with ingredients. Select them when generating a list to pull "
        "those items onto the shopping list."
    )

    with st.form("new_recipe"):
        name = st.text_input("Recipe name")
        servings = st.number_input("Servings (optional)", min_value=0.0, value=0.0, step=1.0)
        notes = st.text_area("Notes / instructions (optional)", height=80)
        ing_blob = st.text_area(
            "Ingredients (one per line)",
            placeholder="2 cups Flour\nEggs x3\n1 tsp Salt\nButter",
            height=140,
        )
        if st.form_submit_button("Save recipe", type="primary"):
            ings = parse_manual_lines(ing_blob)
            if not name.strip():
                st.error("Recipe needs a name.")
            elif not ings:
                st.error("Add at least one ingredient.")
            else:
                rid = db.add_recipe(
                    name.strip(),
                    ings,
                    notes=notes or None,
                    servings=servings or None,
                )
                st.success(f"Saved recipe #{rid}.")
                st.rerun()

    st.divider()
    recipes = db.list_recipes()
    if not recipes:
        st.write("No recipes yet.")
        return
    for r in recipes:
        with st.expander(f"{r['name']} · {r['ingredient_count']} ingredients"):
            ings = db.get_recipe_ingredients(int(r["id"]))
            st.dataframe(
                [
                    {
                        "Ingredient": i["name"],
                        "Qty": i["quantity"],
                        "Unit": i.get("unit") or "",
                    }
                    for i in ings
                ],
                use_container_width=True,
                hide_index=True,
            )
            if r.get("notes"):
                st.write(r["notes"])
            if st.button("Delete recipe", key=f"del_recipe_{r['id']}"):
                db.delete_recipe(int(r["id"]))
                st.rerun()


def tab_about() -> None:
    stats = db.stats_summary()
    st.subheader("How it works")
    st.markdown(
        """
1. **Add receipts** — take several photos, then tap Done (or type items).
2. Only **food and perishable groceries** are kept (clothes and one-offs are skipped).
3. The app learns **how often** each item shows up and typical quantities.
4. Press **Generate List** for items that look due.
5. Shop with the **checklist**. Anything left unchecked is **carried to the next list**.
6. If history also wants that item, **quantities are added together**.
7. **Recipes** can dump their ingredients onto a generated list.
        """
    )
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Receipts", stats["receipts"])
    c2.metric("Line items", stats["receipt_items"])
    c3.metric("Recipes", stats["recipes"])
    c4.metric("Lists", stats["lists"])
    st.caption(f"Data file: `{stats['db_path']}`")
    if st.button("Log out"):
        st.session_state.authenticated = False
        st.rerun()


def main() -> None:
    _init()
    if not st.session_state.authenticated:
        login_page()
        return

    st.markdown(
        """
        <div class="domus-hero">
          <h1>🛒 Domus Shopping</h1>
          <p>Welcome back — capture receipts, generate lists, check things off.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    t1, t2, t3, t4 = st.tabs(["🛍️ List", "🧾 Receipts", "👩‍🍳 Recipes", "ℹ️ About"])
    with t1:
        tab_shopping_list()
    with t2:
        tab_receipts()
    with t3:
        tab_recipes()
    with t4:
        tab_about()


if __name__ == "__main__":
    main()
