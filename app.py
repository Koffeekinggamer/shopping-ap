"""
Domus Shopping — receipt-powered grocery lists for the household.
Login: Domus / 1208 (override with APP_USERNAME / APP_PASSWORD).
"""

from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import db
from src.config import APP_PASSWORD, APP_USERNAME, UPLOADS_DIR, ensure_dirs
from src.list_generator import generate_list, history_recommendations
from src.receipt_parser import parse_manual_lines, parse_receipt_image, vision_available

st.set_page_config(
    page_title="Domus Shopping",
    page_icon="🛒",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Soft household styling
st.markdown(
    """
    <style>
    .block-container { padding-top: 1.2rem; max-width: 1100px; }
    div[data-testid="stMetric"] {
        background: #f7f4ef;
        border: 1px solid #e8e0d4;
        border-radius: 12px;
        padding: 0.6rem 0.8rem;
    }
    .domus-hero {
        background: linear-gradient(135deg, #2f5d50 0%, #3d7a68 55%, #c4a574 100%);
        color: #fff;
        padding: 1.1rem 1.3rem;
        border-radius: 16px;
        margin-bottom: 1rem;
    }
    .domus-hero h1 { color: #fff !important; margin: 0; font-size: 1.6rem; }
    .domus-hero p { margin: 0.35rem 0 0; opacity: 0.92; }
    .source-pill {
        display: inline-block;
        background: #eef6f2;
        color: #2f5d50;
        border-radius: 999px;
        padding: 0.1rem 0.55rem;
        font-size: 0.78rem;
        margin-right: 0.25rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def _init() -> None:
    ensure_dirs()
    db.init_db()
    if "authenticated" not in st.session_state:
        st.session_state.authenticated = False
    if "parsed_draft" not in st.session_state:
        st.session_state.parsed_draft = None
    if "draft_image_path" not in st.session_state:
        st.session_state.draft_image_path = None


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
                if user.strip() == APP_USERNAME and pw == APP_PASSWORD:
                    st.session_state.authenticated = True
                    st.rerun()
                else:
                    st.error("That username or password doesn’t match.")


def save_upload(file_bytes: bytes, suffix: str = ".jpg") -> Path:
    ensure_dirs()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = UPLOADS_DIR / f"receipt-{stamp}{suffix}"
    path.write_bytes(file_bytes)
    return path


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
        "Check items as you shop. **Unchecked items automatically carry into the next "
        "Generate List** — and quantities stack if history also says you need more."
    )

    for item in items:
        cols = st.columns([0.08, 0.52, 0.12, 0.28])
        key = f"chk_{active['id']}_{item['id']}"
        checked = cols[0].checkbox(
            "done",
            value=bool(item["checked"]),
            key=key,
            label_visibility="collapsed",
        )
        if checked != bool(item["checked"]):
            db.set_item_checked(int(item["id"]), checked)
            st.rerun()

        label = item["name"]
        if item.get("quantity"):
            unit = f" {item['unit']}" if item.get("unit") else ""
            label = f"**{item['name']}** — {item['quantity']:g}{unit}"
        else:
            label = f"**{item['name']}**"
        if item["checked"]:
            cols[1].markdown(f"~~{label}~~")
        else:
            cols[1].markdown(label)

        src = item.get("source") or ""
        cols[2].markdown(f'<span class="source-pill">{src}</span>', unsafe_allow_html=True)
        cols[3].caption(item.get("reason") or "")


def tab_shopping_list() -> None:
    st.subheader("Shopping list")
    active = db.get_active_list()

    with st.expander("Generate List settings", expanded=not active):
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
                st.success(result["message"])
                st.rerun()
            else:
                st.warning(result.get("message") or "No items generated.")

    # Preview of what algorithm would suggest (without writing)
    with st.expander("Preview: what history thinks you need"):
        recs = history_recommendations()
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
            )

    if active:
        st.markdown(f"**Active list** · created {active['created_at']}")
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


def tab_receipts() -> None:
    st.subheader("Receipts")
    st.caption(
        "Upload a photo or use the camera. We’ll read the lines and add them to your history."
    )

    if not vision_available():
        st.warning(
            "Photo AI reading is off until you set **XAI_API_KEY** in a `.env` file "
            "(see `.env.example`). You can still add receipt items by typing them below."
        )

    mode = st.radio(
        "How are you adding this receipt?",
        ["📷 Live camera", "🖼️ Upload photo", "⌨️ Type items"],
        horizontal=True,
    )

    image_bytes: bytes | None = None
    suffix = ".jpg"

    if mode == "📷 Live camera":
        shot = st.camera_input("Take a photo of the receipt")
        if shot is not None:
            image_bytes = shot.getvalue()
            suffix = ".jpg"
    elif mode == "🖼️ Upload photo":
        up = st.file_uploader(
            "Choose a receipt image",
            type=["jpg", "jpeg", "png"],
        )
        if up is not None:
            image_bytes = up.getvalue()
            name = (up.name or "receipt.jpg").lower()
            suffix = ".png" if name.endswith(".png") else ".jpg"
            st.image(image_bytes, caption="Preview", width=320)

    if mode in ("📷 Live camera", "🖼️ Upload photo") and image_bytes:
        if st.button("Read receipt", type="primary"):
            path = save_upload(image_bytes, suffix=suffix)
            st.session_state.draft_image_path = str(path)
            if vision_available():
                with st.spinner("Reading receipt…"):
                    try:
                        parsed = parse_receipt_image(path)
                        st.session_state.parsed_draft = parsed
                        st.success(
                            f"Found {len(parsed.get('items') or [])} item(s). Review below."
                        )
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
                st.info("Image saved. Enter the items manually in the form below.")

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
                items = parse_manual_lines(blob)
                if not items:
                    st.error("Add at least one item.")
                else:
                    rid = db.add_receipt(
                        image_path=None,
                        store_name=store or None,
                        purchase_date=pdate.isoformat(),
                        notes=notes or None,
                        raw={"source": "manual"},
                        items=items,
                    )
                    st.success(f"Saved receipt #{rid} with {len(items)} item(s).")
                    st.session_state.parsed_draft = None

    draft = st.session_state.parsed_draft
    if draft is not None and mode != "⌨️ Type items":
        st.markdown("#### Review & save")
        with st.form("save_parsed"):
            store = st.text_input("Store", value=draft.get("store_name") or "")
            default_day = date.today()
            if draft.get("purchase_date"):
                try:
                    default_day = date.fromisoformat(str(draft["purchase_date"])[:10])
                except ValueError:
                    pass
            pdate = st.date_input("Purchase date", value=default_day)
            # Editable text representation of items
            lines = []
            for it in draft.get("items") or []:
                q = it.get("quantity") or 1
                u = it.get("unit") or ""
                if u:
                    lines.append(f"{it['name']} x{q:g} {u}".strip())
                else:
                    lines.append(f"{it['name']} x{q:g}")
            blob = st.text_area(
                "Items (edit freely — one per line, use Name xQty unit)",
                value="\n".join(lines),
                height=200,
            )
            notes = st.text_input("Notes", value=draft.get("notes") or "")
            if st.form_submit_button("Save to history", type="primary"):
                items = parse_manual_lines(blob)
                if not items:
                    st.error("Need at least one item to save.")
                else:
                    rid = db.add_receipt(
                        image_path=st.session_state.draft_image_path,
                        store_name=store or None,
                        purchase_date=pdate.isoformat(),
                        notes=notes or None,
                        raw=draft.get("raw") or draft,
                        items=items,
                    )
                    st.session_state.parsed_draft = None
                    st.session_state.draft_image_path = None
                    st.success(f"Saved receipt #{rid} with {len(items)} item(s).")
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
1. **Add receipts** with the camera or an upload (or type them).
2. The app learns **how often** each item shows up and typical quantities.
3. Press **Generate List** for items that look due.
4. Shop with the **checklist**. Anything left unchecked is **carried to the next list**.
5. If history also wants that item, **quantities are added together**.
6. **Recipes** can dump their ingredients onto a generated list.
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
